"""Small, opt-in Windows event automation with a strict safe-action allowlist."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Callable

from .paths import data_path
from .schedule_storage import ScheduleStorage, ScheduleStorageConflict, read_bounded, strict_json

FILE = data_path("event_automation.json")
MAX_RULES = 50
MAX_FILE_BYTES = 128_000
POLL_SECONDS = 10
_lock = threading.RLock()
_stop = threading.Event()
_worker: threading.Thread | None = None
_runner: Callable[[str], object] | None = None
_rules: list[dict] = []
_storage: ScheduleStorage | None = None
_revisions: dict[str,int] = {}
_activation_revisions: dict[str,int] = {}
_revision_counter = 0
_last_storage_warning = ""


def safe_action(value: str) -> str:
    """Return normalized harmless JARVIS command, or reject risky/ambiguous text."""
    command = " ".join(str(value).split()).strip()[:220]
    low = command.lower().replace("ё", "е")
    if not command or any(word in low for word in (
        "удали", "удалить", "выключи компьютер", "заверши работу", "перезагрузи",
        "отправь", "отправить", "напиши сообщение", "очисти", "перемести файл",
        "скопируй файл", "удали файл", "закрой программу", "закрой приложение",
        "powershell", "cmd.exe", "py:", "ps:", "eval(", "exec("
    )):
        raise ValueError("Автоматизация не принимает удаление, отправку, выключение ПК и другие рискованные действия.")
    # Mirror the dispatcher's punctuation/filler normalization before checking
    # its chained-command grammar; do not reject benign names containing "и".
    chain = re.sub(r"\.(?=\s|$)|(?<=\s)[\-–—](?=\s)"," ",low)
    chain = " ".join(re.sub(r"\b(?:пожалуйста|мне|ну|а|сэр|ка)\b"," ",chain).split())
    if ("&&" in low or "||" in low or
            re.search(r"\b(?:и|потом|затем)\s+(?:открой|включи|выключи|закрой|сделай|запусти|поставь|сверни|найди)\b",chain)):
        raise ValueError("Для одного события разрешена только одна команда.")
    allowed = (
        r"(?:открой|запусти) [\w .()&+-]{1,100}",
        r"включи игровой режим",
        r"(?:установи )?громкость \d{1,3}",
        r"(?:выключи|включи) звук",
        r"(?:покажи|открой) рабочий стол",
    )
    if not any(re.fullmatch(pattern, low) for pattern in allowed):
        raise ValueError("Для событий разрешены только запуск приложений, игровой режим, системная громкость и рабочий стол.")
    return command


def _clean(raw) -> list[dict]:
    """Strict file validation: never silently drop or rewrite damaged rules."""
    if not isinstance(raw,list) or len(raw)>MAX_RULES:
        raise ValueError("Некорректный список правил автоматизации.")
    result=[]; identifiers=set()
    fields={"id","event","value","action","enabled","created_at","last_fired"}
    for item in raw:
        if not isinstance(item,dict) or set(item)!=fields:
            raise ValueError("Неполная запись правила автоматизации.")
        identifier=item["id"]
        if (not isinstance(identifier,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,16}",identifier)
                or identifier in identifiers):
            raise ValueError("Некорректный или повторяющийся ID правила.")
        event=item["event"]; value=item["value"]; action=item["action"]
        if (not isinstance(event,str) or not isinstance(value,str) or not isinstance(action,str)
                or _normalize_value(event,value)!=value or safe_action(action)!=action
                or type(item["enabled"]) is not bool or type(item["created_at"]) is not int
                or item["created_at"]<0 or not isinstance(item["last_fired"],str)
                or len(item["last_fired"])>200 or any(ord(c)<32 for c in item["last_fired"])):
            raise ValueError("Некорректные данные правила автоматизации.")
        identifiers.add(identifier); result.append(dict(item))
    return result


def _decode(raw):
    if raw is None:return []
    payload=strict_json(raw)
    if isinstance(payload,dict):
        if payload.get("schema_version",1)!=1 or set(payload)-{"schema_version","rules"}:
            raise ValueError("Неизвестный формат правил автоматизации.")
        payload=payload.get("rules")
    return _clean(payload)


def load() -> list[dict]:
    """Legacy read-only load, without changing the live manager/storage snapshot."""
    try:return _decode(read_bounded(FILE,MAX_FILE_BYTES))
    except (OSError,UnicodeError,ValueError,TypeError,RecursionError):return []


def _bump_locked(identifier):
    global _revision_counter
    _revision_counter+=1
    _revisions[identifier]=_revision_counter


def _storage_locked():
    global _storage,_rules,_revisions,_activation_revisions
    if _storage is None or _storage.path!=Path(FILE):
        storage=ScheduleStorage(FILE,MAX_FILE_BYTES)
        raw=storage.load_bytes()
        rows=[]
        try:
            if storage.issue:raise ScheduleStorageConflict(storage.issue)
            rows=_decode(raw)
        except (OSError,UnicodeError,ValueError,TypeError,RecursionError):
            storage.mark_issue("Файл правил автоматизации не удалось безопасно прочитать.")
        # Publish only after decoding. An unexpected decoder failure must
        # never leave a cached, apparently valid empty schedule.
        _storage=storage;_rules=rows;_revisions={};_activation_revisions={}
        for item in _rules:
            identifier=item["id"];_bump_locked(identifier)
            _activation_revisions[identifier]=_revisions[identifier]
    return _storage


def _snapshot_locked(ui=False):
    return [dict(r, _revision=_revisions[r["id"]]) if ui else dict(r) for r in _rules]


def _commit_locked(updated,changed):
    """Durable commit before publishing new in-memory rows or dispatching actions."""
    global _rules
    storage=_storage_locked()
    prior={r["id"]:r for r in _rules}
    payload=json.dumps({"schema_version":1,"rules":updated},ensure_ascii=False,indent=2).encode("utf-8")
    storage.commit(payload,strict=True)
    _rules=updated
    rows={r["id"]:r for r in _rules}
    for identifier in changed:
        if identifier in rows:
            _bump_locked(identifier)
            old=prior.get(identifier);current=rows[identifier]
            # Separate activation ownership from last_fired revisions so a
            # new/re-enabled edge rule never consumes a pre-enable sample.
            if old is None or any(old[k]!=current[k] for k in ("event","value","action","enabled")):
                _activation_revisions[identifier]=_revisions[identifier]
            else:_activation_revisions.setdefault(identifier,_revisions[identifier])
        else:
            _revisions.pop(identifier,None);_activation_revisions.pop(identifier,None)


def _normalize_value(event,value):
    if event not in {"process_start","process_stop","battery_below","daily_time"}:
        raise ValueError("Неподдерживаемый тип события.")
    value=" ".join(str(value).split()).strip()
    if len(value)>120:raise ValueError("Слишком длинное значение события.")
    if event=="battery_below":
        try:threshold=int(value)
        except ValueError:raise ValueError("Укажите порог батареи от 5 до 95 процентов.") from None
        if not 5<=threshold<=95:raise ValueError("Порог батареи должен быть от 5 до 95 процентов.")
        return str(threshold)
    if event=="daily_time":
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d",value):
            raise ValueError("Время укажите в формате ЧЧ:ММ.")
        return value
    value=Path(value.strip('"')).name
    if value.lower().endswith(".exe"):value=value[:-4]
    if not value or len(value)>80:
        raise ValueError("Укажите название приложения или процесса.")
    return value


def _add_locked(event,value,action):
    storage=_storage_locked();storage.require_current()
    if len(_rules)>=MAX_RULES:raise ValueError(f"Достигнут лимит в {MAX_RULES} правил автоматизации.")
    existing={r["id"] for r in _rules}
    for _ in range(16):
        identifier=uuid.uuid4().hex[:8]
        if identifier not in existing:break
    else:raise RuntimeError("Не удалось создать уникальный ID правила.")
    item={"id":identifier,"event":event,"value":value,"action":action,
          "enabled":True,"created_at":int(time.time()),"last_fired":""}
    _commit_locked([*(dict(r) for r in _rules),item],{identifier})
    return item


def add(event: str,value: str,action: str) -> dict:
    event=str(event).strip();value=_normalize_value(event,value);action=safe_action(action)
    with _lock:return dict(_add_locked(event,value,action))


def add_for_ui(event,value,action,expected_rows):
    event=str(event).strip();value=_normalize_value(event,value);action=safe_action(action)
    with _lock:
        _storage_locked().require_current()
        if not isinstance(expected_rows,list) or expected_rows!=_snapshot_locked(True):
            raise ScheduleStorageConflict("Список правил изменился. Обновите список перед добавлением.")
        item=_add_locked(event,value,action)
        return dict(item,_revision=_revisions[item["id"]])


def _change_locked(identifier,enabled=None,expected_row=None,exact=False):
    storage=_storage_locked();storage.require_current()
    if not isinstance(identifier,str):return False
    matches=[r for r in _rules if r["id"]==identifier]
    if len(matches)!=1:return False
    current=matches[0]
    if exact and (not isinstance(expected_row,dict) or expected_row!=dict(current,_revision=_revisions[identifier])):
        return False
    if enabled is None:
        updated=[dict(r) for r in _rules if r["id"]!=identifier]
    else:
        enabled=bool(enabled)
        if current["enabled"]==enabled:return True
        updated=[dict(r,enabled=enabled) if r["id"]==identifier else dict(r) for r in _rules]
    _commit_locked(updated,{identifier})
    return True


def delete(identifier: str) -> bool:
    with _lock:
        try:return _change_locked(identifier)
        except OSError as exc:
            _warn_storage(exc);return False


def set_enabled(identifier: str,enabled: bool) -> bool:
    with _lock:
        try:return _change_locked(identifier,bool(enabled))
        except OSError as exc:
            _warn_storage(exc);return False


def delete_exact(identifier,expected_row) -> bool:
    with _lock:return _change_locked(identifier,expected_row=expected_row,exact=True)


def set_enabled_exact(identifier,enabled,expected_row) -> bool:
    if type(enabled) is not bool:raise ValueError("Enabled flag must be boolean.")
    with _lock:return _change_locked(identifier,enabled,expected_row=expected_row,exact=True)


def list_for_ui() -> list[dict]:
    with _lock:
        _storage_locked().require_current()
        return _snapshot_locked(True)


def list_rules() -> list[dict]:
    with _lock:
        _storage_locked()
        return _snapshot_locked()


def _warn_storage(exc):
    global _last_storage_warning
    message=type(exc).__name__+":"+str(exc)
    if message!=_last_storage_warning:
        _last_storage_warning=message
        print("JARVIS event automation storage unavailable:",type(exc).__name__)


class _ProcessSample(set):
    """One transient process-name observation, with per-PID uncertainty."""
    def __init__(self,entries):
        super().__init__(name for name in entries.values() if name)
        self.entries=entries
        self.unknown={pid for pid,name in entries.items() if name is None}
        self.hints={}


def _running_processes() -> set[str] | None:
    import psutil
    entries={}
    for process in psutil.process_iter(["name"]):
        pid=process.pid
        if type(pid) is not int or pid<0 or pid in entries:return None
        try:
            value=process.info.get("name")
            name=Path(value).stem.lower() if isinstance(value,str) and value else None
            entries[pid]=name or None
        except (psutil.AccessDenied,psutil.ZombieProcess):
            entries[pid]=None
        except psutil.NoSuchProcess:
            # The enumerated PID actually disappeared during this sample.
            continue
    return _ProcessSample(entries)


def _process_changes(previous,current):
    if previous is None or current is None:return set(),set()
    started=set(current)-set(previous);stopped=set(previous)-set(current)
    if not isinstance(previous,_ProcessSample) or not isinstance(current,_ProcessSample):
        return started,stopped
    # An inaccessible PID may still be the same running instance. Preserve
    # the prior known name only as an uncertainty hint, never as a positive
    # observation or a persistent process history. It expires with that PID.
    for pid in current.unknown:
        hint=previous.entries.get(pid) or previous.hints.get(pid)
        if hint:current.hints[pid]=hint
    # A newly unreadable process might be another instance of a name that
    # just disappeared. Avoid a false aggregate stop on that uncertain edge.
    if current.unknown-previous.unknown:stopped.clear()
    else:stopped.difference_update(current.hints.values())
    # Regaining access to an existing PID isn't evidence it just started.
    started.difference_update(name for pid,name in current.entries.items()
                              if pid in previous.unknown and name)
    return started,stopped


def _battery_percent():
    import psutil
    info = psutil.sensors_battery()
    return None if info is None else int(info.percent)


def _already_claimed(rule,event_key):
    previous=rule.get("last_fired")
    if previous==event_key:return True
    if rule.get("event")!="daily_time" or not isinstance(previous,str):return False
    suffix=":time:"+rule["value"]
    if not previous.endswith(suffix) or not event_key.endswith(suffix):return False
    old_day,new_day=previous[:-len(suffix)],event_key[:-len(suffix)]
    try:
        old=dt.date.fromisoformat(old_day);new=dt.date.fromisoformat(new_day)
    except ValueError:return False
    # The existing canonical date marker is a durable per-rule high-water
    # mark. A wall-clock/date rollback (including timezone changes) must
    # not replace it with an older day and replay an already claimed day.
    return old.isoformat()==old_day and new.isoformat()==new_day and new<=old


def _fire(rule: dict,event_key: str):
    """Claim a durable attempt, then dispatch once; a failed claim never acts."""
    if not isinstance(event_key,str) or not event_key or len(event_key)>200 or any(ord(c)<32 for c in event_key):
        return False
    try:
        with _lock:
            storage=_storage_locked();storage.require_current()
            identifier=rule.get("id")
            current=next((r for r in _rules if r["id"]==identifier),None)
            expected=dict(rule);revision=expected.pop("_revision",None)
            if (current is None or current!=expected or not current.get("enabled")
                    or (revision is not None and revision!=_revisions[identifier])
                    or _already_claimed(current,event_key) or _runner is None or _stop.is_set()):
                return False
            action=safe_action(current["action"])
            updated=[dict(r,last_fired=event_key) if r["id"]==identifier else dict(r) for r in _rules]
            _commit_locked(updated,{identifier})
            claimed_revision=_revisions[identifier]
        # Dispatch is a separately checked in-process boundary: a rule changed
        # after durable claim but before dispatch is suppressed. After dispatch,
        # later disable/delete cannot recall an already started action.
        with _lock:
            storage.require_current()
            live=next((r for r in _rules if r["id"]==identifier),None)
            if (_stop.is_set() or _revisions.get(identifier)!=claimed_revision or _runner is None
                    or live is None or not live.get("enabled") or live.get("action")!=action
                    or live.get("last_fired")!=event_key):
                return False
            runner=_runner
        try:
            runner(action)
            return True
        except Exception as exc:
            # Keep the durable marker: an uncertain action is never automatically
            # retried. last_fired describes the attempted event, not success.
            print("JARVIS event automation action:",type(exc).__name__)
            return False
    except (OSError,ValueError,TypeError) as exc:
        _warn_storage(exc)
        return False


def _watch_snapshot():
    with _lock:
        storage=_storage_locked()
        if storage.issue:return [],{}
        rows=[r for r in _snapshot_locked(True) if r.get("enabled")]
        return rows,{r["id"]:_activation_revisions.get(r["id"]) for r in rows}


def _observe_watched(rows):
    events={r["event"] for r in rows}
    processes=battery=None
    # Only inspect system signals actually needed by an enabled rule.
    # The absence of a requested signal is an unknown baseline, not an
    # empty process set or a zero battery reading.
    if events&{"process_start","process_stop"}:
        try:processes=_running_processes()
        except Exception:pass
    if "battery_below" in events:
        try:battery=_battery_percent()
        except Exception:pass
    return processes,battery


def _run():
    rows,previous_activation=_watch_snapshot()
    previous_processes,previous_battery=_observe_watched(rows)
    while not _stop.wait(POLL_SECONDS):
        rows,activation=_watch_snapshot()
        current_processes,current_battery=_observe_watched(rows)
        started,stopped=_process_changes(previous_processes,current_processes)
        now=dt.datetime.now();today=now.date().isoformat();clock=now.strftime("%H:%M")
        for rule in rows:
            try:
                event,value=rule["event"],rule["value"]
                if event in {"process_start","process_stop","battery_below"}:
                    marker=activation.get(rule["id"])
                    if marker is None or previous_activation.get(rule["id"])!=marker:continue
                if event in {"process_start","process_stop"}:
                    changed=started if event=="process_start" else stopped
                    if value.lower() in changed:
                        _fire(rule,today+":"+event+":"+value.lower()+":"+str(time.time_ns()))
                elif event=="battery_below" and current_battery is not None and previous_battery is not None:
                    if previous_battery>=int(value)>current_battery:
                        _fire(rule,today+":battery:"+value+":"+str(time.time_ns()))
                elif event=="daily_time" and clock>=value:
                    _fire(rule,today+":time:"+value)
            except Exception as exc:
                print("JARVIS event automation poll:",type(exc).__name__)
        previous_processes,previous_battery=current_processes,current_battery
        previous_activation=activation


def start(command_runner: Callable[[str],object] | None=None):
    global _worker,_runner
    if os.name!="nt":return "Автоматизация событий доступна только в Windows."
    try:import psutil
    except Exception:return "Для автоматизации событий требуется компонент psutil."
    with _lock:
        if command_runner is not None:
            _runner=command_runner
        try:_storage_locked().require_current()
        except OSError as exc:
            _warn_storage(exc);return "Автоматизация событий недоступна: файл правил изменён или повреждён."
        if _worker and _worker.is_alive():
            return "Автоматизация событий останавливается." if _stop.is_set() else "Автоматизация событий уже запущена."
        if not any(rule.get("enabled") for rule in _rules):
            return "Нет активных правил автоматизации."
        if _runner is None:
            return "Нет обработчика команд автоматизации событий."
        _stop.clear()
        worker=threading.Thread(target=_run,name="JARVIS-event-automation",daemon=True)
        _worker=worker
        try:worker.start()
        except Exception:
            _worker=None;_stop.set()
            return "Не удалось запустить автоматизацию событий."
    return "Автоматизация событий запущена."


def stop():
    global _worker
    with _lock:
        _stop.set();worker=_worker
    if worker and worker is not threading.current_thread():
        worker.join(timeout=2)
    with _lock:
        if _worker is worker and (worker is None or not worker.is_alive()):
            _worker=None
