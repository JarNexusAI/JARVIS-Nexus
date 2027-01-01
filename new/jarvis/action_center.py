"""Local, privacy-aware journal for JARVIS command execution.

The journal records the command lifecycle, not application contents. It is bounded,
atomic on disk, safe to load after a partial write, and never executes stored text.
Replay is only offered for low-risk commands and is routed back through the normal
JARVIS dispatcher so existing confirmations remain in force.
"""
from __future__ import annotations

import json
import hashlib
import datetime as _dt
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .paths import data_path

FILE = data_path("action_history.json")
MAX_EVENTS = 300
MAX_TEXT = 500
MAX_UI_EVENTS = 150
COMPLETED_STATUSES = frozenset(("succeeded","failed","cancelled","interrupted"))

_lock = threading.RLock()
_events: list[dict[str, Any]] | None = None
_pending_id: str | None = None

_SENSITIVE = re.compile(
    r"(?:парол|код подтверждени|одноразов|секрет|токен|api[ _-]?key|номер карты|"
    r"банковск|паспорт|адрес проживания|"
    r"(?:напиши|отправь|отправить|опубликуй)\s+(?:сообщ|письм|коммент)|"
    r"(?:сообщ\w*|письм\w*|коммент\w*)\s+(?:отправ|напис|опубли))",
    re.I,
)
_EMAIL = re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.I)
_PHONE = re.compile(r"(?<!\d)(?:\+?\d[\d ()-]{8,}\d)(?!\d)")
_CARD = re.compile(r"(?<!\d)\d{13,19}(?!\d)")
_HIGH_RISK = re.compile(
    r"(?:удал|стер|очисти|перемест|переимен|перезапуст|выключи компьютер|" 
    r"перезагруз|отправ|опублику|куп|оплат|подтверди|закрой все|заверши процесс)", re.I
)


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime())


def _safe_text(value: object, limit: int = MAX_TEXT) -> str:
    text = " ".join(str(value or "").split()).strip()
    if not text:
        return ""
    if _SENSITIVE.search(text) or _EMAIL.search(text) or _PHONE.search(text) or _CARD.search(text):
        return "[Содержимое скрыто: обнаружены личные данные]"
    return text[:limit]


def _prepare_command(command: object) -> tuple[str, bool, bool]:
    """Return (display text, may_replay, was_redacted)."""
    raw = " ".join(str(command or "").split()).strip()[:MAX_TEXT]
    if not raw:
        return "[Пустая команда]", False, True
    if _SENSITIVE.search(raw) or _EMAIL.search(raw) or _PHONE.search(raw) or _CARD.search(raw):
        return "[Команда скрыта из соображений приватности]", False, True
    replayable = not bool(_HIGH_RISK.search(raw))
    return raw, replayable, False



