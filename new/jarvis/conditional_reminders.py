"""Durable, time-gated reminder whose exact process must be confirmed absent.

No arbitrary actions, app discovery, UI automation or process termination.
Unknown observations are never absence. The due time is a lower bound.
"""
from __future__ import annotations
import datetime
from dataclasses import dataclass
import re
import threading
from .paths import data_path
from .durable_once import DurableOnceQueue,finite_clock
from .schedule_storage import ScheduleStorageConflict
from .reminder_command import command_body,normalize,split_details

FILE=data_path("conditional_reminders.json")
_FIELDS={"id","message","process","created_at","next_at"}
_PROCESS=re.compile(r"[a-z0-9][a-z0-9_.-]{0,60}\.exe",re.ASCII)
_CANCEL=re.compile(r"отмени условное напоминание (cond-[0-9a-f]{24})")
_LIST=("покажи условные напоминания","список условных напоминаний")
_CONDITION=re.compile(r"\b(?:если|когда|после выхода|после закрытия)\b",re.I)
_SUFFIX=re.compile(r"если (.+?) (?:запущен[ао]?|работает|открыт[ао]?),?\s+после (?:выхода|закрытия)$",re.I)
POLL_SECONDS=5.
STATUS_TTL=15.
PLANNING_STATES={"waiting_due","waiting_process","unknown","ready"}

def _process(value):
    if type(value) is not str:raise ValueError("Некорректное имя процесса")
    name=normalize(value)
    if name in ("steam","стим"):name="steam.exe"
    if not _PROCESS.fullmatch(name) or ".." in name:
        raise ValueError("Укажите точное имя процесса, например Steam.exe или game.exe; не просто «игра».")
    return name

def _message(value):
    if type(value) is not str or not value or len(value)>300 or value!=" ".join(value.split()) or any(ord(c)<32 or 127<=ord(c)<160 for c in value):
        raise ValueError("Некорректный текст напоминания")
    return value

def _outside_quote(text):
    chars=[];closing=None
    for ch in text:
        if closing:
            chars.append(" ")
            if ch==closing:closing=None
        elif ch in ('"',"«","<","'"):
            closing={'"':'"',"«":"»","<":">","'":"'"}[ch];chars.append(" ")
        else:chars.append(ch)
    return "".join(chars)

def _clause(raw):
    if type(raw) is not str:return None
    body=command_body(raw)
    if body is None:return None
    matches=list(_CONDITION.finditer(_outside_quote(body)))
    if not matches:return None
    return body,matches[0].start()

def is_request(text):
    if type(text) is not str:return False
    t=normalize(text)
    return bool(t in _LIST or _CANCEL.fullmatch(t) or _clause(text))

def parse_request(text,*,now=None):
    clause=_clause(text)
    if not clause:raise ValueError("Укажите время, текст и условие явно.")
    body,index=clause
    match=_SUFFIX.fullmatch(normalize(body[index:]))
    if not match:raise ValueError("Пример: напомни завтра в 20:00 «текст» если Steam запущен, после выхода.")
    name=_process(match[1])
    # Existing strict reminder grammar handles time before or after text.
    details=body[:index].strip(" ,;")
    details=details.replace("«",'"').replace("»",'"')
    message,when=split_details(details)
    if not message or not when:raise ValueError("Укажите и текст, и время условного напоминания.")
    now=now or datetime.datetime.now()
    seconds=when.delay_from(now)
    if not 0<seconds<=366*86400:raise ValueError("Допустимый срок до 366 дней.")
    return _message(message),seconds,name

def validate_row(row):
    if (type(row) is not dict or set(row)!=_FIELDS or type(row["id"]) is not str
            or not re.fullmatch(r"cond-[0-9a-f]{24}",row["id"])
            or not finite_clock(row["created_at"]) or not finite_clock(row["next_at"])
            or not 0<row["next_at"]-row["created_at"]<=366*86400
            or _message(row["message"])!=row["message"]
            or _process(row["process"])!=row["process"]):
        raise ValueError("Invalid conditional reminder row")
    return dict(row)

@dataclass(frozen=True)
class ProcessObservation:
    names:frozenset[str]
    complete:bool

def observe(psutil):
    """Read only executable names, never infer from title, path or PID reuse."""
    names=set();pids=set();complete=True
    try:
        clear=getattr(psutil.process_iter,"cache_clear",None)
        if callable(clear):clear()
        for process in psutil.process_iter(["name"]):
            pid=process.pid
            if type(pid) is not int or pid<0 or pid in pids:
                complete=False;continue
            pids.add(pid)
            try:name=process.info.get("name")
            except (psutil.AccessDenied,psutil.ZombieProcess):
                complete=False;continue
            except psutil.NoSuchProcess:continue
            if type(name) is not str or not name:
                complete=False;continue
            names.add(name.casefold())
    except Exception:complete=False
    return ProcessObservation(frozenset(names),complete)

def _sample():
    try:
        import psutil
        return observe(psutil)
    except Exception:return None

def process_state(sample,name):
    """True present, False confirmed absent, None incomplete observation."""
    if type(sample) is not ProcessObservation:return None
    if name in sample.names:return True
    return False if sample.complete else None

def _default_fire(message):
    from . import voice
    voice.speak("Напоминание: "+message)

