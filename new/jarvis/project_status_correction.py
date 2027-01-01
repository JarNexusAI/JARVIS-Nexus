"""Closed project-status correction candidate. NOT routed or user-runnable.

No IO, model, action dispatch or schema mutations. The host must enter the
existing BEGIN IMMEDIATE transaction, validate raw direct-user admission,
and check the exact same cancellation/epoch guard immediately before COMMIT.
The update is pending until that commit. A successful update requires the
host to invalidate automatic-memory/project focus and use the usual bounded
post-commit VACUUM/privacy response route. The caller must rollback on error.
"""
from dataclasses import dataclass
import re
import sqlite3
import time
from . import automatic_memory as auto, semantic_memory as mem, task_cancel
from .memory_language import STATUS, NAME, entity

KIND = "\u043f\u0440\u043e\u0435\u043a\u0442"
PREFIX = "\u0441\u0442\u0430\u0442\u0443\u0441 \u043f\u0440\u043e\u0435\u043a\u0442\u0430 "
SOURCE = "auto:user:high"
_MAX_AGE = 365 * 86400
_VALUES = frozenset(STATUS.values())
_NAMES = "|".join(re.escape(value) for value in sorted(STATUS, key=lambda s: (-len(s), s)))
# The project grammar is existing NAME; status fragments only come from the fixed catalog.
_FORM = re.compile(r"\u0441\u0442\u0430\u0442\u0443\u0441 \u043f\u0440\u043e\u0435\u043a\u0442\u0430 (?P<name>" + NAME + r") \u0442\u0435\u043f\u0435\u0440\u044c (?P<new>" + _NAMES +
                   r"),? \u0430 \u043d\u0435 (?P<old>" + _NAMES + r")")
_INPUT = re.compile(r"[\u0410-\u042f\u0430-\u044f\u0401\u0451A-Za-z0-9 ,\-]{1,179}[.!]?\Z")

@dataclass(frozen=True)
class Correction:
    name: str
    old: str
    new: str

@dataclass(frozen=True)
class Outcome:
    state: str
    # Only true for an update awaiting the host's COMMIT.
    purge_after_commit: bool = False

def reservation(text):
    """A typed prefix can reserve a malformed correction without yielding authority."""
    if type(text) is not str or not 1 <= len(text) <= 380:
        return False
    value = mem.clean(text)
    return value.startswith(PREFIX) and bool(re.search(r"\b\u0442\u0435\u043f\u0435\u0440\u044c\b", value[len(PREFIX):]))

def parse(text):
    if type(text) is not str or _INPUT.fullmatch(text) is None:
        return None
    match = _FORM.fullmatch(mem.clean(text))
    if match is None:
        return None
    correction = Correction(match["name"], STATUS[match["old"]], STATUS[match["new"]])
    return correction if valid(correction) else None

def valid(correction):
    return (type(correction) is Correction and type(correction.name) is str
            and 2 <= len(correction.name) <= 40
            and type(correction.old) is str and type(correction.new) is str
            and len(correction.old) <= 40 and len(correction.new) <= 40
            and correction.old in _VALUES and correction.new in _VALUES
            and mem.clean(correction.name) == correction.name
            and not any(word in ("\u0442\u0435\u043f\u0435\u0440\u044c", "\u0441\u0442\u0430\u0442\u0443\u0441", "\u0430") for word in correction.name.split())
            and entity(correction.name) and mem.safe(PREFIX + correction.name)
            and len(PREFIX + correction.name) <= 64)