# Preserve the existing sensitivity policy for labelled credentials and PII.
# The following exact payload shapes are additionally private in NEW records:
# commands.py generic browser typing/sending and extended.py text replacement.
_HISTORY_HIDDEN = "\u005b\u041a\u043e\u043c\u0430\u043d\u0434\u0430 \u0441\u043a\u0440\u044b\u0442\u0430 \u0438\u0437 \u0441\u043e\u043e\u0431\u0440\u0430\u0436\u0435\u043d\u0438\u0439 \u043f\u0440\u0438\u0432\u0430\u0442\u043d\u043e\u0441\u0442\u0438\u005d"
_PAYLOAD_HIDDEN = "\u005b\u0412\u0432\u043e\u0434 / \u043e\u0442\u043f\u0440\u0430\u0432\u043a\u0430 \u0442\u0435\u043a\u0441\u0442\u0430: \u0441\u043e\u0434\u0435\u0440\u0436\u0438\u043c\u043e\u0435 \u0441\u043a\u0440\u044b\u0442\u043e\u005d"
_REPLACE_HIDDEN = "\u005b\u0417\u0430\u043c\u0435\u043d\u0430 \u0442\u0435\u043a\u0441\u0442\u0430: \u0441\u043e\u0434\u0435\u0440\u0436\u0438\u043c\u043e\u0435 \u0441\u043a\u0440\u044b\u0442\u043e\u005d"
_RESULT_HIDDEN = "\u005b\u0414\u0435\u0442\u0430\u043b\u0438 \u0441\u043a\u0440\u044b\u0442\u044b \u0438\u0437 \u0441\u043e\u043e\u0431\u0440\u0430\u0436\u0435\u043d\u0438\u0439 \u043f\u0440\u0438\u0432\u0430\u0442\u043d\u043e\u0441\u0442\u0438\u005d"
_HIDDEN_MARKERS=frozenset((_HISTORY_HIDDEN,_PAYLOAD_HIDDEN,_REPLACE_HIDDEN))
_TYPED_PAYLOAD=re.compile(r"^(?:\u043d\u0430\u043f\u0438\u0448\u0438|\u043e\u0442\u043f\u0440\u0430\u0432\u044c|type|send)\s+.+",re.I)
_REPLACE_PAYLOAD=re.compile(r"^\u0437\u0430\u043c\u0435\u043d\u0438 \u0441\u043b\u043e\u0432\u043e .+? \u043d\u0430 .+? \u0432 \u0432\u044b\u0434\u0435\u043b\u0435\u043d\u043d\u043e\u043c \u0442\u0435\u043a\u0441\u0442\u0435$",re.I)
# English credential assignments and bearer headers, not generic words like
# "open Password Manager"; existing sensitive terms remain unchanged.
_CREDENTIAL_ASSIGNMENT=re.compile(r"\b(?:password|passwd|passcode|api[ _-]?key|(?:access[ _-]?|refresh[ _-]?)?token|secret)\s*[:=]\s*\S+",re.I)
_BEARER=re.compile(r"\bBearer\s+[A-Za-z0-9._~-]{8,}",re.I)
# Exact fixed clipboard-link grammar from commands.py SEND_CLIPBOARD_LINK.
# This form contains no pasted payload; preserve its ordinary history.
_FIXED_LINK_COMMAND=re.compile('(?:(?:\u043e\u0442\u043f\u0440\u0430\u0432\u044c|\u043e\u0442\u043f\u0440\u0430\u0432\u0438\u0442\u044c|\u043e\u0442\u043f\u0440\u0430\u0432\u043b\u044f\u0439|\u0441\u043a\u0438\u043d\u044c|\u043a\u0438\u043d\u044c|\u043f\u0435\u0440\u0435\u0448\u043b\u0438|\u043f\u043e\u0448\u043b\u0438|\u043f\u0435\u0440\u0435\u0434\u0430\u0439|\u0437\u0430\u043a\u0438\u043d\u044c|\u043f\u043e\u0434\u0435\u043b\u0438\u0441\u044c)(?: \u043c\u043d\u0435)? (?:(?:\u0441\u043a\u043e\u043f\u0438\u0440\u043e\u0432\u0430\u043d\u043d\u0443\u044e|\u0441\u043a\u043e\u043f\u0438\u0440\u043e\u0432\u0430\u043d\u043d\u0430\u044f|\u0441\u043a\u043e\u043f\u0438\u0440\u043e\u0432\u0430\u043d\u043d\u044b\u0439|\u044d\u0442\u0443|\u0442\u0435\u043a\u0443\u0449\u0443\u044e|\u043f\u043e\u0441\u043b\u0435\u0434\u043d\u044e\u044e) )?\u0441\u0441\u044b\u043b\u043a(?:\u0443|\u043e\u0439)(?: \u0438\u0437 (?:\u0431\u0443\u0444\u0435\u0440\u0430|\u0431\u0443\u0444\u0435\u0440\u0430 \u043e\u0431\u043c\u0435\u043d\u0430|\u0431\u0443\u0444\u0435\u0440\u0430 \u043e\u0431\u043c\u0435\u043d\u0430 \u043a\u043e\u043c\u043f\u044c\u044e\u0442\u0435\u0440\u0430))? (?:\u0432|\u043d\u0430) (?:\u0434\u0438\u0441\u043a\u043e\u0440\u0434|discord)(?: \u0447\u0430\u0442)?|(?:\u043e\u0442\u043f\u0440\u0430\u0432\u044c|\u043e\u0442\u043f\u0440\u0430\u0432\u0438\u0442\u044c|\u0441\u043a\u0438\u043d\u044c|\u043a\u0438\u043d\u044c|\u043f\u0435\u0440\u0435\u0448\u043b\u0438|\u043f\u043e\u0448\u043b\u0438|\u043f\u0435\u0440\u0435\u0434\u0430\u0439|\u0437\u0430\u043a\u0438\u043d\u044c|\u043f\u043e\u0434\u0435\u043b\u0438\u0441\u044c)(?: \u043c\u043d\u0435)? (?:\u0432|\u043d\u0430) (?:\u0434\u0438\u0441\u043a\u043e\u0440\u0434|discord) (?:(?:\u0441\u043a\u043e\u043f\u0438\u0440\u043e\u0432\u0430\u043d\u043d\u0443\u044e|\u0441\u043a\u043e\u043f\u0438\u0440\u043e\u0432\u0430\u043d\u043d\u0430\u044f|\u0441\u043a\u043e\u043f\u0438\u0440\u043e\u0432\u0430\u043d\u043d\u044b\u0439|\u044d\u0442\u0443|\u0442\u0435\u043a\u0443\u0449\u0443\u044e) )?\u0441\u0441\u044b\u043b\u043a(?:\u0443|\u043e\u0439))')

