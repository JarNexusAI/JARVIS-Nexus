"""Persistent, multi-alarm scheduler for JARVIS.

Uses one condition-driven worker, atomic state persistence and (on Windows)
a wake-capable waitable timer. A failed audio callback is retried with backoff
instead of silently marking the alarm as playing or spinning a CPU core.
"""
from __future__ import annotations

import ctypes
import copy
from contextlib import contextmanager
import uuid
import re
import datetime as _dt
import json
import os
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from .paths import data_path
from .schedule_storage import ScheduleStorage, ScheduleStorageConflict, strict_json

_DEFAULT = {
    "enabled": False,
    "at": None,
    "daily": False,
    "active": False,
    "previous_volume": None,
    "snooze_at": None,
}


def _strict_alarm_document(raw):
    """Detect unknown fields, unsafe conversions and lossy load normalization."""
    if not isinstance(raw,dict) or not set(raw).issubset(_DEFAULT):
        raise ValueError("invalid alarm document")
    state=dict(_DEFAULT);state.update(raw)
    for key in ("enabled","active","daily"):
        if type(state[key]) is not bool:raise ValueError("invalid alarm flags")
    for key in ("at","snooze_at"):
        value=state[key]
        if value is not None:
            if not isinstance(value,str):raise ValueError("invalid alarm time")
            parsed=_dt.datetime.fromisoformat(value)
            if parsed.tzinfo is not None:raise ValueError("alarm time must be local")
    previous=state["previous_volume"]
    if previous is not None:
        if isinstance(previous,dict):
            if (set(previous)!={"volume","muted"} or type(previous["volume"]) is not int
                    or not 0<=previous["volume"]<=100 or type(previous["muted"]) is not bool):
                raise ValueError("invalid stored volume")
        elif type(previous) is not int or not 0<=previous<=100:
            raise ValueError("invalid stored volume")
    if state["enabled"] and not (state["at"] or state["snooze_at"]):
        raise ValueError("enabled alarm without time")
    if state["snooze_at"] and not state["enabled"]:
        raise ValueError("snoozed inactive alarm")
    if state["enabled"] and state["daily"] and not state["at"]:
        raise ValueError("daily alarm without regular time")
    if not state["enabled"] and not state["active"] and (state["at"] or previous is not None):
        raise ValueError("inactive alarm with fields dropped by loader")
    return state


# One local collection, bounded and versioned. The old singleton is accepted
# without modifying it until the first successful durable transaction.
_MAX_ALARMS=100
_ROW_KEYS={"id","enabled","active","daily","at","snooze_at","ringing_at"}

def _volume(value):
    if value is None:return None
    if isinstance(value,dict):return {"volume":max(0,min(100,int(value.get("volume",100)))),"muted":bool(value.get("muted",False))}
    return max(0,min(100,int(value)))

def _empty_document():return {"version":2,"alarms":[],"previous_volume":None}

def _decode_document(raw):
    if isinstance(raw,dict) and "version" not in raw:
        legacy=_strict_alarm_document(raw);doc=_empty_document();doc["previous_volume"]=legacy["previous_volume"]
        if legacy["active"] or legacy["enabled"]:
            row={k:legacy[k] for k in ("enabled","active","daily","at","snooze_at")}
            row.update(id="legacy",ringing_at=None);doc["alarms"].append(row)
        return doc
    if (not isinstance(raw,dict) or set(raw)!={"version","alarms","previous_volume"}
            or type(raw["version"]) is not int or raw["version"]!=2 or not isinstance(raw["alarms"],list)
            or len(raw["alarms"])>_MAX_ALARMS):raise ValueError("invalid alarm collection")
    # Reuse the established strict volume validator; volume may be retained
    # briefly after the last ringing alarm was dismissed for crash-safe restore.
    _strict_alarm_document(dict(_DEFAULT,active=True,previous_volume=raw["previous_volume"]))
    ids=set()
    for row in raw["alarms"]:
        if not isinstance(row,dict) or set(row)!=_ROW_KEYS:raise ValueError("invalid alarm row")
        identifier=row["id"]
        if not isinstance(identifier,str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,32}",identifier) or identifier in ids:
            raise ValueError("invalid alarm identity")
        ids.add(identifier)
        _strict_alarm_document(dict(_DEFAULT,**{k:row[k] for k in ("enabled","active","daily","at","snooze_at")}))
        if not row["enabled"] and not row["active"]:raise ValueError("inactive collection row")
        ringing=row["ringing_at"]
        if ringing is not None:
            if not isinstance(ringing,str) or not row["active"] or _dt.datetime.fromisoformat(ringing).tzinfo is not None:
                raise ValueError("invalid ringing time")
    return copy.deepcopy(raw)

