"""Bounded within-task readback. No task text, arguments, history, files or IO."""
from __future__ import annotations
from dataclasses import dataclass
from datetime import date
import re
import threading
import time
import weakref

from .assistant_capabilities import MAX_STEPS,LABELS,APP_LABELS
from .. import task_cancel

TTL=120.0
_OPERATIONS={
    "open":"window_state","minimize":"window_state","close":"window_state",
    "youtube":"navigation","search":"navigation","volume":"volume_state",
    "time":"clock","date":"calendar","app_state":"app_state",
    "media_pause":"player_state","media_play":"player_state","media_fullscreen":"player_state",
    "spn_next":"episode_navigation","browser_tab":"tab_state",
}
_PROOFS={"window_state":"состояние окна","navigation":"открытие страницы","volume_state":"уровень громкости",
         "clock":"время","calendar":"дата","app_state":"состояние приложения",
         "player_state":"состояние плеера","episode_navigation":"переход к серии; не запуск воспроизведения",
         "tab_state":"состояние вкладки","tab_count":"число вкладок"}
# Keep fixed public strings free of command arguments, even for search/title.
_STATUSES={"done":"подтверждено","skipped":"пропущено","not_confirmed":"не подтверждено",
           "timeout":"время истекло, результат неизвестен","cancelled":"отменено до запуска",
           "uncertain":"действие могло произойти, результат неизвестен"}
_REASONS=frozenset(("","timeout","execution_error","pause_timeout","stopped"))
_REQUEST=frozenset(("результат последнего плана","покажи результат последнего плана",
    "покажи результат плана","что выполнено по плану","что было выполнено по плану",
    "что получилось по плану","какие шаги плана выполнены"))

# Explicit stopped-plan follow-ups are read-only, even if their receipt
# expired. Never allow these ambiguous continuation phrases to fall through
# to a model, legacy replay, or a new action. Ordinary generic questions and
# the still-owned TaskControl pause/resume vocabulary stay unchanged.
_STOPPED_REQUEST=frozenset((
    "продолжи с того места", "продолжи с места остановки",
    "продолжи остановленный план", "возобнови остановленный план",
    "что осталось после остановки", "что еще нужно сделать после остановки",
    "что еще нужно сделать по остановленному плану",
    "какие шаги остались после остановки", "какие шаги не были запущены",
    "какие шаги не были запущены в остановленном плане"))

def is_request(text):
    if type(text) is not str:return False
    clean=" ".join(text.casefold().replace("ё","е").split()).strip(" .!?")
    if clean in _REQUEST:return True
    return 1<=len(text)<=180 and text.isprintable() and clean in _STOPPED_REQUEST

def _op(step):
    name=getattr(step,"op",None)
    return name if type(name) is str and name in _OPERATIONS else "unknown"

@dataclass(frozen=True,slots=True)
class Evidence:
    index:int
    op:str
    status:str
    proof:str|None=None

    @property
    def confirmed(self):return (self.status=="done" and (self.proof==_OPERATIONS.get(self.op) or self.op=="browser_tab" and self.proof=="tab_count") and self.proof in _PROOFS)

def _valid_date(value):
    if type(value) is not str or not re.fullmatch(r"\d{2}\.\d{2}\.\d{4}",value):return False
    try:
        d,m,y=map(int,value.split("."));date(y,m,d)
        return True
    except ValueError:return False