# Typed recall receives pre-dispatch text. Recognize the repository's default
# wake spellings, custom.clean's leading politeness fillers and the two
# imperative aliases from commands.VERBS, without loading user configuration.
_HISTORY_WAKE=frozenset(("\u0434\u0436\u0430\u0440\u0432\u0438\u0441","\u0436\u0430\u0440\u0432\u0438\u0441",
    "\u0434\u0436\u0430\u0440\u0432\u0435\u0441","\u0434\u0436\u0430\u0440\u0432\u0438\u0441\u0443",
    "\u0436\u0430\u0440\u0432\u0438\u0441\u0443","\u0434\u0436\u0430\u0440\u0432\u0438\u0441\u043e\u043c","jarvis"))
_HISTORY_FILLER=frozenset(("\u043d\u0443-\u043a\u0430","\u0434\u0430\u0432\u0430\u0439","\u043f\u043e\u0436\u0430\u043b\u0443\u0439\u0441\u0442\u0430","please"))
_HISTORY_VERBS={"\u043d\u0430\u043f\u0438\u0441\u0430\u0442\u044c":"\u043d\u0430\u043f\u0438\u0448\u0438","\u043e\u0442\u043f\u0440\u0430\u0432\u0438\u0442\u044c":"\u043e\u0442\u043f\u0440\u0430\u0432\u044c"}

def _history_payload_shape(normalized):
    words=normalized.casefold().split()
    # Match exact known wake tokens only, mirroring known split_wake input.
    # Ordinary commands are returned unchanged by history_command_text.
    for i,word in enumerate(words):
        if word.strip(",!?:.") in _HISTORY_WAKE and i+1<len(words):
            words=words[i+1:];break
    while words and words[0].strip(",!?:.") in _HISTORY_FILLER:
        words=words[1:]
    if words:words[0]=_HISTORY_VERBS.get(words[0].strip(",!?:."),words[0].strip(",!?:."))
    return " ".join(words)

