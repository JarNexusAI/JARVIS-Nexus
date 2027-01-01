"""Explicit, local feedback records. No transcript, screen, action or training hooks."""
from __future__ import annotations
from dataclasses import dataclass
import ctypes
import json
import os
from pathlib import Path
import re
import stat
import threading
import unicodedata
import uuid

from .schedule_storage import ScheduleStorage, ScheduleStorageConflict, strict_json

VERSION = 1
MAX_RECORDS = 500
MAX_BYTES = 2_000_000
ROUTES = ("core","plan","chat","clarify","reference","stop","memory","other")
_ID = re.compile(r"[0-9a-f]{32}\Z")
_SECRET = re.compile(
    r"\b(?:парол\w*|секрет\w*|токен\w*|password|passphrase|api[ _-]?key|"
    r"access[ _-]?key|cookie\w*|куки|cvv|cvc|pin[ _-]?code)\b"
    r"|\b[\w.+-]+@[\w.-]+\.[a-zа-яё]{2,}\b"
    r"|\b\d{6,}\b"
    r"|(?:\+?\d[ ()-]*){9,}\d"
    r"|[a-z]:\\users\\",re.I
)


class LearningError(ValueError):
    """Fixed error codes only; never include user text, file content or paths."""


def guard_local_parent(path):
    """Only direct ordinary local parents; do not follow a reparse path."""
    path = Path(path)
    if (not path.is_absolute() or ".." in path.parts or
            str(path).startswith(("//","\\\\"))):
        raise LearningError("unsafe_path")
    if os.name=="nt" and ctypes.windll.kernel32.GetDriveTypeW(path.anchor)!=3:
        raise LearningError("unsafe_path")
    try:
        for parent in reversed(path.parents):
            info=parent.lstat()
            if (not stat.S_ISDIR(info.st_mode) or parent.is_symlink() or
                    getattr(info,"st_file_attributes",0)&getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",0)):
                raise LearningError("unsafe_path")
    except OSError as exc:
        raise LearningError("unsafe_path") from exc
    return path


def checked_text(value,limit):
    if type(value) is not str:
        raise LearningError("invalid_text")
    clean=value.strip()
    if not clean or len(clean)>limit or any(unicodedata.category(c).startswith("C") for c in clean):
        raise LearningError("invalid_text")
    if _SECRET.search(clean):
        raise LearningError("sensitive_text")
    return clean


@dataclass(frozen=True, slots=True)
class Feedback:
    id: str
    utterance: str
    expected_route: str
    expected_intent: str

    def data(self):
        return dict(id=self.id,utterance=self.utterance,expected_route=self.expected_route,
                    expected_intent=self.expected_intent)


def _feedback(row):
    if type(row) is not dict or set(row)!={"id","utterance","expected_route","expected_intent"}:
        raise LearningError("invalid_store")
    if (type(row["id"]) is not str or not _ID.fullmatch(row["id"]) or
            type(row["expected_route"]) is not str or row["expected_route"] not in ROUTES):
        raise LearningError("invalid_store")
    return Feedback(row["id"],checked_text(row["utterance"],500),row["expected_route"],
                    checked_text(row["expected_intent"],300))


def _parse(raw):
    if raw is None:
        return False,()
    try:
        doc=strict_json(raw)
        if (type(doc) is not dict or set(doc)!={"version","enabled","records"} or
                type(doc["version"]) is not int or doc["version"]!=VERSION or
                type(doc["enabled"]) is not bool or type(doc["records"]) is not list or
                len(doc["records"])>MAX_RECORDS):
            raise LearningError("invalid_store")
        records=tuple(_feedback(row) for row in doc["records"])
        if len({x.id for x in records})!=len(records):
            raise LearningError("invalid_store")
        return doc["enabled"],records
    except (ValueError,TypeError,UnicodeError,RecursionError) as exc:
        raise LearningError("invalid_store") from exc


class FeedbackStore:
    """One explicitly opted-in local store, guarded against stale/malformed writes."""
    def __init__(self,path):
        self.path=guard_local_parent(path)
        self._lock=threading.RLock()
        self._storage=ScheduleStorage(self.path,MAX_BYTES)
        raw=self._storage.load_bytes()
        if self._storage.issue:
            raise LearningError("storage_conflict")
        self.enabled,self._rows=_parse(raw)

    def snapshot(self):
        with self._lock:
            return self._rows

    def _current(self):
        guard_local_parent(self.path)
        try:
            self._storage.require_current()
        except OSError as exc:
            raise LearningError("storage_conflict") from exc

    def _save(self, enabled, records):
        self._current()
        data=json.dumps(dict(version=VERSION,enabled=enabled,records=[r.data() for r in records]),
                        ensure_ascii=False,separators=(",",":")).encode("utf8")
        if len(data)>MAX_BYTES:
            raise LearningError("capacity")
        try:
            self._storage.commit(data,strict=True)
        except OSError as exc:
            raise LearningError("storage_conflict") from exc
        self.enabled,self._rows=enabled,tuple(records)

    def set_enabled(self,enabled):
        if type(enabled) is not bool:
            raise LearningError("invalid_value")
        with self._lock:
            if enabled!=self.enabled:
                self._save(enabled,self._rows)

    def _manual(self,utterance,route,intent,record_id):
        if not self.enabled:
            raise LearningError("disabled")
        if type(route) is not str or route not in ROUTES:
            raise LearningError("invalid_value")
        return Feedback(record_id,checked_text(utterance,500),route,checked_text(intent,300))

    def add(self,utterance,route,intent):
        with self._lock:
            row=self._manual(utterance,route,intent,uuid.uuid4().hex)
            if len(self._rows)>=MAX_RECORDS:
                raise LearningError("capacity")
            if any((x.utterance.casefold(),x.expected_route,x.expected_intent.casefold())==
                   (row.utterance.casefold(),row.expected_route,row.expected_intent.casefold())
                   for x in self._rows):
                raise LearningError("duplicate")
            self._save(self.enabled,(*self._rows,row))
            return row

    def edit(self,record_id,utterance,route,intent):
        with self._lock:
            if not any(r.id==record_id for r in self._rows):
                raise LearningError("not_found")
            row=self._manual(utterance,route,intent,record_id)
            if any(x.id!=record_id and
                   (x.utterance.casefold(),x.expected_route,x.expected_intent.casefold())==
                   (row.utterance.casefold(),row.expected_route,row.expected_intent.casefold())
                   for x in self._rows):
                raise LearningError("duplicate")
            self._save(self.enabled,tuple(row if r.id==record_id else r for r in self._rows))
            return row

    def delete(self,record_id):
        with self._lock:
            rows=tuple(r for r in self._rows if r.id!=record_id)
            if len(rows)==len(self._rows):
                raise LearningError("not_found")
            self._save(self.enabled,rows)

    def clear(self):
        with self._lock:
            if self._rows:
                self._save(self.enabled,())

    def export(self,path):
        """Explicit JSONL export to a NEW file; never overwrites any other file."""
        target=guard_local_parent(path)
        if target.suffix.lower()!=".jsonl" or target==self.path:
            raise LearningError("unsafe_path")
        with self._lock:
            self._current()
            if not self._rows:
                raise LearningError("empty")
            lines=[json.dumps(dict(schema="jarvis-feedback-v1",source="user_confirmed",
                                   synthetic=False, **row.data()),ensure_ascii=False,
                              separators=(",",":")) for row in self._rows]
            raw=("\n".join(lines)+"\n").encode("utf8")
            if len(raw)>MAX_BYTES:
                raise LearningError("capacity")
            try:
                with target.open("xb") as output:
                    output.write(raw);output.flush();os.fsync(output.fileno())
            except OSError as exc:
                raise LearningError("export_failed") from exc
            return len(self._rows)