def assess(index,step,result):
    """Adjudicate only source-owned adapter result schemas.
    ActionExecutor success alone is not postcondition proof. No result fields
    are retained except closed status/proof enums; even valid read-only values
    stay in the normal immediate UI result and never enter this receipt.
    """
    op=_op(step)
    def row(status,proof=None):return Evidence(index,op,status,proof)
    if op=="unknown" or type(index) is not int or not 0<=index<MAX_STEPS:return row("not_confirmed")
    # Exact locally registered action result; absence/mismatch is not proof.
    if getattr(result,"action_id",None)!="assistant."+op:return row("not_confirmed")
    error=getattr(result,"error_code",None)
    if error=="timeout":return row("timeout")
    data=getattr(result,"data",None)
    if type(data) is not dict:return row("not_confirmed")
    condition=data.get("condition")
    if condition is not None:
        if getattr(step,"condition",None) is None:return row("not_confirmed")
        if condition=="skipped":return row("skipped")
        return row("not_confirmed") # unknown or malformed condition is not success
    if getattr(result,"success",False) is not True or error is not None:return row("not_confirmed")
    value=data.get("value")
    proof=_OPERATIONS[op]
    if op=="time":
        valid=set(data)=={"value"} and type(value) is str and re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d",value) is not None
    elif op=="date":valid=set(data)=={"value"} and _valid_date(value)
    elif op=="app_state":
        name=APP_LABELS.get(getattr(step,"arg",None))
        valid=set(data)=={"value"} and type(value) is str and name is not None and value in (name+": запущен",name+": не запущен")
    elif op=="spn_next":
        valid=(set(data)=={"ok","value","readback"} and data["ok"] is True and
               data["readback"]=="episode_navigation" and type(value) is str and
               re.fullmatch(r"Переход к сезону \d{1,2}, серии \d{1,2} подтверждён\. Команду воспроизведения JARVIS не отправлял\.",value) is not None)
    elif op=="browser_tab" and getattr(step,"arg",None)=="count":
        proof="tab_count"
        m=re.fullmatch(r"В связанном окне открыто вкладок: ([1-9]\d{0,2})\.",value) if type(value) is str else None
        valid=set(data)=={"value"} and m is not None and 1<=int(m[1])<=500
    else:valid=set(data)=={"value"} and value is True
    return row("done",proof) if valid else row("not_confirmed")

@dataclass(frozen=True,slots=True)
class Receipt:
    rows:tuple[Evidence,...]
    reason:str
    interrupted:bool=False
    def summary(self):
        lines=["Итог остановленного плана: подтверждения до остановки (не текущее состояние):"
               if self.interrupted else "Итог последнего плана на момент выполнения (не текущее состояние):"]
        for row in self.rows:
            label=LABELS.get(row.op,"Действие")
            detail=f" ({_PROOFS[row.proof]})" if row.confirmed else ""
            lines.append(f"{row.index+1}. {label}: {_STATUSES[row.status]}{detail}.")
        if any(r.status in ("timeout","uncertain","not_confirmed") for r in self.rows):
            lines.append("Не подтверждённые действия не считаются выполненными.")
        if self.interrupted:
            unlaunched=[f"{r.index+1}. {LABELS.get(r.op,'Действие')}" for r in self.rows if r.status=="cancelled"]
            if unlaunched:
                lines.append("Подтверждены отмены до запуска: "+"; ".join(unlaunched)+".")
            else:
                lines.append("Нет записанных подтверждений отмены до запуска.")
            if any(r.status in ("timeout","uncertain","not_confirmed") for r in self.rows):
                lines.append("По неподтверждённым результатам нельзя считать, что шаг не запускался. Сначала проверьте фактическое состояние.")
            lines.append("Повторных действий не выполняю. Стоп не отменяет уже выполненные операции.")
            lines.append("Остановленный план не возобновляю. Для следующего действия сформулируйте новую явную команду.")
        else:
            lines.append("Это только исторический итог. Ничего не запускаю по нему.")
        return "\n".join(lines)