def history_command_text(command, *, already_redacted=False):
    """Return exact ordinary text or a safe placeholder; never mutate inputs.

    Check full bounded text before action journal truncation. Very large input
    fails private rather than regex-scanning arbitrary megabytes on UI paths.
    Existing saved rows are never rewritten by this display classifier.
    """
    if not isinstance(command,str):return _HISTORY_HIDDEN,True
    if command in _HIDDEN_MARKERS:return command,True
    if already_redacted or len(command)>32768:return _HISTORY_HIDDEN,True
    from .core.mixed_plan_intent import private_input as mixed_private
    if mixed_private(command):return _HISTORY_HIDDEN,True
    normalized=" ".join(command.split()).strip()
    if (_SENSITIVE.search(normalized) or _EMAIL.search(normalized) or _PHONE.search(normalized)
            or _CARD.search(normalized) or _CREDENTIAL_ASSIGNMENT.search(normalized) or _BEARER.search(normalized)):
        return _HISTORY_HIDDEN,True
    shapes=(normalized.casefold(),_history_payload_shape(normalized))
    from . import scoped_filename
    if scoped_filename.private_history(command) or any(scoped_filename.private_history(shape) for shape in shapes):
        return _HISTORY_HIDDEN,True
    from . import semantic_memory
    from . import automatic_memory
    if any(semantic_memory.request(item) or automatic_memory.private(item) for item in shapes):return _HISTORY_HIDDEN,True
    from . import assistant_preferences as preference_model
    if preference_model.private_request(normalized) or any(preference_model.private_request(shape) for shape in shapes):
        return _HISTORY_HIDDEN,True
    from .assistant_knowledge import chat_query
    if chat_query(normalized) is not None or any(chat_query(shape) is not None for shape in shapes):
        return _HISTORY_HIDDEN,True
    if any(_REPLACE_PAYLOAD.fullmatch(shape) for shape in shapes):return _REPLACE_HIDDEN,True
    if any(_TYPED_PAYLOAD.match(shape) and not _FIXED_LINK_COMMAND.fullmatch(shape) for shape in shapes):
        return _PAYLOAD_HIDDEN,True
    return command,False


def journal_display_row(row):
    """Sanitize only a UI copy; exact raw rows remain available to clear guard."""
    display=dict(row)
    command,hidden=history_command_text(display.get("command",""),already_redacted=display.get("redacted") is True)
    if hidden:
        display.update(command=command,summary=_RESULT_HIDDEN,label="",redacted=True,replayable=False)
    return display


def _normalize_event(raw: object) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    event_id = str(raw.get("id", ""))[:64]
    if not event_id:
        return None
    status = str(raw.get("status", "interrupted"))
    if status not in {"running", "succeeded", "failed", "awaiting_confirmation", "cancelled", "interrupted"}:
        status = "interrupted"
    command, replayable, redacted = _prepare_command(raw.get("command", ""))
    # Never trust a replay flag from disk if the command is high-risk/redacted.
    replayable = bool(raw.get("replayable", False)) and replayable and not redacted
    start = raw.get("started_at", _now())
    end = raw.get("ended_at")
    try:
        duration = max(0, min(86_400_000, int(raw.get("duration_ms", 0))))
    except (TypeError, ValueError, OverflowError):
        duration = 0
    return {
        "id": event_id,
        "started_at": str(start)[:40],
        "ended_at": str(end)[:40] if end else "",
        "duration_ms": duration,
        "command": command,
        "source": str(raw.get("source", "unknown"))[:20],
        "kind": str(raw.get("kind", "command"))[:24],
        "label": _safe_text(raw.get("label", ""), 100),
        "status": status,
        "summary": _safe_text(raw.get("summary", ""), MAX_TEXT),
        "replayable": replayable,
        "redacted": redacted or bool(raw.get("redacted", False)),
        "cancellable": bool(raw.get("cancellable", False)) and status == "running",
    }


def _load_locked() -> list[dict[str, Any]]:
    global _events
    if _events is not None:
        return _events
    try:
        if not FILE.is_file() or FILE.stat().st_size > 1_000_000:
            raw = []
        else:
            payload = json.loads(FILE.read_text("utf-8"))
            raw = payload.get("events", []) if isinstance(payload, dict) else payload
            if not isinstance(raw, list):
                raw = []
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError):
        raw = []
    events = []
    for item in raw[-MAX_EVENTS:]:
        clean = _normalize_event(item)
        if clean:
            if clean["status"] in {"running", "awaiting_confirmation"}:
                lost_confirmation = clean["status"] == "awaiting_confirmation"
                clean["status"] = "interrupted"
                clean["cancellable"] = False
                clean["ended_at"] = _now()
                clean["summary"] = (
                    "JARVIS был перезапущен до ответа на запрос подтверждения. Запустите команду заново."
                    if lost_confirmation else
                    "JARVIS завершился до записи результата действия."
                )
            events.append(clean)
    _events = events
    return _events