def _parse_time(value):return _dt.datetime.fromisoformat(value) if value else None

def _pending_targets(row):
    return [_parse_time(row[k]) for k in ("at","snooze_at") if row["enabled"] and row[k]]

def _sort_key(row):
    values=_pending_targets(row)
    return (not row["active"],_parse_time(row["ringing_at"]) or min(values,default=_dt.datetime.max),row["id"])

class AlarmManager:
    def __init__(self,on_start: Optional[Callable[[object],object]]=None,on_stop: Optional[Callable[[object],None]]=None,
                 state_file: Optional[Path]=None,clock: Callable[[],_dt.datetime]=_dt.datetime.now,*,
                 prepare_output: Optional[Callable[[],object]]=None)->None:
        self._file=Path(state_file or data_path("alarm.json"));self._on_start=on_start or (lambda _previous:None)
        self._on_stop=on_stop or (lambda _previous:None);self._prepare_output=prepare_output
        self._clock=clock;self._condition=threading.Condition()
        self._storage=ScheduleStorage(self._file,65536);self._state=self._load();self._revision=0;self._closed=False
        self._output_started=False;self._output_volume=None;self._starting=False;self._retry_at=0.;self._last_error=""
        self._sound_lock=threading.RLock();self._silenced=set();self._stop_pending=False;self._volume_restored=False
        self._prepared_start_attempted=False
        self._wake_lock=threading.Lock();self._wake_handle=None;self._wake_supported=False;self._wake_target=None
        if not self._storage.issue:
            with self._condition:self._refresh_wake_locked()
        self._thread=threading.Thread(target=self._run,name="JARVIS-alarm",daemon=True);self._thread.start()

    def _load(self):
        source=self._storage.load_bytes()
        if source is None:return _empty_document()
        try:return _decode_document(strict_json(source))
        except (ValueError,TypeError,OverflowError,UnicodeError,RecursionError):
            self._storage.mark_issue("Файл будильников поврежден или содержит недопустимые данные.")
            return _empty_document()

    def _commit_locked(self,candidate,*,revision=True):
        # Commit first, publish memory/revision only after the exact disk record
        # accepts the replacement. No partial state, even while audio is active.
        _decode_document(candidate)
        self._storage.commit(json.dumps(candidate,ensure_ascii=False,indent=2).encode("utf-8"),strict=True)
        self._state=candidate
        self._silenced.intersection_update(r["id"] for r in candidate["alarms"] if r["active"])
        if revision:self._revision+=1

    def _commit_or_silence_locked(self,candidate,affected):
        try:self._commit_locked(candidate)
        except OSError:
            # Emergency stop must still work if the disk is full or externally
            # changed. Do not overwrite or remove any unsaved alarm; silence
            # just the selected ringing occurrences for this process lifetime.
            ids={r["id"] for r in self._rows() if r["active"] and r["id"] in affected}
            if ids:
                self._silenced.update(ids);self._revision+=1
                self._last_error="Сигнал остановлен в текущем сеансе; изменение расписания не сохранено."
                self._condition.notify_all()
            raise

    @contextmanager
    def _audio_mutation(self):
        before=False
        try:
            with self._condition:
                before=self._active();yield
        finally:
            # Lock order: sound lock, then state lock; don't hold the state lock
            # across callbacks. A concurrent new active alarm keeps its sound.
            if before:
                with self._sound_lock:
                    with self._condition:silent=not self._active()
                    if silent:self._stop_output_serial()

    def _rows(self):return self._state["alarms"]
    def _active(self):return any(row["active"] and row["id"] not in self._silenced for row in self._rows())
    def _earliest(self):return min((t for row in self._rows() for t in _pending_targets(row)),default=None)

    def _arm_os_wake(self,target):
        # One wake-capable handle for the earliest occurrence only. Later
        # pending alarms are armed automatically after that event/cancellation.
        with self._condition:
            if self._closed or target!=self._earliest():return False
            return self._arm_current_os_wake(target)

    def _refresh_wake_locked(self):
        target=self._earliest()
        if target is None:
            if self._wake_handle is not None:self._cancel_os_wake()
            self._wake_target=None
            return False
        if self._wake_target==target and self._wake_supported:return True
        try:
            # Existing timer uses relative local-naive arithmetic. Avoid
            # claiming a wake across a UTC offset discontinuity.
            if self._clock().astimezone().utcoffset()!=target.astimezone().utcoffset():
                self._cancel_os_wake();self._wake_target=None;return False
            armed=bool(self._arm_os_wake(target));self._wake_target=target if armed else None
            return armed
        except Exception:
            self._last_error="Wake timer unavailable";self._wake_target=None
            try:self._cancel_os_wake()
            except Exception:pass
            return False

    def _arm_current_os_wake(self, target: _dt.datetime) -> bool:
        """Ask Windows to wake from sleep at the alarm time; disabled on other OSes."""
        if os.name != "nt":
            return False
        with self._wake_lock:
            self._cancel_os_wake_locked()
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.CreateWaitableTimerW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
            kernel.CreateWaitableTimerW.restype = ctypes.c_void_p
            kernel.SetWaitableTimer.argtypes = [
                ctypes.c_void_p, ctypes.POINTER(ctypes.c_longlong), ctypes.c_long,
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int,
            ]
            kernel.SetWaitableTimer.restype = ctypes.c_int
            kernel.CancelWaitableTimer.argtypes = [ctypes.c_void_p]
            kernel.CancelWaitableTimer.restype = ctypes.c_int
            kernel.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel.CloseHandle.restype = ctypes.c_int
            handle = kernel.CreateWaitableTimerW(None, 0, None)
            if not handle:
                self._wake_supported = False
                return False
            registered=False
            try:
                seconds = max(1.0, (target - self._clock()).total_seconds())
                due = ctypes.c_longlong(-int(seconds * 10_000_000))  # negative = relative 100 ns units
                if not kernel.SetWaitableTimer(handle, ctypes.byref(due), 0, None, None, 1):
                    return False
                self._wake_handle = handle
                self._wake_supported = True
                registered=True
                return True
            finally:
                if not registered:
                    self._wake_supported=False
                    try:kernel.CloseHandle(handle)
                    except Exception:pass

    def _cancel_os_wake_locked(self) -> None:
        handle = self._wake_handle
        self._wake_handle = None
        if handle and os.name == "nt":
            try:
                kernel = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel.CancelWaitableTimer.argtypes = [ctypes.c_void_p]
                kernel.CancelWaitableTimer.restype = ctypes.c_int
                kernel.CloseHandle.argtypes = [ctypes.c_void_p]
                kernel.CloseHandle.restype = ctypes.c_int
                kernel.CancelWaitableTimer(handle)
                kernel.CloseHandle(handle)
            except Exception:
                pass
        self._wake_supported = False

    def _cancel_os_wake(self) -> None:
        with self._wake_lock:
            self._cancel_os_wake_locked()

    def _row_snapshot(self,row,revision):return dict(row,revision=revision,silenced=row["id"] in self._silenced)

    def _snapshot_locked(self):
        rows=[self._row_snapshot(r,self._revision) for r in sorted(self._rows(),key=_sort_key)]
        # Keep the existing aggregate fields for older read-only consumers;
        # they are a selected summary, not the authority for mutations.
        primary=rows[0] if rows else _DEFAULT
        return {"revision":self._revision,"alarms":rows,**{k:primary[k] for k in ("enabled","active","at","snooze_at","daily")}}

    def snapshot(self):
        with self._condition:return self._snapshot_locked()

    def snapshot_for_ui(self):
        with self._condition:
            if self._closed:raise OSError("Alarm manager is closed")
            self._storage.require_current();return self._snapshot_locked()

    def _append_locked(self,target,daily):
        if self._closed:raise ScheduleStorageConflict("Планировщик закрыт.")
        if len(self._rows())>=_MAX_ALARMS:raise ScheduleStorageConflict("Достигнут предел в 100 будильников.")
        stamp=target.isoformat(timespec="seconds")
        row=dict(id=uuid.uuid4().hex,enabled=True,active=False,daily=bool(daily),at=stamp,snooze_at=None,ringing_at=None)
        candidate=copy.deepcopy(self._state);candidate["alarms"].append(row)
        self._commit_locked(candidate);self._retry_at=0.;self._last_error=""
        armed=self._refresh_wake_locked();self._condition.notify_all()
        return {"snapshot":self._snapshot_locked(),"alarm":self._row_snapshot(row,self._revision),"wake_armed":armed}

    def schedule_for_ui(self,target_iso,daily,expected):
        if not isinstance(target_iso,str) or type(daily) is not bool or not isinstance(expected,dict):
            raise ValueError("Некорректные данные будильника.")
        try:target=_dt.datetime.fromisoformat(target_iso)
        except (ValueError,TypeError,OverflowError) as exc:raise ValueError("Укажите дату и время будильника.") from exc
        if target.tzinfo is not None or target.second or target.microsecond or target.isoformat(timespec="seconds")!=target_iso:
            raise ValueError("Укажите точную местную дату и время (без секунд).")
        with self._condition:
            if expected!=self._snapshot_locked() or self._closed:raise ScheduleStorageConflict("Список изменился. Обновите расписание.")
            now=self._clock()
            if not isinstance(now,_dt.datetime) or now.tzinfo is not None or not now<target<=now+_dt.timedelta(days=1):
                raise ValueError("Выберите будущее время в ближайшие 24 часа.")
            try:
                a=target.replace(fold=0).timestamp();b=target.replace(fold=1).timestamp()
                if a!=b or _dt.datetime.fromtimestamp(a)!=target:raise ValueError("ambiguous local time")
            except (ValueError,OverflowError,OSError) as exc:raise ValueError("Неоднозначное местное время. Выберите другое.") from exc
            return self._append_locked(target,daily)

    def schedule_batch(self,clocks,*,daily=False,expected,stop=None):
        """One bounded durable commit for explicitly listed unique clocks."""
        if (type(clocks) not in (tuple,list) or not 1<=len(clocks)<=5 or type(daily) is not bool
                or any(type(pair) is not tuple or len(pair)!=2 or any(type(n) is not int for n in pair)
                       or not 0<=pair[0]<=23 or not 0<=pair[1]<=59 for pair in clocks)
                or len(set(clocks))!=len(clocks)):
            raise ValueError("Укажите от одного до пяти разных точных времён будильника.")
        with self._condition:
            self._storage.require_current()
            if self._closed or expected!=self._snapshot_locked():
                raise ScheduleStorageConflict("Список будильников изменился. Проверьте расписание.")
            if len(self._rows())+len(clocks)>_MAX_ALARMS:
                raise ScheduleStorageConflict("Достигнут лимит в 100 будильников.")
            now=self._clock()
            if not isinstance(now,_dt.datetime) or now.tzinfo is not None:raise ValueError("Неоднозначное местное время.")
            targets=[]
            for hour,minute in clocks:
                target=now.replace(hour=hour,minute=minute,second=0,microsecond=0)
                if target<=now:target+=_dt.timedelta(days=1)
                try:
                    a=target.replace(fold=0).timestamp();b=target.replace(fold=1).timestamp()
                    if a!=b or _dt.datetime.fromtimestamp(a)!=target:raise ValueError("ambiguous local time")
                except (ValueError,OverflowError,OSError) as exc:
                    raise ValueError("Неоднозначное местное время. Выберите другое.") from exc
                if any(target in _pending_targets(row) for row in self._rows()):
                    raise ValueError(f"Будильник на {target:%d.%m %H:%M} уже есть. Новые будильники не добавлены.")
                targets.append(target)
            candidate=copy.deepcopy(self._state)
            rows=[dict(id=uuid.uuid4().hex,enabled=True,active=False,daily=daily,
                       at=target.isoformat(timespec="seconds"),snooze_at=None,ringing_at=None) for target in targets]
            candidate["alarms"].extend(rows)
            if stop is not None and stop():raise InterruptedError("Остановлено до сохранения будильников.")
            self._commit_locked(candidate)
            self._retry_at=0.;self._last_error=""
            self._refresh_wake_locked();self._condition.notify_all()
            # Recheck ownership of the exact durable record after commit.
            # If this raises, do not retry or claim the batch was not saved.
            self._storage.require_current()
            return tuple(self._row_snapshot(row,self._revision) for row in rows)

    def schedule(self,hour,minute=0,daily=False):
        hour,minute=int(hour),int(minute)
        if not 0<=hour<=23 or not 0<=minute<=59:raise ValueError("Время должно быть от 00:00 до 23:59.")
        now=self._clock().replace(microsecond=0);target=now.replace(hour=hour,minute=minute,second=0)
        if target<=now:target+=_dt.timedelta(days=1)
        with self._condition:self._append_locked(target,daily)
        return target

    def schedule_in(self,minutes):
        minutes=max(1,min(30*24*60,int(minutes)));target=self._clock().replace(microsecond=0)+_dt.timedelta(minutes=minutes)
        with self._condition:self._append_locked(target,False)
        return target

    def _remove_locked(self,ids):
        if self._closed or not ids:return False
        candidate=copy.deepcopy(self._state);candidate["alarms"]=[r for r in candidate["alarms"] if r["id"] not in ids]
        if candidate["alarms"]==self._rows():return False
        self._commit_or_silence_locked(candidate,ids);self._retry_at=0.;self._refresh_wake_locked();self._condition.notify_all();return True

    def cancel(self,identifier=None):
        # The unqualified voice action must not erase an arbitrary one among
        # multiple pending alarms. Explicit cancel_all is a separate operation.
        with self._audio_mutation():
            rows=self._rows()
            if identifier is None:
                if len(rows)!=1:return False
                identifier=rows[0]["id"]
            return self._remove_locked({identifier})

    def cancel_all(self):
        with self._audio_mutation():
            ids={r["id"] for r in self._rows()}
            return len(ids) if self._remove_locked(ids) else 0

    def cancel_at(self,hour,minute=0):
        hour,minute=int(hour),int(minute)
        if not 0<=hour<=23 or not 0<=minute<=59:return False
        with self._audio_mutation():
            matches=[]
            for row in self._rows():
                clocks=[_parse_time(row[key]) for key in ("ringing_at","snooze_at","at") if row[key]]
                if any((when.hour,when.minute)==(hour,minute) for when in clocks):matches.append(row["id"])
            return self._remove_locked(set(matches)) if len(matches)==1 else False

    def _cancel_exact_locked(self,expected,allow_active):
        if self._closed or not isinstance(expected,dict):return False
        row=next((r for r in self._rows() if r["id"]==expected.get("id")),None)
        # Compatibility for a legacy single snapshot only: no arbitrary row.
        if row is None and len(self._rows())==1 and expected==self._snapshot_locked():row=self._rows()[0]
        elif row is None or expected!=self._row_snapshot(row,self._revision):return False
        if not allow_active and row["active"]:return False
        return self._remove_locked({row["id"]})

    def cancel_pending(self,expected):
        with self._condition:return self._cancel_exact_locked(expected,False)

    def cancel_exact(self,expected):
        with self._audio_mutation():return self._cancel_exact_locked(expected,True)

    def dismiss(self):
        # One shared output signal; dismiss all currently ringing occurrences,
        # keeping unrelated pending alarms and next regular daily occurrences.
        with self._audio_mutation():
            affected={r["id"] for r in self._rows() if r["active"]}
            if self._closed or not affected:return False
            candidate=copy.deepcopy(self._state);kept=[]
            for row in candidate["alarms"]:
                if row["active"]:
                    if not (row["daily"] and row["enabled"] and row["at"]):continue
                    row.update(active=False,ringing_at=None,snooze_at=None)
                kept.append(row)
            candidate["alarms"]=kept;self._commit_or_silence_locked(candidate,affected);self._retry_at=0.
            self._refresh_wake_locked();self._condition.notify_all();return True

    def snooze(self,minutes=5):
        minutes=max(1,min(30,int(minutes)))
        with self._audio_mutation():
            affected={r["id"] for r in self._rows() if r["active"]}
            if self._closed or not affected:return None
            target=self._clock().replace(microsecond=0)+_dt.timedelta(minutes=minutes)
            candidate=copy.deepcopy(self._state)
            for row in candidate["alarms"]:
                if not row["active"]:continue
                daily=bool(row["daily"] and row["enabled"] and row["at"])
                row.update(enabled=True,daily=daily,active=False,ringing_at=None,snooze_at=target.isoformat(timespec="seconds"))
                if not daily:row["at"]=None
            self._commit_or_silence_locked(candidate,affected);self._retry_at=0.;self._refresh_wake_locked();self._condition.notify_all();return target

    def status(self):
        with self._condition:
            rows=sorted(copy.deepcopy(self._rows()),key=_sort_key);error=self._last_error;wake=self._wake_supported;silenced=set(self._silenced)
        if not rows:return "Будильники не установлены."+(" Есть ошибка планировщика; проверьте журнал." if error else "")
        lines=[]
        for row in rows:
            raw=row["ringing_at"] if row["active"] else row["snooze_at"] or row["at"]
            when=_parse_time(raw);stamp=when.strftime("%d.%m, %H:%M") if when else "время неизвестно"
            kind="остановлен без сохранения" if row["id"] in silenced else "звучит" if row["active"] else "отложен" if row["snooze_at"] else "ожидает"
            lines.append(f"{stamp} — {kind}"+(" (каждый день)" if row["daily"] else ""))
        message=f"Будильники ({len(rows)}): "+"; ".join(lines)+"."
        if any(r["active"] and r["id"] not in silenced for r in rows):message+=" Скажите «выключи будильник» или «отложи будильник на пять минут»."
        if error:message+=" Есть предупреждение планировщика; проверьте журнал."
        if os.name=="nt" and any(r["enabled"] for r in rows) and not wake:message+=" Пробуждение ПК из сна не подтверждено."
        return message

    def _advance_due_locked(self,now):
        candidate=copy.deepcopy(self._state);changed=False;reactivate=set()
        for row in candidate["alarms"]:
            if not row["enabled"]:continue
            due=[];regular=_parse_time(row["at"]);snooze=_parse_time(row["snooze_at"])
            if snooze is not None and snooze<=now:
                due.append(snooze);row["snooze_at"]=None;changed=True
                if not row["daily"]:row.update(enabled=False,at=None)
            if regular is not None and regular<=now:
                changed=True
                if row["daily"]:
                    if regular.date()==now.date():due.append(regular)
                    days=max(1,(now.date()-regular.date()).days)
                    tomorrow=regular+_dt.timedelta(days=days)
                    if tomorrow<=now:tomorrow+=_dt.timedelta(days=1)
                    row["at"]=tomorrow.isoformat(timespec="seconds")
                else:
                    due.append(regular);row.update(enabled=False,at=None,snooze_at=None)
            if due and (not row["active"] or row["id"] in self._silenced):
                row.update(active=True,ringing_at=min(due).isoformat(timespec="seconds"));reactivate.add(row["id"])
        if changed:
            self._commit_locked(candidate);self._silenced.difference_update(reactivate);self._retry_at=0.;self._refresh_wake_locked()
        return changed

    def _start_output(self):
        with self._sound_lock:self._start_output_serial()

    def _start_output_serial(self):
        with self._condition:
            if self._closed or not self._active() or self._output_started or self._starting or self._stop_pending:return
            if time.monotonic()<self._retry_at:return
            self._starting=True;previous=None if self._volume_restored else self._state["previous_volume"]
        # Production may opt into a read-only capture before any output mutation.
        # A durable recovery record must precede a master-volume boost. When
        # capture/commit cannot be proved, the callback receives None and rings
        # without changing master volume. Legacy callbacks retain their contract.
        prepare=getattr(self,"_prepare_output",None);warning="";recovery=previous
        if prepare is not None:
            if previous is None:
                captured=None
                try:
                    captured=copy.deepcopy(prepare())
                    if captured is None:raise ValueError("Missing previous volume")
                    _strict_alarm_document(dict(_DEFAULT,active=True,previous_volume=captured))
                except Exception:
                    warning="Будильник звонит с текущей громкостью: исходный уровень не прочитан."
                with self._condition:
                    if self._closed or not self._active():
                        self._starting=False;self._condition.notify_all();return
                    if not warning:
                        candidate=copy.deepcopy(self._state);candidate["previous_volume"]=captured
                        try:
                            self._commit_locked(candidate,revision=False)
                            previous=recovery=captured;self._volume_restored=False
                        except Exception:
                            warning="Будильник звонит с текущей громкостью: уровень для восстановления не сохранён."
            else:
                with self._condition:
                    if self._closed or not self._active():
                        self._starting=False;self._condition.notify_all();return
                    try:self._storage.require_current()
                    except OSError:
                        warning="Будильник звонит с текущей громкостью: уровень для восстановления не сохранён."
            if warning:previous=None
        current=previous;failure=None
        # A prepared callback with a durable prior may attempt a master
        # mutation even if it later raises. Retain that in-process recovery
        # obligation until output stop succeeds.
        if prepare is not None and previous is not None:self._prepared_start_attempted=True
        try:current=self._on_start(previous)
        except Exception as exc:failure=exc
        with self._condition:
            self._starting=False
            if failure is None:
                self._output_started=True;self._last_error=warning
                if prepare is not None:
                    # Never infer a recovery record from an unjournaled callback.
                    # A stale record from an already-restored prior session is
                    # still marked restored when this alarm rings without boost.
                    self._output_volume=recovery
                    if recovery is not None:self._volume_restored=False
                else:
                    self._volume_restored=False
                    try:self._output_volume=previous if previous is not None else _volume(current)
                    except (ValueError,TypeError,OverflowError):self._output_volume=previous
                    if self._active() and self._state["previous_volume"]!=self._output_volume:
                        candidate=copy.deepcopy(self._state);candidate["previous_volume"]=self._output_volume
                        try:self._commit_locked(candidate,revision=False)
                        except OSError as exc:self._last_error=f"Не удалось сохранить состояние громкости: {exc}"
            else:
                self._last_error=f"Не удалось воспроизвести сигнал: {type(failure).__name__}: {failure}";self._retry_at=time.monotonic()+10.
            self._condition.notify_all()

    def _stop_output(self):
        with self._sound_lock:self._stop_output_serial()

    def _stop_output_serial(self):
        # Serialized with starts, including emergency stops from UI/voice.
        with self._condition:
            previous=self._output_volume if self._output_volume is not None else (None if self._volume_restored else self._state["previous_volume"])
            if (previous is not None and getattr(self,"_prepare_output",None) is not None
                    and not getattr(self,"_prepared_start_attempted",False)):
                # Recovery inherited from disk, without any current-process
                # boost attempt, requires a still-verified journal. An
                # external replacement invalidates that authority; stop the
                # signal without restoring an obsolete user volume.
                try:self._storage.require_current()
                except OSError:
                    previous=None;self._output_volume=None;self._volume_restored=True
                    self._last_error="Состояние громкости изменилось вне планировщика; прежний уровень не восстанавливаю."
            if not self._output_started and not self._stop_pending and previous is None:return
            self._stop_pending=True
        try:self._on_stop(previous)
        except Exception as exc:
            with self._condition:
                self._last_error=f"Не удалось остановить сигнал: {type(exc).__name__}: {exc}";self._retry_at=time.monotonic()+10.
            return
        with self._condition:
            self._output_started=False;self._stop_pending=False;self._output_volume=None;self._volume_restored=True
            self._prepared_start_attempted=False
            if self._state["previous_volume"] is not None and not self._closed:
                candidate=copy.deepcopy(self._state);candidate["previous_volume"]=None
                try:self._commit_locked(candidate,revision=False)
                except OSError as exc:self._last_error=f"Не удалось сохранить восстановление громкости: {exc}";self._retry_at=time.monotonic()+10.

    def _run(self):
        while True:
            try:
                with self._condition:
                    closed=self._closed
                    if not closed:
                        self._advance_due_locked(self._clock())
                    active=self._active();retry=time.monotonic()>=self._retry_at
                    stop=self._stop_pending or ((closed or not active) and (self._output_started or (not self._volume_restored and self._state["previous_volume"] is not None) or self._output_volume is not None))
                    start=not closed and active and not self._output_started and not self._starting and not self._stop_pending
                    if closed and not stop:return
                    if (not stop and not start) or (not closed and not retry):
                        target=self._earliest();remaining=(target-self._clock()).total_seconds() if target else 30.
                        if not retry:remaining=min(remaining,max(.25,self._retry_at-time.monotonic()))
                        self._condition.wait(timeout=max(.25,min(30.,remaining)));continue
                if stop:self._stop_output()
                elif start:self._start_output()
                if closed:return
            except Exception as exc:
                with self._condition:
                    self._last_error=f"Ошибка планировщика: {type(exc).__name__}: {exc}";self._retry_at=time.monotonic()+5.
                    if self._closed:return
                    self._condition.wait(timeout=5.)

    def close(self):
        with self._condition:
            if self._closed:return
            self._closed=True;self._condition.notify_all()
        self._cancel_os_wake()
        if threading.current_thread() is not self._thread:self._thread.join(timeout=2.)