class Ledger:
    def __init__(self,store,token,count,cancel):
        if type(count) is not int or not 1<=count<=MAX_STEPS:raise ValueError("task bounds")
        self._store,self._token,self._cancel=store,token,cancel
        self._rows=[None]*count
        self._sealed=False

    def dependencies(self,requires):
        # A step may depend only on successful, verified earlier results.
        if self._sealed or self._cancel.is_set() or not self._store.active(self._token):return False
        return all(type(i) is int and 0<=i<len(self._rows) and
                   self._rows[i] is not None and self._rows[i].confirmed for i in requires)

    def record(self,row):
        if (self._sealed or self._cancel.is_set() or not self._store.active(self._token) or type(row) is not Evidence or
                type(row.index) is not int or not 0<=row.index<len(self._rows) or self._rows[row.index] is not None or
                row.op not in {*_OPERATIONS,"unknown"} or row.status not in _STATUSES or
                (row.status=="done" and not row.confirmed) or (row.status!="done" and row.proof is not None)):
            return False
        self._rows[row.index]=row
        self._store._advance(self._token,row)
        return True

    def skip(self,index,step,status="skipped"):
        if status not in ("skipped","cancelled","uncertain"):return False
        return self.record(Evidence(index,_op(step),status))

    def finish(self,view):
        if self._sealed:return False
        self._sealed=True
        if self._cancel.is_set():
            # Local task-card STOP has not necessarily advanced the global
            # generation. Only an exactly bound stopped controller may freeze
            # its already verified evidence; caller-supplied view is not proof.
            return self._store._freeze_local(self._token,self._cancel)
        if not self._store.active(self._token) or not getattr(view,"terminal",False):return False
        states=getattr(view,"states",())
        steps=getattr(view,"steps",())
        if type(states) is not tuple or type(steps) is not tuple or len(states)!=len(self._rows) or len(steps)!=len(states):return False
        final=[]
        for i,(state,step,row) in enumerate(zip(states,steps,self._rows)):
            op=_op(step)
            # Missing or conflicting controller evidence never becomes a
            # verified success, even if a control reports "done".
            if row is not None and row.op==op and (state==row.status or state=="uncertain" and row.status=="timeout"):
                final.append(row)
            else:
                status=state if state in ("skipped","cancelled","uncertain") else "not_confirmed"
                final.append(Evidence(i,op,status))
        reason=getattr(view,"reason","")
        if reason not in _REASONS:reason="execution_error"
        return self._store._publish(self._token,Receipt(tuple(final),reason),self._cancel)

