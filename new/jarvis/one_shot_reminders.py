"""Persistent one-shot reminder delivery; no arbitrary executable callback."""
from __future__ import annotations
import re
import threading
from .paths import data_path
from .durable_once import DurableOnceQueue,finite_clock
from .reminder_command import normalize

FILE=data_path("one_shot_reminders.json")
_FIELDS={"id","message","interval_seconds","next_at","created_at","enabled","kind"}

def _message(value):
    if type(value) is not str:raise ValueError("Ожидается текст напоминания.")
    text=" ".join(value.split())
    if not text or len(text)>300 or any(ord(c)<32 or 127<=ord(c)<160 for c in value):raise ValueError("Некорректный текст напоминания.")
    return text

def validate_row(row):
    if (type(row) is not dict or set(row)!=_FIELDS or type(row["id"]) is not str
            or not re.fullmatch(r"once-[0-9a-f]{11}",row["id"])
            or row["kind"]!="once" or row["enabled"] is not True
            or type(row["interval_seconds"]) is not int or row["interval_seconds"]!=0
            or _message(row["message"])!=row["message"]
            or not finite_clock(row["created_at"]) or not finite_clock(row["next_at"])
            or not 0<row["next_at"]-row["created_at"]<=366*86400):
        raise ValueError("Некорректная запись разового напоминания.")
    return dict(row)

class OneShotManager(DurableOnceQueue):
    def __init__(self,path=None,on_fire=None,*,start_worker=True,clock=None):
        import time
        callback=on_fire or _default_fire
        super().__init__(path or FILE,lambda r:callback(r["message"]),validate_row,"once-",clock=clock or time.time,start_worker=start_worker,id_length=11)
    def add(self,message,seconds,expected_rows=None,*,stop=None):
        text=_message(message)
        return self._add(seconds,lambda i,c,n:{"id":i,"message":text,"interval_seconds":0,"next_at":n,"created_at":c,"enabled":True,"kind":"once"},expected_rows,stop=stop)
    def cancel_text(self,label=""):
        text=normalize(label)
        return self._cancel_matching(lambda rows:([r for r in rows if normalize(r["message"])==text] if text else rows[-1:]))

def _default_fire(message):
    from . import voice
    voice.speak("Напоминание: "+message)

_singleton=None
_lock=threading.Lock()

def manager():
    global _singleton
    with _lock:
        if _singleton is None or _singleton._closed:_singleton=OneShotManager()
        return _singleton

def existing_manager():
    with _lock:return _singleton if _singleton is not None and not _singleton._closed else None

def restore():
    # A passive read/list cannot activate latent reminders. Only startup or
    # explicit schedule creation may start the worker.
    try:FILE.lstat()
    except FileNotFoundError:return "not configured"
    manager()
    return "called"

def list_for_ui():
    current=existing_manager()
    if current is not None:return current.list_for_ui()
    try:FILE.lstat()
    except FileNotFoundError:return []
    raise OSError("Планировщик разовых напоминаний не запущен.")

def add(message,seconds,expected_rows=None):
    return manager().add(message,seconds,expected_rows)

def cancel_exact(identifier,expected):
    current=existing_manager()
    if current is None:
        if not list_for_ui():return False
    return current.cancel_exact(identifier,expected)

def cancel_text(label=""):
    current=existing_manager()
    if current is None:
        if not list_for_ui():return "missing"
    return current.cancel_text(label)

def stop_existing():
    current=existing_manager()
    if current is not None:current.close()
