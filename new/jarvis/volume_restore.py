"""One verified, explicitly requested master-volume undo; ephemeral and fail-closed."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass,field
import math,re,threading,time
from . import task_cancel

TTL=60.0
EXPLICIT="верни прежнюю громкость"
PREVIEW="верни как было"
RELATIVE={"сделай погромче","сделай громче","погромче","сделай потише","сделай тише"}
MORE={"прибавь еще","сделай еще громче","еще громче"}
# Exact direct numeric amount, not app/player volume or a multi-action plan.
DIRECT=re.compile(r"(?:(?:установи|поставь|сделай) )?(?:системную )?громкость(?: на| до)? (100|[0-9]{1,2})(?:%| процентов| процента| процент)?")

def normalize(text):
    return " ".join(str(text).casefold().replace("ё","е").split()).strip(" .!?,")

def is_request(text):return normalize(text) in (EXPLICIT,PREVIEW,*MORE)

@dataclass(frozen=True)
class State:
    device:str=field(repr=False)
    scalar:float
    muted:bool
    def valid(self):
        return (type(self.device) is str and 0<len(self.device)<=2048 and type(self.scalar) is float
                and math.isfinite(self.scalar) and 0<=self.scalar<=1 and type(self.muted) is bool)

@dataclass(frozen=True)
class Record:
    before:State
    after:State
    until:float

class VolumeRestore:
    def __init__(self,clock=time.monotonic):
        self._clock=clock;self._lock=threading.RLock();self._generation=0
        self._record=None;self._ambiguous=False;self._active=None
        self._scope=ContextVar("jarvis-volume-direct",default=None)
        self._legacy=ContextVar("jarvis-volume-legacy",default=False)

    def _expire(self):
        if self._record and self._clock()>=self._record.until:
            self._record=None
            self._ambiguous=False

    def stop(self):
        with self._lock:
            self._generation+=1;self._record=None;self._ambiguous=False;self._active=None

    def available(self):
        with self._lock:
            self._expire()
            return self._record is not None and not self._ambiguous

    @contextmanager
    def command_scope(self,text,*,eligible):
        clean=normalize(text)
        with self._lock:
            self._expire()
            self._generation+=1
            request=eligible and is_request(clean)
            candidate=eligible and (DIRECT.fullmatch(clean) is not None or clean in RELATIVE)
            if not request:
                if candidate and (self._record is not None or self._ambiguous):
                    self._record=None;self._ambiguous=True
                elif not candidate and not (eligible and clean in ("пауза","поставь на паузу","продолжай","что уже сделано","покажи текущую задачу")):
                    self._record=None;self._ambiguous=False
            token=(self._generation,candidate and not self._ambiguous,request,clean if candidate else None,task_cancel.generation())
            self._active=token
        marker=self._scope.set(token)
        try:yield
        finally:
            self._scope.reset(marker)
            with self._lock:
                if self._active is token:self._active=None

    @contextmanager
    def direct_legacy_scope(self,eligible):
        marker=self._legacy.set(eligible is True)
        try:yield
        finally:self._legacy.reset(marker)

    def may_track(self):
        token=self._scope.get()
        with self._lock:return bool(token and token is self._active and token[0]==self._generation and token[1] and self._legacy.get())

    def worker_token(self,text):
        # Export only the bounded direct legacy capability, not other ContextVars.
        token=self._scope.get()
        with self._lock:
            return token if self.may_track() and normalize(text)==token[3] else None

    @contextmanager
    def worker_scope(self,token):
        marker=self._scope.set(token)
        direct=self._legacy.set(token is not None)
        try:yield
        finally:
            self._legacy.reset(direct);self._scope.reset(marker)

    def invalidate_other_volume_write(self):
        with self._lock:
            if self._ambiguous:
                # A second direct change may be on a Core worker without a
                # recording token. Do not accidentally reset ambiguity there.
                self._generation+=1;self._record=None;self._active=None
                return
            self.stop()

    def record(self,before,after):
        with self._lock:
            if not self.may_track() or not task_cancel.current(self._scope.get()[4]):return False
            if not (type(before) is State and type(after) is State and before.valid() and after.valid()
                    and before.device==after.device and before.muted==after.muted and before.scalar!=after.scalar):
                self._record=None;return False
            if self._record is not None:
                self._record=None;self._ambiguous=True;return False
            self._record=Record(before,after,self._clock()+TTL)
            admission=self._scope.get()[4]
        if self is session:
            from .task_context import session as task
            task.confirmed("volume",admission=admission)
        return True

    def request(self,text,adapter):
        clean=normalize(text);token=self._scope.get()
        if not is_request(clean) or not token or not token[2]:
            return "not_authorized",None
        with self._lock:
            self._expire()
            if token is not self._active or token[0]!=self._generation or not task_cancel.current(token[4]):return "cancelled",None
            rec=self._record
            if self._ambiguous or rec is None:return "unavailable",None
        try:
            current=adapter.read_exact_volume()
        except Exception:
            current=None
        with self._lock:
            if token is not self._active or token[0]!=self._generation or not task_cancel.current(token[4]):return "cancelled",None
            if self._record is not rec or self._clock()>=rec.until:
                self._record=None;return "unavailable",None
            if current!=rec.after:
                self._record=None;return "changed",None
            if clean==PREVIEW:
                return "preview",round(rec.before.scalar*100)
            # Consume before writing; no retry or automatic rollback.
            self._record=None
        def still_authorized():
            with self._lock:return token is self._active and token[0]==self._generation and self._clock()<rec.until and task_cancel.current(token[4])
        desired=rec.before
        if clean in MORE:
            import ctypes
            level=min(100,round(rec.after.scalar*100)+5)
            if rec.after.muted or level<=round(rec.after.scalar*100):return "unavailable",None
            desired=State(rec.after.device,ctypes.c_float(level/100).value,False)
        try:
            if not still_authorized():return "cancelled",None
            restored=adapter.restore_exact_volume(rec.after,desired,still_authorized)
        except Exception:
            return "unverified",None
        if not still_authorized():return "cancelled",None
        if restored!=desired:return "unverified",None
        with self._lock:
            if not still_authorized():return "cancelled",None
            if clean in MORE and desired!=rec.before:
                self._record=Record(rec.before,desired,self._clock()+TTL)
        if self is session:
            from .task_context import session as task
            task.confirmed("volume" if clean in MORE else "restore",admission=token[4])
        if clean in MORE:return "increased",level
        return "ok",round(rec.before.scalar*100)

session=VolumeRestore()
def result(text):
    from . import audio
    code,level=session.request(text,audio)
    if code=="increased":return True,f"Громкость увеличена до {level}%."
    if code=="ok":return True,f"Прежняя громкость восстановлена: {level}%."
    if code=="preview":return True,f"Вернуть прежнюю громкость {level}%? Скажите «верни прежнюю громкость»."
    return False,{"changed":"Громкость или устройство изменились. Восстановление отменено.",
                  "cancelled":"Восстановление отменено или не подтверждено после остановки.",
                  "unverified":"Не удалось подтвердить восстановление громкости. Проверьте её вручную."}.get(code,
                  "Нет одной недавней подтверждённой операции изменения громкости для восстановления.")