def _save_locked() -> None:
    events = _load_locked()
    payload = {"schema_version": 1, "events": [
        {key: value for key, value in item.items() if not key.startswith("_")}
        for item in events[-MAX_EVENTS:]
    ]}
    temp = FILE.with_suffix(FILE.suffix + ".tmp")
    try:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        with temp.open("w", encoding="utf-8", newline="\n") as stream:
            # Serialize the same schema once; compact JSON reduces write
            # overhead without changing redaction, tail, flush/fsync or replace.
            stream.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
            stream.flush()
            import os
            os.fsync(stream.fileno())
        temp.replace(FILE)
    except OSError as exc:
        # Logging failure must never prevent an otherwise valid command from running.
        print("JARVIS action journal write failed:", exc)
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass


def begin(command: str, *, source: str = "voice", kind: str = "command", label: str = "") -> str:
    """Record an execution as running and return its stable event ID."""
    safe,hidden=history_command_text(command)
    if hidden:display,replayable,redacted=safe,False,True
    else:display,replayable,redacted=_prepare_command(command)
    event_id = uuid.uuid4().hex
    event = {
        "id": event_id,
        "started_at": _now(),
        "ended_at": "",
        "duration_ms": 0,
        "command": display,
        "source": str(source or "unknown")[:20],
        "kind": str(kind or "command")[:24],
        "label": "" if redacted else _safe_text(label, 100),
        "status": "running",
        "summary": "Выполняется…",
        "replayable": replayable,
        "redacted": redacted,
        "cancellable": False,
        "_started_mono": time.monotonic(),
    }
    with _lock:
        events = _load_locked()
        events.append(event)
        del events[:-MAX_EVENTS]
        _save_locked()
    return event_id


def set_kind(event_id: str, kind: str, *, label: str = "", cancellable: bool = False) -> bool:
    with _lock:
        event = next((item for item in _load_locked() if item["id"] == event_id), None)
        if not event:
            return False
        event["kind"] = str(kind or "command")[:24]
        if event.get("redacted") is True:
            event["label"] = ""
        elif label:
            event["label"] = _safe_text(label, 100)
        event["cancellable"] = bool(cancellable and event["status"] == "running")
        _save_locked()
        return True


def resume_pending(event_id: str) -> bool:
    """Mark a pending-confirmation event as active while the user answers it."""
    global _pending_id
    with _lock:
        event = next((item for item in _load_locked() if item["id"] == event_id), None)
        if not event or event["status"] != "awaiting_confirmation":
            return False
        event["_resume_base_duration"] = int(event.get("duration_ms", 0))
        event["_started_mono"] = time.monotonic()
        event["status"] = "running"
        event["summary"] = "Ожидает ответа пользователя…"
        event["cancellable"] = False
        _pending_id = event_id
        _save_locked()
        return True


def finish(event_id: str, status: str, summary: object = "", *, duration_ms: int | None = None) -> bool:
    global _pending_id
    allowed = {"succeeded", "failed", "awaiting_confirmation", "cancelled", "interrupted"}
    if status not in allowed:
        status = "failed"
    with _lock:
        event = next((item for item in _load_locked() if item["id"] == event_id), None)
        if not event:
            return False
        if duration_ms is None:
            # begin stores a monotonic timestamp only in memory; if the app was
            # restarted the duration remains the safe default of zero.
            started = event.get("_started_mono")
            duration_ms = int(max(0, time.monotonic() - started) * 1000) if started else 0
        base_duration = max(0, int(event.pop("_resume_base_duration", 0)))
        event["duration_ms"] = max(0, min(86_400_000, base_duration + int(duration_ms)))
        event["ended_at"] = "" if status == "awaiting_confirmation" else _now()
        event["status"] = status
        # Persistent metadata only; retain existing redacted-event semantics.
        from jarvis.privacy_metadata import private_summary
        safe_summary=private_summary(event["command"],summary,summary)
        event["summary"] = _RESULT_HIDDEN if event.get("redacted") is True else (_safe_text(safe_summary, MAX_TEXT) or {
            "succeeded": "Действие выполнено.",
            "failed": "Действие не выполнено.",
            "awaiting_confirmation": "Ожидает подтверждения пользователя.",
            "cancelled": "Действие отменено.",
            "interrupted": "Действие прервано.",
        }[status])
        event["cancellable"] = bool(status == "running" and event.get("cancellable"))
        event.pop("_started_mono", None)
        event.pop("_resume_base_duration", None)
        _pending_id = event_id if status == "awaiting_confirmation" else None
        _save_locked()
        return True


