"""Bounded local conversational projection; never stores unapproved response content."""
from __future__ import annotations
import json, os, re, tempfile, threading
from pathlib import Path
from .privacy_metadata import PRIVATE_RESULT_METADATA, is_private_response, private_response_command

LIMIT=4
MAX_TEXT=32768
MAX_FILE=1_000_000
_HIDDEN_INPUT="[Команда скрыта из соображений приватности]"
# Exact harmless response literals. Unmarked arbitrary assistant content is
# never eligible: legacy handlers may return clipboard text or private titles.
_SAFE_FIXED=frozenset(("Готово.","Да, сэр.","Слушаю вас.","Я здесь.","Хорошо, не буду мешать",
    "Включаю тёмную тему JARVIS.","Тёмная тема отключена. Включаю светлую тему JARVIS.",
    "Включаю светлую тему JARVIS.","Светлая тема отключена. Включаю тёмную тему JARVIS.","Переключаю тему JARVIS."))
_NUMBERS=r"(?:ноль|один|одна|два|две|три|четыре|пять|шесть|семь|восемь|девять|десять|одиннадцать|двенадцать|тринадцать|четырнадцать|пятнадцать|шестнадцать|семнадцать|восемнадцать|девятнадцать|двадцать|тридцать|сорок|пятьдесят)"
_CLOCK=re.compile(r"Сейчас (?:"+_NUMBERS+r" ){1,2}(?:час|часа|часов) (?:"+_NUMBERS+r" ){1,2}(?:минута|минуты|минут)\.?",re.I)
_CLOCK_DIGITS=re.compile(r"Сейчас (?:[01]?\d|2[0-3]):[0-5]\d\.?",re.I)
_DATE=re.compile(r"Сегодня (?:понедельник|вторник|среда|четверг|пятница|суббота|воскресенье), (?:[1-9]|[12]\d|3[01]) (?:января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)\.?",re.I)
_PRIVATE_CHAT_QUERY=re.compile(r"^(?:найди|поищи|отыщи) текст(?:\s|$)",re.I)
_CLOCK_COMMANDS=frozenset(("который час","сколько времени","сколько сейчас времени","what time"))
_DATE_COMMANDS=frozenset(("какое число","какое сегодня число","какой день","какой сегодня день","какая дата","какая сегодня дата"))

class _GeneratedResponse(str):
    """Origin marker from actual trusted clock/date generators only."""
class _ApprovedResponse(str):
    pass
class StartupNotice(str):
    """A readiness notification, not a conversational history row."""


def _classifier(text):
    # Import lazily; this module owns no global profile path or OS provider.
    from .action_center import history_command_text
    return history_command_text(text)


def _safe_shape(text):
    return text in _SAFE_FIXED or bool(_CLOCK.fullmatch(text) or _CLOCK_DIGITS.fullmatch(text) or _DATE.fullmatch(text))


def generated_response(value):
    """Mark a value only at the audited clock/date generation sites."""
    if type(value) is str and (_CLOCK.fullmatch(value) or _CLOCK_DIGITS.fullmatch(value) or _DATE.fullmatch(value)):
        return _GeneratedResponse(value)
    return value


def approved_response(command, value, *, private=True, generated_ack=False):
    """Opt in only explicitly bounded outputs after the existing privacy decision.

    The original result is not changed, and the copy remains str-compatible.
    No broad 'not redacted' inference for arbitrary legacy handlers.
    """
    if private or not isinstance(value,str) or is_private_response(value):return value
    try:
        cmd=" ".join(command.lower().replace("ё","е").split()).strip(" .!?,")
        _,hidden=_classifier(command)
        if hidden or private_response_command(command):return value
        if (generated_ack is True and type(value) is str and value=="Готово.") or (isinstance(value,_GeneratedResponse) and ((cmd in _CLOCK_COMMANDS and (_CLOCK.fullmatch(value) or _CLOCK_DIGITS.fullmatch(value))) or (cmd in _DATE_COMMANDS and _DATE.fullmatch(value)))):
            return _ApprovedResponse(value)
    except Exception:
        pass
    return value


def _project(role, value, *, restored=False):
    role="user" if role=="user" else "jarvis"
    try:
        if not isinstance(value,str) or len(value)>MAX_TEXT or is_private_response(value):
            return role, _HIDDEN_INPUT if role=="user" else PRIVATE_RESULT_METADATA
        value.encode("utf8",errors="strict")
        safe,hidden=_classifier(value)
        if role=="user":
            if hidden:return role,str(safe)
            if private_response_command(value) or _PRIVATE_CHAT_QUERY.match(" ".join(value.split()).strip(" .!?,")):return role,_HIDDEN_INPUT
            # The chat sees pre-dispatch punctuation, wake words and fillers.
            # Check both forms, preserve the original for ordinary messages.
            from .textnorm import strip_punct
            from .action_center import _history_payload_shape
            normalized=" ".join(re.sub(r"\b(?:пожалуйста|сэр)\b"," ",strip_punct(value),flags=re.I).split())
            normalized=re.sub(r"^(?:(?:будьте добры|будь добр|прошу|можешь|можно)\s+)+","",normalized,flags=re.I)
            for shape in (normalized,_history_payload_shape(normalized)):
                shape=re.sub(r"^(?:(?:будьте добры|будь добр|прошу|можешь|можно)\s+)+","",shape,flags=re.I)
                if _classifier(shape)[1] or private_response_command(shape) or _PRIVATE_CHAT_QUERY.match(shape):
                    return role,_HIDDEN_INPUT
            return role,str(value)
        if hidden:return role,PRIVATE_RESULT_METADATA
        if value==PRIVATE_RESULT_METADATA:return role,PRIVATE_RESULT_METADATA
        if (restored or isinstance(value,_ApprovedResponse)) and _safe_shape(value):
            return role,str(value)
    except Exception:
        pass
    return role,_HIDDEN_INPUT if role=="user" else PRIVATE_RESULT_METADATA


