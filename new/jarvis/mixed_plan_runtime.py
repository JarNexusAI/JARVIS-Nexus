"""Only the host-owned, explicitly confirmed two-step native mixed route.

Not a Core registry capability. No model, arbitrary commands, retries or rollback.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import math
import re
from .core.mixed_plan_intent import classify, matches_literal, MixedPlan
from .reminder_command import MAX_DELAY, normalize
from .schedule_storage import ScheduleStorageConflict

@dataclass(frozen=True,slots=True)
class Prepared:
    raw: str = field(repr=False)
    plan: MixedPlan = field(repr=False)
    absolute_at: float | None = None
    due_label: str = ""

@dataclass(frozen=True,slots=True)
class Pending:
    prepared: Prepared = field(repr=False)
    generation: int
    epoch: int
    identity: object = field(repr=False)
    policy: tuple
    ticket: object = field(repr=False)
    expires: float
    displayed: object = field(repr=False)
    preview_row: list = field(default_factory=list,repr=False,compare=False)

    def __call__(self):
        # commands.confirm uses a callable. Generic legacy consumption is
        # deliberately inert; only the source-bound host commit can run.
        return False

@dataclass(frozen=True,slots=True)
class Evidence:
    op: str
    status: str
    value: str = ""   # only immediate read-only clock/date; never reminder content

@dataclass(frozen=True,slots=True)
class Result:
    rows: tuple[Evidence,...]
    stopped: bool = False

def _draft(plan):
    return next(s.reminder for s in plan.steps if s.op=="reminder_create")

def prepare(raw, now):
    got=classify(raw)
    if got.status!="supported" or type(now) is not datetime:return None
    plan=got.plan; draft=_draft(plan)
    # Existing OneShotManager canonicalizes whitespace. Refuse a literal
    # whose exact persisted bytes would differ; no silent normalization.
    if draft.message!=" ".join(draft.message.split()):return None
    when=draft.when
    try:
        if when.seconds is not None:
            if not 0<when.seconds<=MAX_DELAY:return None
            return Prepared(raw,plan,None,str(when.seconds)+" сек. после подтверждения")
        when.delay_from(now)  # existing grammar's absolute-time validation
        target=now.replace(hour=when.hour,minute=when.minute,second=0,microsecond=0)
        if when.day=="завтра" or (not when.day and target<=now):target+=timedelta(days=1)
        if not target>now:return None
        at=target.timestamp()
        if not math.isfinite(at) or at<=0:return None
        return Prepared(raw,plan,at,target.strftime("%d.%m.%Y %H:%M"))
    except (ValueError,OverflowError,OSError,TypeError):
        return None

def preview(prepared):
    """Local guarded display only. Never pass to TTS, journal or a model."""
    labels={"time":"Текущее время","date":"Текущая дата"}
    lines=[]
    for i,s in enumerate(prepared.plan.steps):
        text=(f'Создать напоминание «{s.reminder.message}», время: {prepared.due_label}'
              if s.op=="reminder_create" else labels[s.op])
        if s.requires:text+=" (только после успешного шага 1)"
        lines.append(f"{i+1}. {text}")
    return "\n".join(lines)

def _finite(value):
    try:return type(value) in (int,float) and math.isfinite(value) and value>0
    except OverflowError:return False

def _row(row):
    return (type(row) is dict and set(row)=={"id","message","interval_seconds","next_at","created_at","enabled","kind"}
       and type(row["id"]) is str and re.fullmatch(r"once-[0-9a-f]{11}",row["id"]) is not None
       and type(row["message"]) is str and 0<len(row["message"])<=300
       and row["message"]==" ".join(row["message"].split()) and row["message"].isprintable()
       and type(row["interval_seconds"]) is int and row["interval_seconds"]==0
       and row["enabled"] is True and row["kind"]=="once"
       and _finite(row["next_at"]) and _finite(row["created_at"])
       and 0<row["next_at"]-row["created_at"]<=MAX_DELAY)

def _snapshot(rows):
    return type(rows) is list and len(rows)<=100 and all(_row(r) for r in rows) and len({r["id"] for r in rows})==len(rows)

def _save(prepared, owner, manager_factory):
    draft=_draft(prepared.plan); attempted=False; returned=False; fence_refused=False
    if not owner():return Evidence("reminder_create","cancelled")
    try:
        manager=manager_factory()
        if not owner():return Evidence("reminder_create","cancelled")
        rows=manager.list_for_ui()
        if not _snapshot(rows) or len(rows)>=100:return Evidence("reminder_create","not_confirmed")
        sample=manager.clock()
        if not _finite(sample):return Evidence("reminder_create","not_confirmed")
        seconds=draft.when.seconds if prepared.absolute_at is None else prepared.absolute_at-sample
        if type(seconds) not in (int,float) or not math.isfinite(seconds) or not 0<seconds<=MAX_DELAY:
            return Evidence("reminder_create","not_confirmed")
        target=sample+seconds
        if any(normalize(r["message"])==normalize(draft.message) and abs(r["next_at"]-target)<=1 for r in rows):
            return Evidence("reminder_create","not_confirmed")
        if not owner():return Evidence("reminder_create","cancelled")
        def stop():
            nonlocal fence_refused
            if not owner():
                fence_refused=True
                return True
            # Absolute approval never slides to another time after a delay.
            if prepared.absolute_at is not None:
                current=manager.clock()
                if not _finite(current) or current>=prepared.absolute_at or abs(current-sample)>1:
                    fence_refused=True
                    return True
            return False
        attempted=True
        row=manager.add(draft.message,seconds,expected_rows=rows,stop=stop)
        returned=True
        if (not _row(row) or row["message"]!=draft.message or row["id"] in {r["id"] for r in rows}
                or not math.isclose(row["next_at"]-row["created_at"],seconds,rel_tol=0,abs_tol=1e-4)
                or (prepared.absolute_at is not None and abs(row["next_at"]-prepared.absolute_at)>1)):
            return Evidence("reminder_create","uncertain")
        # A STOP after a sent mutation is not proof of no effect. Avoid a
        # new store read once owner is stale; report uncertainty, no retry.
        if not owner():return Evidence("reminder_create","uncertain")
        after=manager.list_for_ui()
        if not _snapshot(after) or [r for r in after if r["id"]==row["id"]]!=[row] or not owner():
            return Evidence("reminder_create","uncertain")
        return Evidence("reminder_create","confirmed")
    except ScheduleStorageConflict:
        # Actual storage contract: no strict mutation committed.
        return Evidence("reminder_create","uncertain" if returned else "not_confirmed")
    except InterruptedError:
        if fence_refused:return Evidence("reminder_create","cancelled" if not owner() else "not_confirmed")
        return Evidence("reminder_create","uncertain" if attempted else "not_confirmed")
    except Exception:
        return Evidence("reminder_create","uncertain" if attempted else "not_confirmed")

def _read(op, owner, clock):
    if not owner():return Evidence(op,"cancelled")
    try:
        now=clock()
        if type(now) is not datetime:return Evidence(op,"not_confirmed")
        value=now.strftime("%H:%M" if op=="time" else "%d.%m.%Y")
    except Exception:
        return Evidence(op,"not_confirmed")
    return Evidence(op,"confirmed",value) if owner() else Evidence(op,"cancelled")

def run(prepared, owner, clock, manager_factory):
    """Host only: caller must consume genuine confirmation before invoking."""
    if type(prepared) is not Prepared or not matches_literal(prepared.raw,prepared.plan) or not owner():
        return Result((),True)
    draft=_draft(prepared.plan)
    if (draft.message!=" ".join(draft.message.split()) or
        (draft.when.seconds is None)!= (prepared.absolute_at is not None) or
        (prepared.absolute_at is not None and not _finite(prepared.absolute_at))):
        return Result((),True)
    rows=[];abort=False
    for step in prepared.plan.steps:
        if abort or not owner():
            rows.append(Evidence(step.op,"cancelled"));abort=True;continue
        if any(rows[i].status!="confirmed" for i in step.requires):
            rows.append(Evidence(step.op,"skipped"));continue
        evidence=_save(prepared,owner,manager_factory) if step.op=="reminder_create" else _read(step.op,owner,clock)
        rows.append(evidence)
        if evidence.status in ("cancelled","uncertain") or not owner():abort=True
    return Result(tuple(rows),abort)

def display(result):
    """Fixed metadata + immediate clock/date. No raw reminder payload."""
    names={"time":"Время","date":"Дата","reminder_create":"Напоминание"}
    status={"not_confirmed":"не подтверждено, без повторной попытки", "skipped":"пропущено: предыдущий шаг не подтверждён",
            "cancelled":"отменено до запуска", "uncertain":"сохранение не подтверждено; проверьте расписание, повторной попытки нет"}
    lines=[]
    for e in result.rows:
        if e.status=="confirmed":
            text="сохранено" if e.op=="reminder_create" else e.value
        else:text=status[e.status]
        lines.append(names[e.op]+": "+text+".")
    if result.stopped:lines.append("Оставшиеся действия остановлены.")
    return "\n".join(lines) or "План отменён; ничего не запускалось."
