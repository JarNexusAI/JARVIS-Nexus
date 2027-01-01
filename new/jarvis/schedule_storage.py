"""Bounded local scheduler persistence guard.

Strict UI writes refuse an inconsistent/malformed load or changed raw bytes.
The final recheck before replace is not a cross-process compare-and-swap.
Legacy scheduler writes keep their existing behavior but record any conflict
as a sticky UI mutation blocker (including after a successful legacy save).
"""
from __future__ import annotations
import json
import os
import stat
import tempfile
from pathlib import Path


class ScheduleStorageConflict(OSError):
    """UI-visible persistence conflict; no strict mutation has been committed."""


def _key(info):
    return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns)


def read_bounded(path: Path, limit: int):
    """Return stable exact bytes or None for a genuinely absent local regular file."""
    path=Path(path)
    try:before=path.lstat()
    except FileNotFoundError:return None
    if (not stat.S_ISREG(before.st_mode) or path.is_symlink()
            or getattr(before,"st_file_attributes",0)&getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",0)
            or before.st_size>limit):
        raise ScheduleStorageConflict("Файл расписания не является обычным файлом допустимого размера.")
    try:
        with path.open("rb") as stream:
            opened=os.fstat(stream.fileno())
            if _key(before)!=_key(opened):
                raise ScheduleStorageConflict("Файл расписания изменился во время чтения.")
            data=stream.read(limit+1)
            after=os.fstat(stream.fileno())
        final=path.lstat()
    except FileNotFoundError as exc:
        raise ScheduleStorageConflict("Файл расписания изменился во время чтения.") from exc
    if (len(data)>limit or len(data)!=before.st_size or _key(before)!=_key(after)
            or _key(after)!=_key(final) or before.st_ctime_ns!=final.st_ctime_ns
            or opened.st_ctime_ns!=after.st_ctime_ns):
        raise ScheduleStorageConflict("Файл расписания изменился во время чтения.")
    return data


def _unique_pairs(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError("duplicate JSON field")
        result[key]=value
    return result


def _reject_constant(value):
    raise ValueError("non-finite JSON number: "+value)


def strict_json(raw):
    return json.loads(raw.decode("utf-8"),object_pairs_hook=_unique_pairs,parse_constant=_reject_constant)


class ScheduleStorage:
    """Owned by one in-process scheduler; callers hold its manager state lock."""
    def __init__(self,path,limit):
        self.path=Path(path)
        self.limit=int(limit)
        self.expected=None
        self.initialized=False
        self.issue=""

    def mark_issue(self,message):
        # Never silently clear a detected damaged/dropped/externally changed
        # load; the manager must be recreated after a separately reviewed repair.
        if not self.issue:self.issue=str(message)

    def load_bytes(self):
        try:
            self.expected=read_bounded(self.path,self.limit)
            self.initialized=True
            return self.expected
        except OSError as exc:
            self.mark_issue("Не удалось безопасно прочитать файл расписания.")
            return None

    def _compare(self):
        current=read_bounded(self.path,self.limit)
        if not self.initialized or current!=self.expected:
            raise ScheduleStorageConflict("Файл расписания изменён вне текущего планировщика.")

    def require_current(self):
        if self.issue:raise ScheduleStorageConflict(self.issue+" Изменение из интерфейса заблокировано.")
        try:self._compare()
        except OSError as exc:
            self.mark_issue(str(exc))
            raise ScheduleStorageConflict(self.issue+" Изменение из интерфейса заблокировано.") from exc

    def _observe_legacy(self):
        # Preserve established scheduler mutation/notification semantics, while
        # making any detected conflict sticky and visible to future UI requests.
        try:self._compare()
        except OSError as exc:self.mark_issue(str(exc))

    def commit(self,payload: bytes,*,strict=False):
        if not isinstance(payload,bytes) or len(payload)>self.limit:
            raise OSError("Состояние расписания превышает допустимый размер.")
        if strict:self.require_current()
        else:self._observe_legacy()
        self.path.parent.mkdir(parents=True,exist_ok=True)
        temp=None
        try:
            with tempfile.NamedTemporaryFile(mode="wb",prefix=self.path.name+".",suffix=".tmp",
                    dir=self.path.parent,delete=False) as stream:
                temp=Path(stream.name)
                stream.write(payload);stream.flush();os.fsync(stream.fileno())
            # Recheck only the expected local file, immediately before replace.
            # A different process may still race between this check and replace.
            if strict:self.require_current()
            else:self._observe_legacy()
            os.replace(temp,self.path)
        finally:
            if temp is not None:
                try:temp.unlink(missing_ok=True)
                except OSError:pass
        self.expected=payload
        self.initialized=True

