"""Explicit, durable typed deferred commands. Never store/replay raw text."""
from __future__ import annotations
from dataclasses import dataclass
import re
import threading
from .paths import data_path
from .durable_once import DurableOnceQueue,finite_clock
from .reminder_command import _duration,_negative_time,normalize

FILE=data_path("deferred_actions.json")
APPS={"discord":"Discord","telegram":"Telegram"}
APP_NAMES={"дискорд":"discord","discord":"discord","телеграм":"telegram","телеграмм":"telegram","telegram":"telegram"}
PREFIX=re.compile(r"^(?:через|спустя)\s+",re.I)
HEAD=re.compile(r"(?:^|\s)(?=(?:открой|запусти|поставь|установи|сделай|громкость)\b)")
ROW_FIELDS={"id","action","created_at","next_at"}

@dataclass(frozen=True)
class ScheduledAction:
    op:str
    arg:str
    def __post_init__(self):
        if type(self.op) is not str or type(self.arg) is not str:raise ValueError("Invalid typed deferred action")
        if self.op=="open" and self.arg in APPS:return
        if self.op=="volume" and re.fullmatch(r"(?:0|[1-9][0-9]?|100)",self.arg):return
        raise ValueError("Unsupported typed deferred action")
    @property
    def label(self):
        return ("Открыть "+APPS[self.arg]) if self.op=="open" else ("Громкость "+self.arg+"%")

def parse_action(text):
    # Match the entire literal; no model text, aliases, dynamic scripts,
    # surrounding clauses, negative actions or unbounded process names.
    t=normalize(text)
    a=re.fullmatch(r"(?:открой|запусти) (дискорд|discord|телеграмм?|telegram)",t)
    if a:return ScheduledAction("open",APP_NAMES[a[1]])
    v=re.fullmatch(r"(?:(?:поставь|установи|сделай) )?громкость (?:на )?(0|[1-9][0-9]?|100)(?: ?%| процент(?:а|ов)?)?",t)
    if v:return ScheduledAction("volume",v[1])
    return None

def parse_delay(text):
    if _negative_time(text):return None
    t=normalize(text)
    one={"секунда":1,"секунду":1,"минута":60,"минуту":60,"час":3600,"полчаса":1800}
    return one[t] if t in one else _duration(t)

def parse_request(text):
    # Preserve the sign before any normalization or punctuation removal.
    if type(text) is not str or len(text)>600:return None
    source=text.strip()
    match=PREFIX.match(source)
    if not match or _negative_time(source):return None
    tail=source[match.end():]
    result=[]
    for split in HEAD.finditer(tail):
        before=tail[:split.start()].strip(" ,")
        when=parse_delay(before)
        action=parse_action(tail[split.end():])
        if when and action:result.append((when,action))
    return result[0] if len(result)==1 else None

def validate_row(row):
    if (type(row) is not dict or set(row)!=ROW_FIELDS or type(row["id"]) is not str
            or not re.fullmatch(r"task-[0-9a-f]{24}",row["id"])
            or not finite_clock(row["created_at"]) or not finite_clock(row["next_at"])
            or not 0<row["next_at"]-row["created_at"]<=366*86400
            or type(row["action"]) is not dict or set(row["action"])!={"op","arg"}):
        raise ValueError("Invalid typed deferred row")
    a=ScheduledAction(**row["action"])
    return {"id":row["id"],"action":{"op":a.op,"arg":a.arg},"created_at":row["created_at"],"next_at":row["next_at"]}

class DeferredManager(DurableOnceQueue):
    def __init__(self,path,handler,*,clock=None,start_worker=True):
        import time
        if not callable(handler):raise ValueError("Trusted deferred action handler is required")
        super().__init__(path,lambda r:handler(ScheduledAction(**r["action"])),validate_row,"task-",clock=clock or time.time,start_worker=start_worker)
    def add(self,action,seconds):
        if type(action) is not ScheduledAction:raise ValueError("Expected validated action")
        checked=ScheduledAction(action.op,action.arg)
        return self._add(seconds,lambda i,c,n:{"id":i,"action":{"op":checked.op,"arg":checked.arg},"created_at":c,"next_at":n})
    def cancel_id(self,identifier=None):
        return self._cancel_matching(lambda rows:rows[-1:] if identifier is None else [r for r in rows if r["id"]==identifier])

_lock=threading.Lock()
_singleton=None
_handler=None

def configure(handler):
    global _handler
    if not callable(handler):raise ValueError("Trusted deferred handler is required")
    with _lock:
        if _handler is not None and _handler is not handler:raise RuntimeError("Deferred handler already configured")
        _handler=handler
    try:FILE.lstat()
    except FileNotFoundError:return "not configured"
    manager()
    return "called"

def manager():
    global _singleton
    with _lock:
        if not callable(_handler):raise RuntimeError("Исполнитель отложенных команд не готов.")
        if _singleton is None or _singleton._closed:_singleton=DeferredManager(FILE,_handler)
        return _singleton

def existing_manager():
    with _lock:return _singleton if _singleton is not None and not _singleton._closed else None

def stop_existing():
    current=existing_manager()
    if current is not None:current.close()

def list_tasks():
    current=existing_manager()
    if current is not None:return current.list_for_ui()
    try:FILE.lstat()
    except FileNotFoundError:return []
    raise OSError("Планировщик отложенных команд не запущен.")

def cancel(identifier=None):
    current=existing_manager()
    if current is None:
        if not list_tasks():return "missing"
    return current.cancel_id(identifier)

def is_request(text):
    """Pure admission predicate; unsupported delayed syntax is reserved too."""
    if type(text) is not str:return False
    t=normalize(text)
    return bool(PREFIX.match(text.strip()) or t in ("покажи отложенные команды","список отложенных команд")
        or re.fullmatch(r"отмени (?:отложенную команду (task-[0-9a-f]{24})|последнюю отложенную команду)",t))

def handle(text):
    """Exact user-utterance entry, returns None if not this capability."""
    import datetime
    if type(text) is not str:return None
    t=normalize(text)
    if t in ("покажи отложенные команды","список отложенных команд"):
        try:rows=list_tasks()
        except (OSError,RuntimeError):return "Не удалось проверить отложенные команды."
        return "\n".join(f'{r["id"]}: {ScheduledAction(**r["action"]).label}, {datetime.datetime.fromtimestamp(r["next_at"]).strftime("%d.%m %H:%M")}' for r in rows) or "Нет отложенных команд."
    match=re.fullmatch(r"отмени (?:отложенную команду (task-[0-9a-f]{24})|последнюю отложенную команду)",t)
    if match:
        try:status=cancel(match[1])
        except (OSError,RuntimeError):return "Не удалось отменить отложенную команду."
        return "Отложенная команда отменена." if status=="cancelled" else "Нет такой ожидающей отложенной команды."
    if not PREFIX.match(text.strip()):return None
    request=parse_request(text)
    if request is None:return "Отложить сейчас можно только открытие Discord/Telegram или установку точной громкости. Другие действия не запланированы."
    seconds,action=request
    try:manager().add(action,seconds)
    except (OSError,RuntimeError,ValueError):return "Не удалось надёжно сохранить отложенную команду. Ничего не запланировано."
    return f"Отложено: {action.label}. Через {seconds} сек. Если JARVIS занят в момент запуска, команда будет пропущена."
