"""Explicit old/new correction of existing automatic browser/editor memory.

No settings or application action. Closed value catalogs, no free text write.
Only a consented auto:user:high canonical preference can be replaced.
"""
from __future__ import annotations
from dataclasses import dataclass
import re,time
from .memory_language import BROWSERS, TOOLS
from . import task_cancel

_VALUES=frozenset(BROWSERS.values())
_NAMES="(?:"+"|".join(re.escape(k) for k in sorted(BROWSERS,key=lambda k:(-len(k),k)))+")"
_NEW=r"(?P<new>"+_NAMES+r")"
_OLD=r"(?P<old>"+_NAMES+r")"
_FORMS=tuple(re.compile(s) for s in (
    r"(?:нет,? )?(?:теперь )?(?:я )?предпочитаю (?:браузер )?"+_NEW+r" вместо (?:браузера )?"+_OLD,
    r"(?:нет,? )?(?:теперь )?(?:я )?предпочитаю (?:браузер )?"+_NEW+r",? а не (?:браузер )?"+_OLD,
    r"(?:я )?теперь вместо (?:браузера )?"+_OLD+r" предпочитаю (?:браузер )?"+_NEW,
    r"мой предпочитаемый браузер теперь "+_NEW+r" вместо (?:браузера )?"+_OLD,
))
# Editor forms require an explicit editor marker; bare application names
# must never be interpreted as a correction of operational preferences.
_EDITOR_VALUES=frozenset(TOOLS.values())
_EDITOR_NAMES="(?:"+"|".join(re.escape(k) for k in sorted(TOOLS,key=lambda k:(-len(k),k)))+")"
_EDITOR_NEW=r"(?P<new>"+_EDITOR_NAMES+r")"
_EDITOR_OLD=r"(?P<old>"+_EDITOR_NAMES+r")"
_EDITOR_FORMS=tuple(re.compile(s) for s in (
    r"(?:нет,? )?(?:теперь )?(?:я )?предпочитаю редактор "+_EDITOR_NEW+r" вместо (?:редактора )?"+_EDITOR_OLD,
    r"(?:нет,? )?(?:теперь )?(?:я )?предпочитаю редактор "+_EDITOR_NEW+r",? а не (?:редактор )?"+_EDITOR_OLD,
    r"(?:я )?теперь вместо редактора "+_EDITOR_OLD+r" предпочитаю (?:редактор )?"+_EDITOR_NEW,
    r"мой предпочитаемый редактор теперь "+_EDITOR_NEW+r" вместо (?:редактора )?"+_EDITOR_OLD,
))
_HEADS=frozenset(("нет","теперь","я","предпочитаю","мой"))
_INPUT=re.compile(r"[А-Яа-яЁёA-Za-z ,]{1,149}[.!]?\Z")
KIND="предпочтение"
LABEL="браузер"
EDITOR="редактор"
SOURCE="auto:user:high"

@dataclass(frozen=True)
class Correction:
    old:str
    new:str
    label:str=LABEL

def parse(text):
    if type(text) is not str or not 5<=len(text)<=150:return None
    head=text.lstrip(" ").replace(","," ",1).partition(" ")[0].casefold()
    if head not in _HEADS or _INPUT.fullmatch(text) is None:return None
    value=" ".join(text.casefold().replace("ё","е").split()).rstrip(".!").strip()
    for pattern in _FORMS:
        m=pattern.fullmatch(value)
        if m:
            return Correction(BROWSERS[m["old"]],BROWSERS[m["new"]])
    # Use a necessary-condition marker before attempting editor-only regexes.
    if "редактор" in value:
        for pattern in _EDITOR_FORMS:
            m=pattern.fullmatch(value)
            if m:return Correction(TOOLS[m["old"]],TOOLS[m["new"]],EDITOR)
    return None

def valid(value):
    if (type(value) is not Correction or type(value.label) is not str
            or type(value.old) is not str or type(value.new) is not str):return False
    values=_VALUES if value.label==LABEL else _EDITOR_VALUES if value.label==EDITOR else ()
    return value.old in values and value.new in values


def preference_key(value):
    # Only the validated fixed kind can choose a manual override guard.
    if not valid(value):raise ValueError("correction category")
    return "browser" if value.label==LABEL else "editor"

def apply(db,stamp,correction,fts,*,generation,stopped=lambda:False):
    """Called only inside the existing BEGIN IMMEDIATE memory transaction."""
    from . import automatic_memory as auto,semantic_memory as mem
    if not valid(correction):return "Уточните прежний и новый браузер. Память не изменялась.",False
    category=correction.label
    genitive="браузера" if category==LABEL else "редактора"
    prepositional="браузере" if category==LABEL else "редакторе"
    if (type(stamp) is not tuple or len(stamp)!=2 or stamp!=auto.ticket()
            or stamp[1]!=generation or not task_cancel.admitted() or not task_cancel.current(generation) or stopped()):
        return mem.STOP,False
    if not auto.mode(db) or db.execute("SELECT enabled FROM config").fetchone()!=(1,):
        return "Автоматическая память выключена. Запись не изменялась.",False
    if correction.old==correction.new:
        return f"Указан один и тот же {category}. Запись не изменялась.",False
    rows=db.execute("SELECT id,kind,label,value,stamp,source FROM notes WHERE canonical=? LIMIT 2",(category,)).fetchall()
    if len(rows)!=1:
        return f"Нет однозначной сохранённой автоматической записи о {prepositional}. Ничего не изменил.",False
    i,kind,label,old_at_value,old_at,source=rows[0]
    now=int(time.time())
    if (type(i) is not int or i<=0 or kind!=KIND or label!=category or source!=SOURCE
            or type(old_at) is not int or not 0<=now-old_at<=365*86400
            or old_at_value!=correction.old):
        return "Прежнее значение не совпало с актуальной автоматической записью, либо запись создана вручную. Ничего не изменил.",False
    if stamp!=auto.ticket() or not task_cancel.current(generation) or not task_cancel.admitted() or stopped():return mem.STOP,False
    terms=" ".join(mem.words(category+" "+correction.new+" "+KIND))
    if not terms or not mem.safe(correction.new):return mem.ERROR,False
    changed=db.execute("UPDATE notes SET value=?,stamp=?,terms=? WHERE id=? AND canonical=? AND label=? AND kind=? AND source=? AND value=? AND stamp=?",
        (correction.new,now,terms,i,category,category,KIND,SOURCE,correction.old,old_at)).rowcount
    if changed!=1:raise ValueError("correction CAS")
    if fts:
        db.execute("DELETE FROM idx WHERE rowid=?",(i,))
        db.execute("INSERT INTO idx(rowid,terms) VALUES(?,?)",(i,terms))
    proof=db.execute("SELECT id,kind,label,value,stamp,source,canonical,terms FROM notes WHERE id=?",(i,)).fetchone()
    if proof!=(i,KIND,category,correction.new,now,SOURCE,category,terms):raise ValueError("correction proof")
    # Returning purge=True lets the existing transaction rebuild FTS
    # segments before commit. No note ID or old arbitrary text is exposed.
    return f"Исправил предпочтение {genitive} в автоматической памяти. Настройки и сам {category} не менял.",True
