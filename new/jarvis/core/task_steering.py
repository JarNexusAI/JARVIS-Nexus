"""Session-only control of an explicitly approved bounded plan. No IO or new action authority."""
from dataclasses import dataclass, replace
import re
import threading
import time

PAUSE = frozenset(("пауза", "пауза плана", "поставь план на паузу", "приостанови план", "приостанови выполнение", "пауза выполнения"))
RESUME = frozenset(("продолжи план", "продолжай план", "продолжить план", "возобнови план", "выполни план"))
STOP = frozenset(("отмени план", "останови план", "останови выполнение плана", "больше ничего не делай", "отмена плана"))
APPS = {"телеграм":"telegram", "телеграмм":"telegram", "telegram":"telegram", "дискорд":"discord", "discord":"discord"}
NEG = {"открывай":"open", "запускай":"open", "закрывай":"close", "сворачивай":"minimize", "разворачивай":"open"}
CORRECTION = re.compile(r"^(?:хотя нет|нет|лучше|поменяй|исправь)[ ,:]+")
TERMINAL = frozenset(("done", "skipped", "not_confirmed", "uncertain", "cancelled"))
# Exact live-status requests only. Historical REPORT remains unchanged outside
# a running plan; bare status never becomes an action or a model instruction.
CURRENT_STATUS=frozenset(("что ты сейчас делаешь","что ты делаешь сейчас","что сейчас делаешь",
                         "что ты делаешь","что осталось","на каком шаге","на каком ты шаге",
                         "на каком шаге сейчас","какой сейчас шаг","какой шаг сейчас",
                         "сколько шагов осталось","статус текущего плана","статус плана",
                         "что сейчас выполняется","что осталось выполнить","покажи прогресс"))
LIVE_STATUS=CURRENT_STATUS|frozenset(("что мы делали","что уже сделано","что уже сделал",
    "что ты сделал","что мы сделали","покажи текущую задачу","что осталось по плану"))
def current_status(text):
    from .assistant_plan import normalize
    return type(text) is str and 1<=len(text)<=180 and text.isprintable() and normalize(text) in CURRENT_STATUS


@dataclass(frozen=True)
class Edit:
    kind: str
    op: str
    arg: str

@dataclass(frozen=True)
class Steering:
    kind: str
    edits: tuple[Edit, ...] = ()
    skip_index: int|None = None


def parse_steering(text):
    # No model-generated actions, generic command fallback, fuzzy matches or
    # partial edits. Every correction must independently match a literal span.
    from .assistant_plan import normalize, match
    if type(text) is not str or not 1 <= len(text) <= 400 or any(c in text for c in "\r\n\t"):
        return None
    clean=normalize(text)
    if len(text)<=180 and text.isprintable() and clean in LIVE_STATUS:return Steering("status")
    if len(text)<=180 and text.isprintable():
        # Request a confirmation card, never directly cancel a step.
        # An ordinal refers to stable plan numbering, not list position.
        if clean in ("пропусти следующий шаг","следующий шаг пропусти","пропустить следующий шаг"):
            return Steering("skip_select")
        if clean in ("пропусти текущий шаг","текущий шаг пропусти","пропустить текущий шаг"):
            return Steering("skip_current")
        m=re.fullmatch(r"(?:пропусти|пропустить) шаг ([1-9]|10)|шаг ([1-9]|10) пропусти",clean)
        if m:return Steering("skip_select",skip_index=int(m[1] or m[2])-1)
    if clean in PAUSE:return Steering("pause")
    if clean in RESUME:return Steering("resume")
    if clean in STOP:return Steering("stop")
    marked=bool(CORRECTION.match(clean))
    clean=CORRECTION.sub("",clean,count=1)
    parts=re.split(r"[,;]\s*(?:а\s+|и\s+)?|\s+а\s+",clean)
    if not 1<=len(parts)<=4:return Steering("invalid") if marked else None
    edits=[]
    app_names="дискорд|discord|телеграмм?|telegram"
    verbs="открывай|запускай|закрывай|сворачивай|разворачивай"
    for part in parts:
        part=part.strip(" ,;")
        m=re.fullmatch(rf"не ({verbs}) ({app_names})",part)
        if m:edits.append(Edit("remove",NEG[m[1]],APPS[m[2]]));continue
        m=re.fullmatch(rf"({app_names}) не ({verbs})",part)
        if m:edits.append(Edit("remove",NEG[m[2]],APPS[m[1]]));continue
        # Match exactly the already supported absolute-volume grammar.
        # Other operations (notably relative volume, timer or alarm) are
        # intentionally not implemented as steering edits.
        part=re.sub(r"^громкость (?:поставь|сделай|установи) ","громкость ",part)
        step=match(part)
        if step is not None and step.op=="volume" and re.match(r"^(?:(?:поставь|сделай|установи|выставь|измени) )?громкость\b",part):
            edits.append(Edit("replace","volume",step.arg));continue
        return Steering("invalid") if marked or edits or part.startswith("не ") else None
    return Steering("edit",tuple(edits)) if edits else None


