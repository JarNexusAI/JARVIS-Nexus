"""Exact local preference recall. Separate manual answer hint and auto note.
Read-only SQLite, closed values only; no settings, browser or model action.
"""
from __future__ import annotations
from dataclasses import dataclass
import os,re,sqlite3,stat,time
from pathlib import Path
from contextlib import closing

# Existing named automatic-memory questions. Do not broaden the generic
# «чем я обычно пользуюсь» request or project/editor/operational application.
BROWSER_QUESTIONS=frozenset(("каким браузером я пользуюсь","какой у меня браузер",
    "каким браузером я обычно пользуюсь","какой браузер я предпочитаю","какой мой основной браузер"))
STYLE_QUESTIONS=frozenset(("какие ответы мне нравятся","какие ответы я предпочитаю",
    "как я люблю получать ответы","в каком стиле мне отвечать"))
_HEADS=frozenset(("каким","какой","какие","как","в"))
_INPUT=re.compile(r"[А-Яа-яЁёA-Za-z ]{1,119}[.!?]?\Z")
_LABELS={"browser":"браузер","style":"стиль ответов"}
_STYLE_AUTO=frozenset(("ответы с примерами",))|frozenset(
    a+b for a in ("краткие ответы","подробные ответы") for b in (""," с примерами"," по пунктам"," без воды"))


def _classify(clean):
    return "browser" if clean in BROWSER_QUESTIONS else "style" if clean in STYLE_QUESTIONS else None


def request(text):
    if type(text) is not str or not 5<=len(text)<=120:return None
    if text.lstrip(" ").partition(" ")[0].casefold() not in _HEADS or _INPUT.fullmatch(text) is None:return None
    return _classify(" ".join(text.casefold().replace("ё","е").split()).rstrip(".!?").strip())


def reservation(text):
    value=request(text)
    if value is not None:return value
    if type(text) is not str or not 5<=len(text)<=120:return None
    words=text.lstrip().split(None,1)
    if not words or words[0].casefold() not in _HEADS:return None
    from .semantic_memory import clean
    # Normalized near-match reserves only refusal; original strict text is
    # required before reading any local value.
    return _classify(clean(text).strip(" ,;:"))


def manual_snapshot(key,prefs):
    from . import assistant_preferences as manual
    if type(key) is not str or key not in _LABELS:return ("invalid","")
    if not isinstance(prefs,dict):return ("unknown","")
    value=prefs.get(key,"")
    if type(value) is not str:return ("invalid","")
    if not value:return ("none","")
    allowed=manual.BROWSERS.values() if key=="browser" else manual.STYLES.values()
    return ("set",value) if value in allowed else ("invalid","")


@dataclass(frozen=True,repr=False)
class Evidence:
    state:str
    collecting:bool|None=None
    value:str=""
    stamp:int|None=None


def _allowed_value(key,value):
    if type(value) is not str:return False
    if key=="browser":
        from .memory_language import BROWSERS
        return value in BROWSERS.values()
    return key=="style" and value in _STYLE_AUTO