class ConditionalManager(DurableOnceQueue):
    def __init__(self,path=None,on_fire=None,*,sample=_sample,start_worker=True,clock=None):
        import time
        self._sample=sample
        self._observed={}
        if not callable(sample):raise ValueError("Process sampler unavailable")
        super().__init__(path or FILE,lambda r:(on_fire or _default_fire)(r["message"]),validate_row,"cond-",clock=clock or time.time,start_worker=start_worker)
    def add(self,message,seconds,process):
        message=_message(message);process=_process(process)
        return self._add(seconds,lambda i,c,n:{"id":i,"message":message,"process":process,"created_at":c,"next_at":n})
    def cancel_id(self,identifier):
        return self._cancel_matching(lambda rows:[r for r in rows if r["id"]==identifier])
    def planning_rows(self):
        """Passive view: no process scan; only per-record bounded last state."""
        with self._condition:
            self._require_open()
            now=self.clock()
            rows=self._snapshot()
            active={r["id"] for r in rows}
            self._observed={k:v for k,v in self._observed.items() if k in active}
            result=[]
            for row in rows:
                status="unknown"
                if finite_clock(now):
                    if row["next_at"]>now:status="waiting_due"
                    elif (observed:=self._observed.get(row["id"])) and 0<=now-observed[1]<=STATUS_TTL:
                        status="waiting_process" if observed[0] is True else "ready" if observed[0] is False else "unknown"
                result.append(dict(row,kind="conditional",enabled=True,interval_seconds=0,status=status))
            return result
    def cancel_planning_row(self,identifier,expected):
        if (type(expected) is not dict or set(expected)!=_FIELDS|{"kind","enabled","interval_seconds","status"}
                or expected.get("kind")!="conditional" or expected.get("enabled") is not True
                or type(expected.get("interval_seconds")) is not int or expected["interval_seconds"]!=0
                or type(expected.get("status")) is not str or expected["status"] not in PLANNING_STATES):
            return False
        try:row=validate_row({key:expected[key] for key in _FIELDS})
        except (ValueError,TypeError):return False
        # Display status is observational, not part of durable authorization.
        # The selected ID and entire persisted row must still match exactly.
        result=self.cancel_exact(identifier,row)
        if result:
            with self._condition:self._observed.pop(identifier,None)
        return result
    def _claim_due_locked(self,now):
        if not finite_clock(now):return [],60.
        active={r["id"] for r in self._items}
        self._observed={k:v for k,v in self._observed.items() if k in active}
        due=[r for r in self._items if r["next_at"]<=now]
        if not due:return [],None
        try:self._storage.require_current()
        except OSError:return [],60.
        try:sample=self._sample()
        except Exception:sample=None
        # A positive match or incomplete scan both defer. A process may start
        # after the snapshot; result reports verified absence at sample time.
        states={r["id"]:process_state(sample,r["process"]) for r in due}
        self._observed.update({identifier:(state,now) for identifier,state in states.items()})
        ready=[r for r in due if states[r["id"]] is False]
        if not ready:return [],POLL_SECONDS
        ids={r["id"] for r in ready}
        try:self._commit([r for r in self._items if r["id"] not in ids])
        except ScheduleStorageConflict:return [],60.
        except OSError:return [],POLL_SECONDS
        for identifier in ids:self._observed.pop(identifier,None)
        return sorted((self._validator(r) for r in ready),key=lambda r:(r["next_at"],r["created_at"],r["id"])),None

_lock=threading.Lock()
_singleton=None
def manager():
    global _singleton
    with _lock:
        if _singleton is None or _singleton._closed:_singleton=ConditionalManager()
        return _singleton
def existing_manager():
    with _lock:return _singleton if _singleton is not None and not _singleton._closed else None
def restore():
    try:FILE.lstat()
    except FileNotFoundError:return "not configured"
    manager();return "called"
def stop_existing():
    current=existing_manager()
    if current is not None:current.close()
def list_tasks():
    current=existing_manager()
    if current is not None:return current.list_for_ui()
    try:FILE.lstat()
    except FileNotFoundError:return []
    raise OSError("Планировщик условных напоминаний не запущен.")
def list_planning_rows():
    current=existing_manager()
    if current is not None:return current.planning_rows()
    if not list_tasks():return []
    raise OSError("Планировщик условных напоминаний недоступен.")

def cancel_planning_row(identifier,expected):
    current=existing_manager()
    return current.cancel_planning_row(identifier,expected) if current else False

def handle(text):
    if not is_request(text):return None
    t=normalize(text)
    if t in _LIST:
        try:rows=list_tasks()
        except OSError:return "Не удалось проверить условные напоминания."
        return "\n".join(f'{r["id"]}: {r["message"]}; не ранее {datetime.datetime.fromtimestamp(r["next_at"]).strftime("%d.%m %H:%M")}, после подтверждённого завершения {r["process"]}' for r in rows) or "Нет условных напоминаний."
    match=_CANCEL.fullmatch(t)
    if match:
        current=existing_manager()
        try:status=current.cancel_id(match[1]) if current else ("missing" if not list_tasks() else "missing")
        except OSError:return "Не удалось отменить условное напоминание."
        return "Условное напоминание отменено." if status=="cancelled" else "Нет условного напоминания с таким ID."
    try:message,seconds,process=parse_request(text)
    except ValueError as exc:return str(exc)+" Ничего не запланировано."
    try:row=manager().add(message,seconds,process)
    except (OSError,RuntimeError,ValueError):return "Не удалось надёжно сохранить условное напоминание. Ничего не запланировано."
    return f'Условное напоминание {row["id"]}: не ранее заданного времени, после подтверждённого завершения {process}. Если состояние неизвестно, ожидаю.'