def _unique_object(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError("Duplicate recent chat key")
        result[key]=value
    return result


def load_recent(path):
    """Strict bounded schema; malformed, oversized or unavailable files fail closed."""
    try:
        with Path(path).open("rb") as stream:
            raw=stream.read(MAX_FILE+1)
        if len(raw)>MAX_FILE:return []
        data=json.loads(raw.decode("utf8"),object_pairs_hook=_unique_object)
        if type(data) is not dict or set(data)!={"version","messages"} or type(data["version"]) is not int or data["version"] not in (1,2):return []
        version=data["version"]
        rows=data["messages"]
        if type(rows) is not list or len(rows)>LIMIT:return []
        result=[]
        for row in rows:
            keys={"role","text"} if version==1 else {"role","text","origin"}
            if type(row) is not dict or set(row)!=keys or row["role"] not in ("user","jarvis") or type(row["text"]) is not str:return []
            if version==2 and row["origin"] not in (("user",) if row["role"]=="user" else ("generated","redacted")):return []
            # Version 1 did not record origin. Never infer an assistant's
            # provenance merely from a previously stored phrase.
            approved=version==2 and row.get("origin")=="generated"
            result.append(_project(row["role"],row["text"],restored=approved))
        return result
    except (OSError,ValueError,TypeError,UnicodeError,RecursionError):
        return []


def _write_recent(path, rows):
    # Caller supplies only the safe immutable projection. No raw display log.
    payload={"version":2,"messages":[{"role":role,"text":text,"origin":"user" if role=="user" else ("redacted" if text==PRIVATE_RESULT_METADATA else "generated")} for role,text in rows]}
    raw=json.dumps(payload,ensure_ascii=False,separators=(",",":")).encode("utf8")
    if len(rows)>LIMIT or len(raw)>MAX_FILE:raise ValueError("Recent chat exceeds limit")
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=None
    try:
        with tempfile.NamedTemporaryFile(mode="wb",prefix=path.name+".",suffix=".tmp",dir=path.parent,delete=False) as stream:
            temporary=Path(stream.name);stream.write(raw);stream.flush();os.fsync(stream.fileno())
        os.replace(temporary,path)
    finally:
        if temporary is not None:
            try:temporary.unlink(missing_ok=True)
            except OSError:pass


class RecentChat:
    """One coalescing writer; append never blocks on disk. Normal close waits boundedly."""
    def __init__(self,path,*,restore=True):
        self.path=Path(path)
        self._rows=tuple(load_recent(self.path)) if restore else ()
        self._condition=threading.Condition()
        self._pending=None;self._worker=None;self._worker_token=None;self._closed=False;self._failed=False
    def snapshot(self):
        with self._condition:return list(self._rows)
    def append(self,role,text):
        if isinstance(text,StartupNotice):return False
        row=_project(role,text)
        with self._condition:
            if self._closed:return False
            self._rows=(*self._rows,row)[-LIMIT:]
            self._pending=self._rows
            if self._worker is None:
                token=object()
                self._worker_token=token
                try:
                    self._worker=threading.Thread(target=self._drain,args=(token,),name="JARVIS-recent-chat",daemon=True)
                    self._worker.start()
                except Exception:
                    # A start can be reported as failed after enqueue. The
                    # condition is still held: revoke ownership before any
                    # such worker can take a pending snapshot.
                    if self._worker_token is token:
                        self._worker=None;self._worker_token=None;self._failed=True
                        self._condition.notify_all()
                    return False
            return True
    def _drain(self,token):
        while True:
            with self._condition:
                if self._worker_token is not token:return
                rows=self._pending;self._pending=None
                if rows is None:
                    self._worker=None;self._worker_token=None;self._condition.notify_all();return
            try:
                _write_recent(self.path,rows);failed=False
            except Exception:
                failed=True
            with self._condition:
                self._failed=failed
    def flush(self,timeout=1.5):
        with self._condition:
            done=self._condition.wait_for(lambda:self._worker is None,timeout=max(0.,float(timeout)))
            return done and self._pending is None and not self._failed
    def close(self,timeout=1.5):
        with self._condition:self._closed=True
        return self.flush(timeout)