def read(key,stamp,*,stopped=lambda:False):
    """Only one exact canonical typed preference; no FTS/init or writes.

    Auto OFF retains prior notes by existing policy, but no table/consent
    means never read an alleged automatic row. An explicit user-saved typed
    semantic note is independent of auto opt-in; only closed values qualify.
    """
    from . import semantic_memory as mem, automatic_memory as auto,task_cancel,paths
    if type(key) is not str or key not in _LABELS or type(stamp) is not tuple or len(stamp)!=2 or not callable(stopped):return Evidence("error")
    def cancelled():
        try:return (stamp!=auto.ticket() or not task_cancel.admitted() or not task_cancel.current(stamp[1]) or stopped())
        except Exception:return True
    if cancelled():return Evidence("cancelled")
    if not mem._LOCK.acquire(False):return Evidence("error")
    try:
        if cancelled():return Evidence("cancelled")
        # DATA_DIR is the app-owned path already initialized by paths. Avoid
        # data_path() mkdir, SQLite create, migrations and FTS work on a read.
        p=Path(paths.DATA_DIR)/mem.NAME
        if not p.is_absolute():return Evidence("error")
        try:parent=p.parent.lstat()
        except FileNotFoundError:return Evidence("missing")
        if not stat.S_ISDIR(parent.st_mode) or getattr(parent,"st_file_attributes",0)&0x400 or p.parent.is_symlink():return Evidence("error")
        def no_sidecars():return not any(os.path.lexists(str(p)+suffix) for suffix in ("-wal","-shm","-journal"))
        if not no_sidecars():return Evidence("error")
        try:info=p.lstat()
        except FileNotFoundError:return Evidence("missing")
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or getattr(info,"st_file_attributes",0)&0x400
                or info.st_size>mem.LIMIT or p.is_symlink()):return Evidence("error")
        if info.st_size==0:return Evidence("missing")
        if cancelled():return Evidence("cancelled")
        with closing(sqlite3.connect(p.as_uri()+"?mode=ro",uri=True,timeout=0,isolation_level=None)) as db:
            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH,65536)
            limit=time.monotonic()+.35
            db.set_progress_handler(lambda:int(time.monotonic()>limit or cancelled()),1000)
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA temp_store=MEMORY")
            db.execute("BEGIN")
            if (db.execute("PRAGMA journal_mode").fetchone()!=("delete",)
                    or db.execute("PRAGMA application_id").fetchone()!=(790079,)
                    or db.execute("PRAGMA user_version").fetchone()!=(1,)
                    or db.execute("SELECT 1 FROM sqlite_master WHERE type IN ('trigger','view') LIMIT 1").fetchone()):return Evidence("error")
            cfg=db.execute("SELECT enabled FROM config LIMIT 2").fetchall()
            if cfg not in ([(0,)],[(1,)]):return Evidence("error")
            if cfg==[(0,)]:result=Evidence("off")
            else:
                active=None
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='auto_policy'").fetchone():
                    policy=db.execute("SELECT id,active FROM auto_policy LIMIT 2").fetchall()
                    if policy not in ([(1,0)],[(1,1)]):return Evidence("error")
                    active=policy==[(1,1)]
                label=_LABELS[key]
                rows=db.execute("SELECT kind,label,value,stamp,source,canonical FROM notes WHERE canonical=? LIMIT 2",(label,)).fetchall()
                if not rows:result=Evidence("never" if active is None else "empty",active)
                elif len(rows)!=1:result=Evidence("error",active)
                else:
                    kind,stored_label,value,at,source,canonical=rows[0]
                    # Generic explicit «исправь запись N» converts an automatic
                    # preference into a user-authored semantic note. That note
                    # is independent of auto opt-in and must not be discarded
                    # or relabeled as an automatic fact/answer-setting value.
                    if source=="auto:user:high" and active is None:result=Evidence("never")
                    elif (kind!="предпочтение" or stored_label!=label or canonical!=label or source not in ("auto:user:high","user")
                            or not _allowed_value(key,value) or not mem.safe(value)):
                        result=Evidence("unverified",active)
                    elif type(at) is not int or not 0<=time.time()-at<=365*86400:result=Evidence("expired",active)
                    else:result=Evidence("manual_note" if source=="user" else "ok",active,value,at)
            if cancelled():return Evidence("cancelled")
            if not no_sidecars():return Evidence("error")
        return Evidence("cancelled") if cancelled() else result
    except (sqlite3.Error,OSError,ValueError,TypeError,OverflowError):
        return Evidence("cancelled") if cancelled() else Evidence("error")
    finally:mem._LOCK.release()


def describe(key,manual,evidence):
    if type(key) is not str or key not in _LABELS or type(evidence) is not Evidence or type(manual) is not tuple or len(manual)!=2:return "Не удалось проверить предпочтения. Ничего не менял."
    label="браузера" if key=="browser" else "стиля ответов"
    manual_state,value=manual
    # Only closed, revalidated values may appear even if an internal caller
    # supplies a malformed snapshot. Arbitrary values never leave memory.
    if manual_state=="set" and manual_snapshot(key,{key:value})==manual:
        first=f"Ручное предпочтение {label} для ответов Jar: {value}."
    elif manual_state=="none":first=f"Отдельное ручное предпочтение {label} для ответов Jar не задано."
    else:first=f"Ручное предпочтение {label} подтвердить не удалось."
    if evidence.state in ("ok","manual_note") and _allowed_value(key,evidence.value) and type(evidence.stamp) is int and 0<=evidence.stamp<=10**12 and 0<=time.time()-evidence.stamp<=365*86400:
        date=time.strftime("%d.%m.%Y",time.localtime(evidence.stamp))
        if evidence.state=="manual_note":
            second=f"Отдельная явно сохранённая смысловая заметка от {date}: {evidence.value}. Это значение заметки, не ручная настройка для ответов Jar и не автоматическая запись."
            if evidence.collecting is False:second="Автосбор выключен. "+second
        else:
            state="Автосбор выключен; ранее сохранённая автоматическая запись" if evidence.collecting is False else "Отдельная автоматическая запись"
            second=f"{state} от {date}: {evidence.value}. Это сохранённое значение, а не изменение ручной настройки."
    else:
        known={"missing":"Локальной базы памяти нет.","off":"Смысловая память выключена.","never":"Автоматическая память не включалась.",
            "empty":"Подтверждённой автоматической записи нет.","unverified":"Запись не подтверждена как допустимое сохранённое предпочтение; значение не раскрываю.",
            "expired":"Автоматическая запись просрочена или дата не подтверждена.","error":"Состояние автоматической памяти проверить не удалось.",
            "cancelled":"Чтение памяти остановлено."}
        second=known.get(evidence.state,"Состояние автоматической памяти проверить не удалось.")
        if evidence.collecting is False:second="Автосбор выключен. "+second
    detail="Это сведения о предпочтении, не проверка реально используемого браузера." if key=="browser" else "Это сохранённые предпочтения, не проверка фактического ответа."
    return " ".join((first,second,detail,"Настройки и память не изменял."))
