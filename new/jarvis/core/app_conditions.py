"""Typed, exact local process conditions.
No fuzzy process names, shell calls or model-provided identifiers.
"""
from dataclasses import dataclass
from enum import Enum
import re

PROCESS_NAMES={"steam":"steam.exe","telegram":"telegram.exe","discord":"discord.exe"}
PROCESS_ALIASES={"steam":"steam","стим":"steam","telegram":"telegram","телеграм":"telegram","телеграмм":"telegram","discord":"discord","дискорд":"discord"}

class State(str,Enum):
    RUNNING="running"
    NOT_RUNNING="not_running"
    UNKNOWN="unknown"

@dataclass(frozen=True)
class Condition:
    app: str
    running: bool

    @property
    def label(self):
        return "Если "+{"steam":"Steam","telegram":"Telegram","discord":"Discord"}[self.app]+(" запущен" if self.running else " не запущен")

def valid(condition):
    return type(condition) is Condition and type(condition.app) is str and condition.app in PROCESS_NAMES and type(condition.running) is bool

_ALIASES="|".join(map(re.escape,PROCESS_ALIASES))
_RULE=re.compile(rf"если ({_ALIASES}) (не )?(?:запущен|работает), ?(?:то )?(.+)")

# Explicit suffix condition with the same named process/state vocabulary.
# A comma and an exact process name are mandatory; no pronouns/guesses.
_SUFFIX=re.compile(rf"(.+?), ?(?:только )?если ({_ALIASES}) (не )?(?:запущен|работает)")

def parse_prefix(clean):
    """Full anchored prefix/suffix; caller independently parses the action."""
    if type(clean) is not str or not 1<=len(clean)<=800 or any(c in clean for c in "\r\n\t"):
        return None
    m=_RULE.fullmatch(clean)
    if m:return Condition(PROCESS_ALIASES[m[1]],m[2] is None),m[3]
    m=_SUFFIX.fullmatch(clean)
    if m:return Condition(PROCESS_ALIASES[m[2]],m[3] is None),m[1]
    return None

def process_state(rows,condition):
    # Caller obtains complete snapshot or exception; empty/incomplete/malformed
    # responses are UNKNOWN, never interpreted as absence.
    if not valid(condition) or type(rows) not in (tuple,list) or not 1<=len(rows)<=16384:
        return State.UNKNOWN
    pids=set();found=False
    for row in rows:
        if type(row) not in (tuple,list) or len(row)!=2:return State.UNKNOWN
        pid,name=row
        if (type(pid) is not int or not 0<=pid<=2**32-1 or pid in pids
                or type(name) is not str or not 1<=len(name)<=260 or not name.isprintable()
                or any(c in name for c in "/\\:")):return State.UNKNOWN
        pids.add(pid)
        if pid>0 and name.casefold()==PROCESS_NAMES[condition.app]:found=True
    return State.RUNNING if found else State.NOT_RUNNING

def evaluate(condition,snapshot):
    try:state=process_state(snapshot(),condition)
    except Exception:return None
    if state is State.UNKNOWN:return None
    return (state is State.RUNNING)==condition.running

def guarded(condition,snapshot,action,stopped):
    """Called only after approval; recheck predicate immediately before action.
    False, unknown or changed state cannot enter the adapter.
    """
    if not valid(condition) or stopped():return False
    first=evaluate(condition,snapshot)
    if stopped():return False
    if first is None:return {"ok":False,"condition":"unknown"}
    if not first:return {"ok":False,"condition":"skipped"}
    second=evaluate(condition,snapshot)
    if stopped():return False
    if second is not True:return {"ok":False,"condition":"unknown"}
    return action()