def _same_plan(left,right):
    # Step.requires intentionally has compare=False in the original dataclass.
    # Authorization binds the actual graph (including future condition fields).
    if len(left)!=len(right):return False
    return all(type(a) is type(b) and vars(a)==vars(b) for a,b in zip(left,right))


@dataclass(frozen=True)
class Claim:
    index: int
    step: object
    nonce: object

@dataclass(frozen=True)
class View:
    steps: tuple
    states: tuple[str,...]
    active: int|None
    paused_requested: bool
    terminal: bool
    reason: str
    revision: int
    values: tuple[str|None,...]

    @property
    def paused(self):return self.paused_requested and self.active is None and not self.terminal

    def status_summary(self):
        """Read-only fixed labels and counts for this exact approved snapshot."""
        from .assistant_capabilities import LABELS
        count=self.states.count
        total=len(self.states)
        def label(i):return LABELS.get(self.steps[i].op,"Действие")
        # validated_graph allows only earlier dependencies. Propagate a
        # failed prerequisite through the snapshot, without changing the
        # executor's pending states or predicting success for other steps.
        pending=[]
        blocked={}
        for i,state in enumerate(self.states):
            if state!="pending":continue
            for j in self.steps[i].requires:
                if j in blocked or self.states[j] in ("cancelled","skipped","not_confirmed","uncertain"):
                    blocked[i]=blocked.get(j,j)
                    break
            else:
                pending.append(i)
        lines=[]
        if self.terminal:
            lines.append("План остановлен." if self.reason=="stopped" else "Выполнение плана завершено.")
        elif self.active is not None and self.states[self.active]=="active":
            i=self.active
            lines.append(f"Текущий шаг {i+1} из {total}: {label(i)}. Результат пока не подтверждён.")
            if self.paused_requested:lines.append("Пауза запрошена после текущего шага.")
        elif self.paused:
            lines.append("План на паузе. Сейчас шаг не выполняется.")
        else:
            lines.append("Сейчас нет запущенного шага плана.")
        lines.append(f"Подтверждено: {count('done')} из {total}. Ожидают запуска: {len(pending)}.")
        if pending:
            lines.append("Остались: "+", ".join(f"{i+1}. {label(i)}" for i in pending)+".")
        if blocked:
            lines.append("Заблокированы до запуска (нет подтверждения обязательного шага):")
            lines.extend(f"{i+1}. {label(i)} — нет подтверждения шага {root+1}."
                         for i,root in blocked.items())
        if count("skipped"):lines.append(f"Пропущено: {count('skipped')}.")
        if count("cancelled"):lines.append(f"Отменено до запуска: {count('cancelled')}.")
        if count("not_confirmed"):lines.append(f"Результат не подтверждён: {count('not_confirmed')}.")
        if count("uncertain"):lines.append(f"Исход неизвестен: {count('uncertain')}; действие могло изменить состояние.")
        return "\n".join(lines)

    def summary(self):
        names={"pending":"ожидает", "active":"начат (результат ещё не подтверждён)",
               "done":"подтверждён", "cancelled":"отменён до запуска",
               "skipped":"пропущен", "not_confirmed":"результат не подтверждён",
               "uncertain":"не подтверждён: мог уже изменить состояние"}
        lines=[f"{i+1}. {s.label} — {names[state]}"+(f": {self.values[i]}" if self.values[i] else "") for i,(s,state) in enumerate(zip(self.steps,self.states))]
        if self.paused_requested and not self.terminal:
            lines.append("Пауза после текущего шага." if self.active is not None else "План на паузе.")
            lines.append("Для запуска оставшихся шагов скажите «продолжи план».")
        if self.reason=="stopped":lines.append("Остановка запрошена. Неотменённые изменения не откатывались.")
        if self.reason=="timeout":lines.append("Истекло время действия. Оставшиеся шаги отменены.")
        if self.reason=="pause_timeout":lines.append("Истекло время ожидания продолжения. Оставшиеся шаги отменены.")
        if self.reason=="execution_error":lines.append("План прерван; проверьте неподтверждённые действия.")
        return "\n".join(lines)