def apply(db, stamp, correction, fts, *, generation, stopped):
    """Conditional CAS inside caller's transaction; never COMMITs or reports success.

    Failure states are fixed, content-free enum labels. A local savepoint rolls
    back this module's SQL on refusal, exception or STOP. The host must fence
    COMMIT itself and never treat pending_commit as a confirmed write.
    """
    if not valid(correction) or type(fts) is not bool or not callable(stopped):
        return Outcome("invalid")
    if (type(stamp) is not tuple or len(stamp) != 2 or type(generation) is not int
            or type(stamp[0]) is not int or type(stamp[1]) is not int
            or stamp[1] != generation or not isinstance(db, sqlite3.Connection)):
        return Outcome("invalid")
    try:
        active_transaction = db.in_transaction
    except sqlite3.Error:
        return Outcome("invalid")
    if not active_transaction:
        return Outcome("invalid")
    revoked = False
    def current():
        nonlocal revoked
        if not revoked:
            try:
                revoked = (stamp != auto.ticket() or not task_cancel.current(generation)
                           or not task_cancel.admitted() or bool(stopped()))
            except Exception:
                revoked = True
        return not revoked
    if not current():
        return Outcome("cancelled")
    if correction.old == correction.new:
        return Outcome("unchanged")
    label = PREFIX + correction.name
    # Strictly the existing initialized schema and policy, not an implicit enable.
    try:
        if db.execute("PRAGMA application_id").fetchone() != (790079,) or db.execute("PRAGMA user_version").fetchone() != (1,):
            return Outcome("invalid")
        if (db.execute("SELECT enabled FROM config LIMIT 2").fetchall() != [(1,)]
                or not auto.mode(db)
                or db.execute("SELECT id,active FROM auto_policy LIMIT 2").fetchall() != [(1, 1)]):
            return Outcome("disabled")
        if (bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='idx'").fetchone()) != fts
                or db.execute("SELECT 1 FROM sqlite_master WHERE type IN ('trigger','view')").fetchone()):
            return Outcome("invalid")
        rows = db.execute("SELECT id,kind,label,value,stamp,source,canonical,terms FROM notes WHERE canonical=? LIMIT 2", (label,)).fetchall()
        if len(rows) != 1:
            return Outcome("missing_or_ambiguous")
        i, kind, old_label, old_value, old_stamp, source, canonical, previous_terms = rows[0]
        now = int(time.time())
        old_terms = " ".join(mem.words(label + " " + correction.old + " " + KIND))
        if (type(i) is not int or i <= 0 or kind != KIND or old_label != label
                or canonical != label or source != SOURCE or type(old_stamp) is not int
                or not 0 <= now - old_stamp <= _MAX_AGE or old_value != correction.old
                or not old_terms or previous_terms != old_terms):
            return Outcome("conflict")
        if fts and db.execute("SELECT terms FROM idx WHERE rowid=? LIMIT 2", (i,)).fetchall() != [(old_terms,)]:
            return Outcome("index_mismatch")
    except (sqlite3.Error, ValueError, TypeError, OverflowError):
        return Outcome("invalid")
    if not current():
        return Outcome("cancelled")
    terms = " ".join(mem.words(label + " " + correction.new + " " + KIND))
    if not terms or not mem.safe(correction.new):
        return Outcome("invalid")
    db.execute("SAVEPOINT project_status_cas")
    changed = False
    result = Outcome("error")
    try:
        if not current():
            result = Outcome("cancelled")
            return result
        count = db.execute(
            "UPDATE notes SET value=?,stamp=?,terms=? WHERE id=? AND canonical=? AND label=? AND kind=? AND source=? AND value=? AND stamp=? AND terms=?",
            (correction.new, now, terms, i, label, label, KIND, SOURCE, correction.old, old_stamp, old_terms)).rowcount
        if count != 1:
            return result
        if not current():
            return Outcome("cancelled")
        if fts:
            db.execute("DELETE FROM idx WHERE rowid=?", (i,))
            db.execute("INSERT INTO idx(rowid,terms) VALUES(?,?)", (i, terms))
            # Rebuild immutable FTS segments in the same savepoint, like existing
            # correction/forget. No stale old field remains in the search index.
            db.execute("INSERT INTO idx(idx) VALUES('rebuild')")
        proof = db.execute("SELECT id,kind,label,value,stamp,source,canonical,terms FROM notes WHERE id=?", (i,)).fetchone()
        if (proof != (i, KIND, label, correction.new, now, SOURCE, label, terms)
                or (fts and db.execute("SELECT terms FROM idx WHERE rowid=? LIMIT 2", (i,)).fetchall() != [(terms,)])):
            return result
        if not current():
            return Outcome("cancelled")
        changed = True
        return Outcome("pending_commit", True)
    except (sqlite3.Error, ValueError, TypeError, OverflowError):
        return result
    finally:
        if not changed:
            db.execute("ROLLBACK TO project_status_cas")
        db.execute("RELEASE project_status_cas")