class ResultContext:
    """One RAM-only immutable receipt for an explicit follow-up, never action authority."""
    def __init__(self,clock=time.monotonic,ttl=TTL):
        self._clock=clock
        self._ttl=min(TTL,max(0.01,float(ttl)))
        self._lock=threading.RLock()
        self._generation=object()
        self._receipt=None
        self._expires=0.0
        self._history=None
        self._admission=None
        self._control_ref=None

    _live=None
    def begin(self,count,cancel,steps=(),*,control=None):
        # STOP changes the global generation before it signals individual
        # events. A receipt started before that boundary cannot be published.
        admission=task_cancel.generation()
        from .. import task_memory_history
        history=task_memory_history.capture() if self is session else None
        owner=None
        if control is not None:
            from .task_steering import TaskControl
            # Source-owned exact controller; no duck-typed event, stale plan or
            # strong reference to a graph containing user targets.
            if (type(control) is TaskControl and type(cancel) is threading.Event
                    and control.cancel_event is cancel and control.accepts(steps,cancel)):
                owner=weakref.ref(control)
        with self._lock:
            from .. import automatic_memory
            self._auto_stamp=automatic_memory.ticket()
            self._history=history
            self._admission=admission
            self._control_ref=owner
            self._generation=object();self._receipt=None;self._expires=0.0
            ledger=Ledger(self,self._generation,count,cancel)
            self._live=(tuple(_op(s) for s in steps),[None]*count,cancel,self._clock()+self._ttl) if len(steps)==count else None
            return ledger

    def active(self,token):
        with self._lock:
            return token is self._generation and task_cancel.current(self._admission) and task_cancel.admitted()

    def _advance(self,token,row):
        with self._lock:
            if self.active(token) and self._live:
                ops,rows,cancel,_=self._live
                if (not cancel.is_set() and ops[row.index]==row.op and rows[row.index] is None):
                    rows[row.index]=row
                    # A racing STOP may invalidate shared evidence before
                    # this commit. Do not upgrade a frozen local/global receipt.
                    if cancel.is_set() or not self.active(token):
                        rows[row.index]=None

    def progress(self,*,breakdown=False):
        """Action metadata only. Neither plan arguments nor runnable steps escape."""
        with self._lock:
            receipt=self.snapshot()
            if receipt:
                rows=receipt.rows
                status=("cancelled" if receipt.interrupted else
                        "confirmed" if all(r.confirmed or r.status=="skipped" for r in rows) else "unknown")
                result=dict(steps=tuple(r.op for r in rows),remaining=(),confirmed=sum(r.confirmed for r in rows),status=status)
                if breakdown:
                    # Derive mutually exclusive counts in the same lock as the
                    # step list. Preserve existing progress() callers verbatim.
                    skipped=sum(r.status=="skipped" for r in rows)
                    cancelled=sum(r.status=="cancelled" for r in rows)
                    uncertain=sum(r.status in ("timeout","uncertain") for r in rows)
                    missing=len(rows)-result["confirmed"]-skipped-cancelled-uncertain
                    result["counts"]=(skipped,cancelled,uncertain,missing)
                return result
            if not self._live:return None
            ops,rows,cancel,until=self._live
            if self._clock()>=until:
                self._live=None
                self._control_ref=None
                return None
            stopped=cancel.is_set() or not task_cancel.current(self._admission)
            return dict(steps=ops,remaining=() if stopped else tuple(i for i,row in enumerate(rows) if row is None),
                        confirmed=sum(row is not None and row.confirmed for row in rows),status="cancelled" if stopped else "planned")

    def revoke(self):
        with self._lock:
            self._live=None
            self._control_ref=None
            self._generation=object();self._receipt=None;self._expires=0.0;self._history=None;self._admission=None

    def interrupt(self):
        """Freeze an interrupted live ledger after global STOP; RAM evidence only.

        STOP has already advanced task_cancel.generation(). Only pre-bound,
        recorded adapter evidence is carried to the new read generation. An
        absent/conflicting result is uncertain, never a successful or runnable
        step. Do not persist, extend the original TTL, or retry any operation.
        Explicit clear/revoke still erases every receipt.
        """
        with self._lock:
            now=self._clock()
            admission=task_cancel.generation()
            kept=None
            deadline=0.0
            if self._admission is not None and self._admission!=admission:
                if self._live:
                    ops,rows,_,until=self._live
                    if now<until:
                        final=[]
                        for i,(op,row) in enumerate(zip(ops,rows)):
                            if (type(row) is Evidence and row.index==i and row.op==op and
                                    row.status in _STATUSES and
                                    (row.confirmed if row.status=="done" else row.proof is None)):
                                final.append(row)
                            else:
                                final.append(Evidence(i,op,"uncertain"))
                        kept=Receipt(tuple(final),"stopped",interrupted=True)
                        deadline=until
            if (kept is None and self._live is None and self._receipt is not None
                    and self._receipt.interrupted and now<self._expires):
                # Repeated STOP (or duplicate reset for its same epoch)
                # invalidates queued reads, not historical evidence.
                # Never refresh the original expiry.
                kept=self._receipt
                deadline=self._expires
            self._live=None
            self._control_ref=None
            self._generation=object()
            self._receipt=kept
            self._expires=deadline
            self._history=None
            self._admission=admission if kept is not None else None
            self._auto_stamp=None

    def _freeze_local(self,token,cancel):
        """Freeze an exact local STOP result without changing global admission.

        Never hold the memory lock while reading the controller lock. Capture
        identity first, read only synchronized closed metadata, then recheck
        the same live token/Event/controller/epoch/deadline before publishing.
        """
        with self._lock:
            ref=self._control_ref
            if (token is not self._generation or self._live is None
                    or self._live[2] is not cancel or not cancel.is_set()
                    or ref is None or not self.active(token)):
                return False
            admission=self._admission
            control=ref()
            if control is None or control.cancel_event is not cancel:return False
        # No memory lock held here. Only this bound TaskControl owns the read.
        try:metadata=control.stopped_metadata(cancel)
        except Exception:return False
        if (type(metadata) is not tuple or len(metadata)!=2 or
                type(metadata[0]) is not tuple or type(metadata[1]) is not tuple):
            return False
        with self._lock:
            if (token is not self._generation or self._control_ref is not ref or ref() is not control
                    or control.cancel_event is not cancel
                    or self._live is None or self._live[2] is not cancel or not cancel.is_set()
                    or self._admission!=admission or not self.active(token)):
                return False
            ops,rows,_,until=self._live
            live_ops,states=metadata
            if (self._clock()>=until or live_ops!=ops or len(states)!=len(ops)
                    or any(type(s) is not str or s not in
                           ("done","not_confirmed","skipped","cancelled","uncertain") for s in states)):
                return False
            final=[]
            for i,(op,row,state) in enumerate(zip(ops,rows,states)):
                matched=(type(row) is Evidence and row.index==i and row.op==op
                         and row.status in _STATUSES
                         and (row.confirmed if row.status=="done" else row.proof is None)
                         and (row.status==state or row.status=="timeout" and state=="uncertain"))
                if matched:
                    final.append(row)
                elif row is None and state=="cancelled":
                    # The exact controller proves a pending step was cancelled
                    # without a claim; no estimate from sequential numbering.
                    final.append(Evidence(i,op,"cancelled"))
                else:
                    # Active claim, done without ledger evidence, failed probe
                    # or conflicting metadata does not prove non-execution.
                    final.append(Evidence(i,op,"uncertain"))
            self._live=None
            self._control_ref=None
            self._generation=object()
            self._receipt=Receipt(tuple(final),"stopped",interrupted=True)
            self._expires=until
            self._history=None
            self._auto_stamp=None
            # Keep the original global admission; only the exact stopped
            # local plan loses its execution token. Other tasks are untouched.
            return True

    def _publish(self,token,receipt,cancel):
        with self._lock:
            if not self.active(token) or cancel.is_set() or type(receipt) is not Receipt:return False
            if (receipt.interrupted is not False or type(receipt.rows) is not tuple or not 1<=len(receipt.rows)<=MAX_STEPS or receipt.reason not in _REASONS
                    or any(type(row) is not Evidence or row.index!=i or
                           row.op not in {*_OPERATIONS,"unknown"} or row.status not in _STATUSES or
                           (row.status=="done" and not row.confirmed) or
                           (row.status!="done" and row.proof is not None)
                           for i,row in enumerate(receipt.rows))):return False
            self._live=None
            self._control_ref=None
            self._receipt=receipt;self._expires=self._clock()+self._ttl
            stamp=getattr(self,"_auto_stamp",None)
            history=self._history;self._history=None
        confirmed=sum(row.confirmed for row in receipt.rows)
        if confirmed:
            from .. import task_memory_history
            task_memory_history.persist(history,"plan",confirmed,len(receipt.rows))
            if self is session and stamp is not None and not cancel.is_set():
                from .. import automatic_memory
                automatic_memory.receipt(receipt.rows,stamp)
        return True

    def snapshot(self):
        with self._lock:
            if self._receipt is not None:
                if self._clock()>=self._expires:
                    self._receipt=None;self._expires=0.0
                elif not task_cancel.current(self._admission):
                    # No rendering across STOP. If already historical, retain
                    # only for interrupt() to re-fence it, without TTL renewal.
                    if not self._receipt.interrupted:
                        self._receipt=None;self._expires=0.0
                    return None
            return self._receipt

    def read(self):
        with self._lock:
            token=(self._generation,task_cancel.generation())
            found=self.snapshot()
            message=found.summary() if found else "Нет свежего итога плана. Ничего не выполняю."
            return token,found,message

    def valid_read(self,token,receipt):
        with self._lock:
            return (type(token) is tuple and len(token)==2 and token[0] is self._generation
                    and task_cancel.current(token[1]) and task_cancel.admitted()
                    and self.snapshot() is receipt)

    def describe(self):
        _,found,message=self.read()
        return bool(found),message

session=ResultContext()
