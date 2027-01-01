"""Strict bounded durable one-shot queue. A claim is removed before delivery.

This deliberately provides at-most-once delivery: a crash between a durable
claim and its callback can lose that occurrence. It never retries an uncertain
effect. Callbacks are trusted, injected by the application, not persisted.
"""
from __future__ import annotations
import json
import math
import os
import stat
import threading
import time
import uuid
from pathlib import Path
from .schedule_storage import ScheduleStorage, ScheduleStorageConflict, strict_json

MAX_ITEMS=100
MAX_DELAY=366*86400
MAX_BYTES=256_000

def finite_clock(value):
    return type(value) in (int,float) and math.isfinite(value) and value>0

class _ExclusiveOwner:
    """One live manager per schedule path; OS releases its lock after crash.

    The sidecar is never unlinked (which could split the lock on POSIX).
    It contains no schedule data. This is cooperative process protection,
    not a barrier against malicious modification by the same OS user.
    """
    def __init__(self,path):
        lock_path=Path(str(path)+".lock")
        lock_path.parent.mkdir(parents=True,exist_ok=True)
        try:
            info=lock_path.lstat()
            if (not stat.S_ISREG(info.st_mode) or lock_path.is_symlink()
                    or getattr(info,"st_file_attributes",0)&getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",0)):
                raise ScheduleStorageConflict("Unsafe scheduler lock path")
        except FileNotFoundError:pass
        stream=lock_path.open("a+b")
        try:
            stream.seek(0)
            if os.name=="nt":
                import msvcrt
                msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            self.stream=stream
        except OSError as exc:
            stream.close()
            raise ScheduleStorageConflict("Another scheduler already owns this file") from exc
    def close(self):
        stream=getattr(self,"stream",None)
        if stream is not None:
            self.stream=None
            stream.close()

class DurableOnceQueue:
    def __init__(self,path,callback,validator,prefix,*,clock=time.time,start_worker=True,id_length=24):
        self.path=Path(path)
        if not callable(callback) or not callable(validator):raise ValueError("Invalid scheduler backend")
        self._callback=callback
        self._validator=validator
        self._prefix=prefix
        self._id_length=id_length
        self.clock=clock
        self._condition=threading.Condition()
        self._owner=_ExclusiveOwner(self.path)
        self._storage=ScheduleStorage(self.path,MAX_BYTES)
        self._closed=False
        self._thread=None
        self._items=[]
        raw=self._storage.load_bytes()
        if raw is not None:
            try:
                document=strict_json(raw)
                if type(document) is not dict or set(document)!={"schema_version","items"} or type(document["schema_version"]) is not int or document["schema_version"]!=1:
                    raise ValueError("Unexpected one-shot schedule schema")
                self._items=self._validate_rows(document["items"])
            except (ValueError,TypeError,OverflowError,UnicodeError,RecursionError):
                self._storage.mark_issue("Файл разовых задач повреждён; восстановите его перед изменениями.")
        if start_worker:
            worker=threading.Thread(target=self._run_owned,name="JARVIS-"+prefix+"scheduler",daemon=True)
            worker.start()
            self._thread=worker

    def _validate_rows(self,rows):
        if type(rows) is not list or len(rows)>MAX_ITEMS:raise ValueError("Invalid one-shot schedule list")
        identifiers=set()
        result=[]
        for raw in rows:
            row=self._validator(raw)
            identifier=row["id"]
            if identifier in identifiers:raise ValueError("Duplicate schedule ID")
            identifiers.add(identifier)
            # Validators return independent copies, including nested action.
            result.append(row)
        return result

    def _require_open(self):
        if self._closed:raise ScheduleStorageConflict("Планировщик остановлен.")
        self._storage.require_current()

    def _snapshot(self):
        return [self._validator(row) for row in self._items]

    def _commit(self,rows):
        candidate=self._validate_rows(rows)
        payload=json.dumps({"schema_version":1,"items":candidate},ensure_ascii=False,indent=2,allow_nan=False).encode("utf8")
        self._storage.commit(payload,strict=True)
        self._items=candidate
        self._condition.notify_all()

    def _add(self,seconds,make_row,expected_rows=None,*,stop=None):
        if type(seconds) not in (int,float) or not math.isfinite(seconds) or not 0<seconds<=MAX_DELAY:
            raise ValueError("Допустимое время — от одной секунды до 366 дней.")
        with self._condition:
            self._require_open()
            if expected_rows is not None and (type(expected_rows) is not list or self._snapshot()!=expected_rows):
                raise ScheduleStorageConflict("Список изменился. Обновите его и подтвердите снова.")
            if len(self._items)>=MAX_ITEMS:raise ValueError("Достигнут лимит в 100 разовых задач.")
            now=self.clock()
            if not finite_clock(now) or not finite_clock(now+seconds) or now+seconds<=now:
                raise ValueError("Недопустимое время планировщика.")
            used={r["id"] for r in self._items}
            for _ in range(16):
                identifier=self._prefix+uuid.uuid4().hex[:self._id_length]
                if identifier not in used:break
            else:raise OSError("Не удалось создать уникальный ID задачи.")
            row=self._validator(make_row(identifier,now,now+seconds))
            if stop is not None and stop():raise InterruptedError("Остановлено до сохранения разовой задачи.")
            self._commit(self._items+[row])
            return self._validator(row)

    def list_for_ui(self):
        with self._condition:
            self._require_open()
            return self._snapshot()

    def cancel_exact(self,identifier,expected):
        if type(identifier) is not str or type(expected) is not dict:return False
        with self._condition:
            self._require_open()
            hits=[i for i,r in enumerate(self._items) if r["id"]==identifier]
            if len(hits)!=1:return False
            index=hits[0]
            if self._items[index]!=expected:return False
            self._commit(self._items[:index]+self._items[index+1:])
            return True

    def _cancel_matching(self,select):
        with self._condition:
            self._require_open()
            hits=select(self._snapshot())
            if not hits:return "missing"
            if len(hits)!=1:return "ambiguous"
            row=hits[0]
            if not self.cancel_exact(row["id"],row):return "missing"
            return "cancelled"

    def _claim_due_locked(self,now):
        if not finite_clock(now):return [],60.
        due=[r for r in self._items if r["next_at"]<=now]
        if not due:return [],None
        ids={r["id"] for r in due}
        try:self._commit([r for r in self._items if r["id"] not in ids])
        except ScheduleStorageConflict:return [],60.
        except OSError:return [],5.
        return sorted((self._validator(r) for r in due),key=lambda r:(r["next_at"],r["created_at"],r["id"])),None

    def dispatch_due(self):
        """Testable single polling cycle; never dispatch an unclaimed row."""
        with self._condition:
            if self._closed:return 0
            due,delay=self._claim_due_locked(self.clock())
        if delay is not None:return 0
        return self._deliver(due)

    def _deliver(self,due):
        delivered=0
        for row in due:
            with self._condition:
                if self._closed:return delivered
                try:self._storage.require_current()
                except OSError:return delivered
            # Callback already admitted cannot be recalled. Do not hold the
            # scheduler lock across speech or the trusted command executor.
            try:self._callback(self._validator(row));delivered+=1
            except Exception:pass
        return delivered

    def _run_owned(self):
        try:self._run()
        finally:self._owner.close()

    def _run(self):
        retry_at=0.
        while True:
            with self._condition:
                if self._closed:return
                remaining=retry_at-time.monotonic()
                if remaining>0:
                    self._condition.wait(min(60.,remaining));continue
                now=self.clock()
                due,delay=self._claim_due_locked(now)
                if delay is not None:
                    retry_at=time.monotonic()+delay
                    self._condition.wait(delay);continue
                retry_at=0.
                if not due:
                    next_at=min((r["next_at"] for r in self._items),default=None)
                    self._condition.wait(60. if next_at is None else max(.1,min(60.,next_at-now)))
                    continue
            self._deliver(due)

    def close(self):
        with self._condition:
            self._closed=True
            self._condition.notify_all()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)
        elif self._thread is None:self._owner.close()
