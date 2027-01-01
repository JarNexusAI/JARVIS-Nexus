"""Short-lived verified command context, separate from opt-in chat preferences."""
from __future__ import annotations

import threading
import time
from . import verified_context, task_context, task_cancel

_lock = threading.RLock()
_last_heard = ""
_heard_at = None
_context = verified_context.Context(verified_context.NativeBackend())

def note_heard(text: str):
    global _last_heard, _heard_at
    with _lock:
        _last_heard = str(text or "")[:500]
        _heard_at = time.monotonic()

def last_heard() -> str:
    with _lock:
        if _heard_at is None or not 0 <= time.monotonic() - _heard_at <= verified_context.TTL:
            return ""
        return _last_heard

def context_intent(text):
    from .core import task_memory
    if task_memory.is_request(text):return "task_result"
    from . import task_memory_history
    if task_memory_history.is_request(text):return "task_history"
    if verified_context.app_receipt_request(text):return "app_receipt"
    if _context.can_minimize_named(text):return "named_minimize"
    return task_context.session.intent(text) or verified_context.intent(text)

def app_receipt_request(text):
    return verified_context.app_receipt_request(text)

def read_app_receipt():
    # Both task boundary and exact verified-window receipt; neither scope or
    # TTL is renewed by this historical read.
    generation=task_context.session.ticket()
    receipt,message=_context.read_app_receipt()
    return generation,receipt,message

def valid_app_receipt(generation,receipt):
    return (generation==task_context.session.ticket()
            and _context.valid_app_receipt(receipt)
            and generation==task_context.session.ticket())



def tracks_app(command):
    return verified_context.app_target(command) is not None

def begin(command):
    named=_context.can_minimize_named(command)
    if (verified_context.app_target(command) or verified_context.named_minimize(command)) and task_cancel.admitted():
        from . import youtube
        youtube.cancel_pending_playback()
    task_context.session.begin(command,window_reference=named)
    if named or task_context.session.intent(command):return _context.sequence
    return _context.begin(command)

def begin_plan():
    if not task_cancel.admitted():return False
    from . import youtube
    youtube.cancel_pending_playback()
    _context.clear()
    return task_context.session.begin_plan()

def resolve(text: str) -> str:
    """Only an explicitly repeated safe read-only query can be rewritten."""
    return _context.safe_repeat(text) or text

def perform(text):
    from .core import task_memory
    if task_memory.is_request(text):
        ok,message=task_memory.session.describe()
        return verified_context.Outcome(ok,message)
    if verified_context.app_receipt_request(text):
        return verified_context.Outcome(False,"Контекст окна доступен только отдельным запросом пользователя. Ничего не выполнялось.")
    op=task_context.session.intent(text)
    if op:return task_context.session.perform(op,_context)
    ticket=task_context.session.ticket()
    if verified_context.named_minimize(text):
        if not _context.can_minimize_named(text):return verified_context.Outcome(False,"Последнее окно изменилось. Назовите приложение явно.")
        text="сверни его"
    action=verified_context.intent(text)
    if not task_cancel.admitted():return verified_context.Outcome(False,"Команда остановлена.")
    result=_context.act(text)
    if result and result.ok and action in ("minimize","restore"):
        if not task_context.session.confirmed("window",expected=ticket):
            return verified_context.Outcome(False,"Результат окна не сохранён после остановки; проверьте его состояние.")
    return result

def commit(ticket, command, succeeded):
    generation=task_context.session.ticket()
    if not task_cancel.admitted():return False
    ok=_context.commit(ticket, command, succeeded)
    if ok:
        tracked=tracks_app(command)
        if _context._active(ticket) and task_context.session.confirmed("window" if tracked else "read",expected=generation) and _context._active(ticket):
            if tracked:_context.mark_confirmed_app_receipt(ticket,generation[1])
            return True
        _context.revoke_verified(ticket)
        return False
    return ok

def revoke_verified(ticket):
    _context.revoke_verified(ticket)

def commit_verified(ticket,target,*,stopped=lambda:False):
    generation=task_context.session.ticket()
    if not task_cancel.admitted():return False
    ok=_context.commit_verified(ticket,target,stopped=stopped)
    if ok:
        if _context._active(ticket) and task_context.session.confirmed("window",expected=generation,stopped=stopped) and _context._active(ticket):
            _context.mark_confirmed_app_receipt(ticket,generation[1],stopped=stopped)
            return True
        _context.revoke_verified(ticket)
        return False
    return ok

def remember(command: str, success: bool = True):
    """Legacy compatibility: never derive a window from a raw command string."""
    # Only admitted direct-command commit() may bind or refresh memory.
    return False

def clear_context():
    from .core import task_memory
    _context.clear()
    task_memory.session.revoke()
    task_context.session.stop()

def model_context():
    """Only the chosen display name. The verified window handle stays local."""
    from . import assistant_name
    return assistant_name.current.data()

def context_snapshot() -> dict:
    """Metadata only; no command history, process path, title or handle."""
    return {"last_command": "", "last_app": "", "previous_app": "",
            "last_site": "", "last_file": "", **_context.snapshot()}

def reset():
    # Global STOP uses reset() only after the generation fence was advanced.
    # Revoke all executable context; retain only immutable historical evidence
    # from the interrupted plan. clear_context() remains a full erasure point.
    global _last_heard, _heard_at
    from .core import task_memory
    _context.clear()
    task_memory.session.interrupt()
    task_context.session.stop()
    with _lock:
        _last_heard, _heard_at = "", None