class TaskControl:
    """Bound to one approved task. Stable indices and one claimed action at a time."""
    def __init__(self,steps,cancel_event,*,clock=time.monotonic,pause_timeout=60.0):
        from .. import task_cancel
        # Capture before validation or other work; never recapture in a worker.
        admission=task_cancel.generation()
        if not task_cancel.admitted():cancel_event.set()
        from .assistant_plan import validated_graph
        if not validated_graph(steps):raise ValueError("Непроверенный план")
        self._initial=tuple(steps)
        self._steps=list(self._initial)
        self._states=["pending"]*len(self._steps)
        self._values=[None]*len(self._steps)
        self.cancel_event=cancel_event
        self._admission=admission
        self._clock=clock
        self._pause_timeout=max(.1,min(120.,float(pause_timeout)))
        self._cv=threading.Condition()
        self._claim=None
        self._pause=False
        self._deadline=0.
        self._terminal=False
        self._reason=""
        self._revision=0

    @property
    def admission(self):
        return self._admission

    def _stop_requested(self):
        from .. import task_cancel
        if not task_cancel.current(self._admission):
            # Only this old task's token. No action may be claimed after the
            # global STOP generation even before the event broadcast reaches us.
            self.cancel_event.set()
        return self.cancel_event.is_set()

    def accepts(self,steps,cancel_event):
        return (cancel_event is self.cancel_event and type(steps) in (tuple,list)
                and _same_plan(self._initial,steps) and not self._stop_requested())

    def _snapshot(self):
        return View(tuple(self._steps),tuple(self._states),None if self._claim is None else self._claim.index,
                    self._pause,self._terminal,self._reason,self._revision,tuple(self._values))

    def snapshot(self):
        with self._cv:
            if self._stop_requested():self._terminate("stopped")
            return self._snapshot()

    def stopped_metadata(self,expected_event):
        """Exact local STOP evidence only; no arguments, values or actions.

        claim() and _terminate() share this lock. Every cancelled state was
        pending before cancellation; the set event prevents a later claim.
        An active claim is uncertain, never cancelled-before-start.
        """
        with self._cv:
            if (self.cancel_event is not expected_event or not expected_event.is_set()
                    or not self._terminal or self._reason!="stopped"):
                return None
            return tuple(step.op for step in self._steps),tuple(self._states)

    def read_status(self):
        # Never calls steer/terminate, grants authority or changes revision.
        # STOP is observed, not performed by a status request.
        with self._cv:
            if self._stop_requested():return None
            return self._snapshot()

    def select_skip(self,instruction,admitted_view):
        """Read exact future-step admission, without pausing/cancelling."""
        with self._cv:
            current=self._snapshot()
            if self._stop_requested() or self._terminal:return "terminal",None
            if type(instruction) is not Steering or instruction.edits:return "invalid",None
            if type(admitted_view) is not View or admitted_view.terminal or admitted_view.revision!=current.revision:
                return "stale",None
            if instruction.kind=="skip_current":
                return "started" if admitted_view.active is not None else "no_current",None
            if instruction.kind!="skip_select":return "invalid",None
            i=instruction.skip_index
            if i is None:
                i=next((n for n,state in enumerate(admitted_view.states) if state=="pending"),None)
                if i is None:return "no_pending",None
            if type(i) is not int or not 0<=i<len(admitted_view.steps):return "missing",None
            if admitted_view.states[i]!="pending":return "started",None
            if (i>=len(current.steps) or current.states[i]!="pending"
                    or not _same_plan((admitted_view.steps[i],),(current.steps[i],))):
                return "stale",None
            return "selected",i
    def _terminate(self,reason):
        if self._terminal:return
        if self._claim is not None:
            self._states[self._claim.index]="uncertain"
            self._claim=None
        self._states=["cancelled" if s=="pending" else s for s in self._states]
        self._terminal=True;self._reason=reason
        self._pause=False;self._revision+=1
        self._cv.notify_all()

    def stop(self):
        # Never set a new task's token. The caller owns this exact Event.
        self.cancel_event.set()
        with self._cv:
            self._terminate("stopped")
            return self._snapshot()

    def abort(self,reason="execution_error"):
        if reason not in ("timeout","execution_error","pause_timeout"):raise ValueError(reason)
        with self._cv:
            self._terminate("stopped" if self._stop_requested() else reason)
            return self._snapshot()

    def _pause_now(self):
        self._pause=any(x=="pending" for x in self._states)
        self._deadline=self._clock()+self._pause_timeout if self._pause else 0.
        self._revision+=1
        self._cv.notify_all()

    def steer(self,instruction,*,expected_revision=None):
        from .assistant_plan import validated_graph
        with self._cv:
            if self._stop_requested():self._terminate("stopped")
            if self._terminal:return "terminal",self._snapshot()
            if type(instruction) is Steering and instruction.kind=="stop":
                self.cancel_event.set();self._terminate("stopped")
                return "stopped",self._snapshot()
            if expected_revision is not None and expected_revision!=self._revision:
                return "stale",self._snapshot()
            if type(instruction) is not Steering:return "invalid",self._snapshot()
            if instruction.kind=="pause":
                if not any(x=="pending" for x in self._states):return "last",self._snapshot()
                if not self._pause:self._pause_now()
                return "paused",self._snapshot()
            if instruction.kind=="resume":
                if not self._pause:return "not_paused",self._snapshot()
                if self._clock()>=self._deadline:
                    self._terminate("pause_timeout")
                    return "terminal",self._snapshot()
                self._pause=False;self._deadline=0.
                self._revision+=1;self._cv.notify_all()
                return "resumed",self._snapshot()
            if instruction.kind!="edit" or not instruction.edits:return "invalid",self._snapshot()
            if self._pause and self._clock()>=self._deadline:
                self._terminate("pause_timeout")
                return "terminal",self._snapshot()
            steps=list(self._steps);states=list(self._states);changed=set()
            for edit in instruction.edits:
                if type(edit) is not Edit:return "invalid",self._snapshot()
                if edit.kind=="remove" and edit.op in ("open","close","minimize") and edit.arg in APPS.values():
                    indices=[i for i,s in enumerate(steps) if states[i]=="pending" and s.op==edit.op and s.arg==edit.arg]
                elif edit.kind=="replace" and edit.op=="volume":
                    indices=[i for i,s in enumerate(steps) if states[i]=="pending" and s.op=="volume"]
                else:return "invalid",self._snapshot()
                if len(indices)!=1 or indices[0] in changed:return "ambiguous",self._snapshot()
                i=indices[0];changed.add(i)
                if edit.kind=="remove":states[i]="cancelled"
                else:steps[i]=replace(steps[i],arg=edit.arg)
            if not validated_graph(tuple(steps)):return "invalid",self._snapshot()
            self._steps=steps;self._states=states
            # Stable indices preserve all dependencies; a removed prerequisite
            # will be skipped by executor, never silently treated as success.
            self._pause_now()
            return "revised",self._snapshot()

    def skip_pending(self,index,expected_revision,expected_step):
        """Explicitly cancel one exact, not-yet-claimed step; never grant authority."""
        with self._cv:
            if self._stop_requested():self._terminate("stopped")
            if self._terminal:return "terminal",self._snapshot()
            if self._pause and self._clock()>=self._deadline:
                self._terminate("pause_timeout");return "terminal",self._snapshot()
            if (type(index) is not int or not 0<=index<len(self._steps)
                    or expected_revision!=self._revision or self._states[index]!="pending"
                    or not _same_plan((self._steps[index],),(expected_step,))):
                return "stale",self._snapshot()
            self._states[index]="cancelled"
            self._pause_now()
            return "revised",self._snapshot()

    def claim(self,index):
        with self._cv:
            while self._pause and not self._terminal:
                if self._stop_requested():
                    self._terminate("stopped");break
                remaining=self._deadline-self._clock()
                if remaining<=0:
                    self._terminate("pause_timeout");break
                self._cv.wait(min(.15,remaining))
            if self._stop_requested():self._terminate("stopped")
            if (self._terminal or self._claim is not None or type(index) is not int
                    or not 0<=index<len(self._states) or self._states[index]!="pending"
                    or not all(x in TERMINAL for x in self._states[:index])):return None
            self._claim=Claim(index,self._steps[index],object())
            self._states[index]="active"
            return self._claim

    def complete(self,claim,status,value=None):
        if status not in ("done","not_confirmed","skipped","timeout"):raise ValueError(status)
        with self._cv:
            if self._stop_requested():self._terminate("stopped")
            if self._terminal or self._claim is not claim:return False
            self._states[claim.index]="uncertain" if status=="timeout" else status
            # Keep only narrowly typed, verified read-only clock/calendar values.
            if status=="done" and type(value) is str:
                if claim.step.op=="time" and re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d",value):self._values[claim.index]=value
                elif claim.step.op=="date" and re.fullmatch(r"\d{2}\.\d{2}\.\d{4}",value):self._values[claim.index]=value
            self._claim=None
            if status=="timeout":self._terminate("timeout")
            # If edits removed all remaining work, completion doesn't require
            # an extra user response merely to mark the plan finished.
            return True

    def finish_run(self):
        with self._cv:
            if self._stop_requested():self._terminate("stopped")
            if not self._terminal:
                if any(x in ("active","pending") for x in self._states):self._terminate("execution_error")
                else:
                    self._terminal=True;self._pause=False;self._revision+=1
                    self._cv.notify_all()
            return self._snapshot()