def cancel_awaiting_confirmation(expected_id: str) -> bool:
    """Cancel only the exact still-awaiting row, never a running/completed one."""
    with _lock:
        if not expected_id or expected_id!=_pending_id:
            return False
        event=next((row for row in _load_locked() if row["id"]==expected_id),None)
        if not event or event["status"]!="awaiting_confirmation":
            return False
        return finish(expected_id,"cancelled","Пользователь отменил ожидающее подтверждение.",
                      duration_ms=int(event.get("duration_ms",0)))


def pending_id() -> str | None:
    with _lock:
        return _pending_id


def list_events(*, limit: int = MAX_EVENTS, status: str | None = None) -> list[dict[str, Any]]:
    with _lock:
        events = _load_locked()
        selected = events if status is None else [e for e in events if e["status"] == status]
        return [dict(item) for item in reversed(selected[-max(1, min(int(limit), MAX_EVENTS)):])]


def get_event(event_id: str) -> dict[str, Any] | None:
    with _lock:
        item = next((event for event in _load_locked() if event["id"] == event_id), None)
        return dict(item) if item else None


def command_for_replay(event_id: str) -> str | None:
    with _lock:
        item = next((event for event in _load_locked() if event["id"] == event_id), None)
        if not item or item["status"] not in ("succeeded", "failed", "interrupted") or not item["replayable"] or item["redacted"]:
            return None
        _,hidden=history_command_text(item["command"],already_redacted=item.get("redacted") is True)
        if hidden:return None
        command, replayable, redacted = _prepare_command(item["command"])
        return command if replayable and not redacted else None


class JournalConflict(OSError):
    """The exact displayed completed rows cannot safely be removed."""


def _public_row(item):
    return {key:value for key,value in item.items() if not key.startswith("_")}


def _strict_journal_document(raw):
    """Current persisted schema only: no unknown/dropped/ambiguous rows."""
    if not isinstance(raw,dict) or set(raw)!={"schema_version","events"} or type(raw["schema_version"]) is not int or raw["schema_version"]!=1:
        raise JournalConflict("\u0424\u0430\u0439\u043b \u0436\u0443\u0440\u043d\u0430\u043b\u0430 \u043f\u043e\u0432\u0440\u0435\u0436\u0434\u0451\u043d \u0438\u043b\u0438 \u0443\u0441\u0442\u0430\u0440\u0435\u043b.")
    rows=raw["events"]
    if not isinstance(rows,list) or len(rows)>MAX_EVENTS:raise JournalConflict("Invalid journal row list.")
    text_limits={"id":64,"started_at":40,"ended_at":40,"command":MAX_TEXT,"source":20,"kind":24,
                 "label":100,"status":24,"summary":MAX_TEXT}
    flags={"replayable","redacted","cancellable"}
    keys=set(text_limits)|flags|{"duration_ms"}
    seen=set()
    for row in rows:
        if not isinstance(row,dict) or set(row)!=keys:raise JournalConflict("Invalid or unknown journal row.")
        for key,limit in text_limits.items():
            text=row[key]
            if not isinstance(text,str) or len(text)>limit or "\x00" in text:
                raise JournalConflict("Invalid journal text.")
            try:text.encode("utf-8")
            except UnicodeError as exc:raise JournalConflict("Invalid journal Unicode.") from exc
        identifier=row["id"]
        if not identifier or identifier.strip()!=identifier or identifier.casefold() in seen or not row["command"].strip():
            raise JournalConflict("Missing or duplicate journal identity.")
        seen.add(identifier.casefold())
        status=row["status"]
        if status not in COMPLETED_STATUSES|{"running","awaiting_confirmation"}:raise JournalConflict("Invalid journal status.")
        if any(type(row[key]) is not bool for key in flags) or type(row["duration_ms"]) is not int or not 0<=row["duration_ms"]<=86_400_000:
            raise JournalConflict("Invalid journal flags or duration.")
        if (row["cancellable"] and status!="running") or (row["redacted"] and row["replayable"]):
            raise JournalConflict("Invalid journal state.")
        try:
            if not row["started_at"] or _dt.datetime.fromisoformat(row["started_at"]).tzinfo is None:
                raise ValueError("invalid start")
            if status in COMPLETED_STATUSES:
                if not row["ended_at"] or _dt.datetime.fromisoformat(row["ended_at"]).tzinfo is None:
                    raise ValueError("invalid end")
            elif row["ended_at"]:raise ValueError("unfinished row with end")
        except (ValueError,TypeError,OverflowError) as exc:raise JournalConflict("Invalid journal timestamps.") from exc
    return rows


def _strict_disk_locked(events):
    """Match exact current persisted public rows to the in-memory journal."""
    from .schedule_storage import ScheduleStorage,strict_json
    storage=ScheduleStorage(FILE,1_000_000)
    raw=storage.load_bytes()
    try:
        storage.require_current()
        if raw is None:raise JournalConflict("Journal has not been saved.")
        disk_rows=_strict_journal_document(strict_json(raw))
        if disk_rows!=[_public_row(row) for row in events]:
            raise JournalConflict("Journal memory and disk differ.")
    except (OSError,ValueError,TypeError,UnicodeError,OverflowError,RecursionError) as exc:
        raise JournalConflict("\u0424\u0430\u0439\u043b \u0436\u0443\u0440\u043d\u0430\u043b\u0430 \u043d\u0435 \u0441\u043e\u0432\u043f\u0430\u0434\u0430\u0435\u0442 \u0441 \u0442\u0435\u043a\u0443\u0449\u0438\u043c \u0441\u043d\u0438\u043c\u043a\u043e\u043c. \u041e\u0447\u0438\u0441\u0442\u043a\u0430 \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u043d\u0430.") from exc
    return storage,raw,disk_rows


def _clear_token(raw,expected_rows):
    # Bind exact disk bytes and exact displayed completed row identity/content.
    canonical=json.dumps(expected_rows,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode("utf-8")
    return hashlib.sha256(raw+b"\x00"+canonical).hexdigest()


def _display_rows(events,limit,status):
    cap=max(1,min(int(limit),MAX_UI_EVENTS))
    if status=="errors":
        # Preserve existing Qt behavior: filter the latest N *all* records.
        selected=[e for e in events[-cap:] if e["status"] in ("failed","interrupted")]
    else:
        selected=(events if status is None else [e for e in events if e["status"]==status])[-cap:]
    return [_public_row(e) for e in reversed(selected)]


def list_events_for_ui(*,limit=MAX_UI_EVENTS,status=None):
    """Existing displayed journal plus optional exact clear preparation.

    A damaged/mismatched disk is still available for legacy read-only display,
    but never gains a clear token. No disk write occurs on this view path.
    """
    with _lock:
        events=_load_locked()
        shown=_display_rows(events,limit,status)
        targets=[row for row in shown if row["status"] in COMPLETED_STATUSES]
        result={"events":shown,"clear_rows":[],"clear_token":None}
        if not targets:return result
        try:
            _,raw,_=_strict_disk_locked(events)
            by_id={item["id"]:item for item in events}
            if any(row["id"]==_pending_id or any(k.startswith("_") for k in by_id[row["id"]]) for row in targets):
                return result
            result.update(clear_rows=targets,clear_token=_clear_token(raw,targets))
        except (OSError,ValueError,TypeError,UnicodeError):pass
        return result


def clear_completed_exact(expected_rows,token):
    """Remove only previously displayed, exact finished rows. Commit first.

    Unknown/malformed/changed data and active/pending identities fail closed.
    Final disk check is not a cross-process compare-and-swap. Legacy broad
    clear and log semantics remain unchanged; no file is deleted.
    """
    if (not isinstance(expected_rows,list) or not 1<=len(expected_rows)<=MAX_UI_EVENTS
            or not isinstance(token,str) or not re.fullmatch(r"[0-9a-f]{64}",token)
            or any(not isinstance(row,dict) or not isinstance(row.get("status"),str) or row.get("status") not in COMPLETED_STATUSES
                   or not isinstance(row.get("id"),str) for row in expected_rows)):
        raise ValueError("\u041d\u0435\u0442 \u0442\u043e\u0447\u043d\u043e\u0433\u043e \u0441\u043d\u0438\u043c\u043a\u0430 \u0437\u0430\u0432\u0435\u0440\u0448\u0451\u043d\u043d\u044b\u0445 \u0437\u0430\u043f\u0438\u0441\u0435\u0439.")
    ids={row["id"] for row in expected_rows}
    if len(ids)!=len(expected_rows):raise ValueError("Duplicate clear targets.")
    with _lock:
        events=_load_locked()
        storage,raw,disk_rows=_strict_disk_locked(events)
        try:matches_token=_clear_token(raw,expected_rows)==token
        except (ValueError,TypeError,UnicodeError,OverflowError,RecursionError):matches_token=False
        if not matches_token:
            raise JournalConflict("\u0416\u0443\u0440\u043d\u0430\u043b \u0438\u0437\u043c\u0435\u043d\u0438\u043b\u0441\u044f. \u041e\u0431\u043d\u043e\u0432\u0438\u0442\u0435 \u0441\u043f\u0438\u0441\u043e\u043a \u0438 \u043f\u043e\u0432\u0442\u043e\u0440\u0438\u0442\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0438\u0435.")
        by_id={item["id"]:item for item in events}
        for snapshot in expected_rows:
            item=by_id.get(snapshot["id"])
            if (item is None or item["id"]==_pending_id or item["status"] not in COMPLETED_STATUSES
                    or any(key.startswith("_") for key in item) or _public_row(item)!=snapshot):
                raise JournalConflict("\u0412\u044b\u0431\u0440\u0430\u043d\u043d\u044b\u0435 \u0437\u0430\u043f\u0438\u0441\u0438 \u0438\u0437\u043c\u0435\u043d\u0438\u043b\u0438\u0441\u044c. \u041e\u0447\u0438\u0441\u0442\u043a\u0430 \u043e\u0442\u043c\u0435\u043d\u0435\u043d\u0430.")
        kept=[item for item in events if item["id"] not in ids]
        kept_disk=[item for item in disk_rows if item["id"] not in ids]
        payload=json.dumps({"schema_version":1,"events":kept_disk},ensure_ascii=False,separators=(",",":")).encode("utf-8")
        try:storage.commit(payload,strict=True)
        except OSError as exc:
            raise JournalConflict("\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0431\u0435\u0437\u043e\u043f\u0430\u0441\u043d\u043e \u0441\u043e\u0445\u0440\u0430\u043d\u0438\u0442\u044c \u0436\u0443\u0440\u043d\u0430\u043b. \u0417\u0430\u043f\u0438\u0441\u0438 \u043d\u0435 \u0443\u0434\u0430\u043b\u0435\u043d\u044b.") from exc
        events[:]=kept
        return len(ids)


def clear_completed() -> int:
    """Remove finished entries while preserving any currently running command."""
    with _lock:
        events = _load_locked()
        before = len(events)
        events[:] = [event for event in events if event["status"] in ("running", "awaiting_confirmation")]
        removed = before - len(events)
        _save_locked()
        return removed


def summary() -> dict[str, int]:
    with _lock:
        events = _load_locked()
        return {
            "total": len(events),
            "succeeded": sum(e["status"] == "succeeded" for e in events),
            "failed": sum(e["status"] in ("failed", "interrupted") for e in events),
            "pending": sum(e["status"] == "awaiting_confirmation" for e in events),
            "running": sum(e["status"] == "running" for e in events),
        }


def reset_cache() -> None:
    """Test helper: discard in-memory state without touching disk."""
    global _events, _pending_id
    with _lock:
        _events = None
        _pending_id = None
