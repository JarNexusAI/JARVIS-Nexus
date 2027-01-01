"""Bounded background tasks with cooperative cancellation and metadata receipts.
A returned Future is not proof of a native postcondition. STOP never claims rollback.
"""
from __future__ import annotations
from collections import OrderedDict
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import Enum
import threading
import time
import uuid
import weakref
from typing import Any, Callable


class TaskState(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"  # handler returned; not independently verified
    FAILED = "failed"
    CANCELLED = "cancelled"  # no handler start proved
    STOP_REQUESTED = "stop_requested"  # worker may still be running
    UNCERTAIN = "uncertain"  # stop after admission, no verified rollback/result


class TaskQueueFull(RuntimeError):
    """Bounded admission rejected this task before its handler began."""


@dataclass(frozen=True)
class TaskReceipt:
    task_id: str
    state: TaskState
    started: bool
    stop_requested: bool
    may_have_effect: bool
    duration_ms: int

    def to_dict(self) -> dict[str, Any]:
        return {"task_id": self.task_id, "state": self.state.value, "started": self.started,
                "stop_requested": self.stop_requested, "may_have_effect": self.may_have_effect,
                "duration_ms": self.duration_ms, "verified": False}


@dataclass
class _Lifecycle:
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False)
    ready: threading.Event = field(default_factory=threading.Event, repr=False)
    started_at: float | None = None
    finished_at: float | None = None


@dataclass
class TaskHandle:
    id: str
    future: Future
    stop_event: threading.Event
    created_at: float
    _life: _Lifecycle = field(default_factory=_Lifecycle, repr=False, compare=False)

    def receipt(self) -> TaskReceipt:
        with self._life.lock:
            started = self._life.started_at is not None
            stopped = self.stop_event.is_set()
            if self.future.cancelled():
                state = TaskState.CANCELLED if not started else TaskState.UNCERTAIN
            elif not self.future.done():
                state = TaskState.STOP_REQUESTED if stopped else TaskState.RUNNING if self.future.running() else TaskState.QUEUED
            elif stopped:
                state = TaskState.UNCERTAIN if started else TaskState.CANCELLED
            else:
                try:
                    failure = self.future.exception()
                    state = TaskState.FAILED if failure is not None else TaskState.SUCCEEDED
                except CancelledError:
                    state = TaskState.CANCELLED if not started else TaskState.UNCERTAIN
            end = self._life.finished_at if self._life.finished_at is not None else time.monotonic()
            return TaskReceipt(self.id, state, started, stopped, started, max(0, int((end-self.created_at)*1000)))

    @property
    def state(self) -> TaskState:
        return self.receipt().state

    def wait_ready(self, timeout: float | None = None) -> bool:
        """Wake on completed Future or explicit cooperative stop; no polling loop."""
        if self.future.done() or self.stop_event.is_set():return True
        return self._life.ready.wait(timeout)

    def cancel(self) -> bool:
        # A completed Future is immutable: a later cancel cannot rewrite its
        # receipt. A running handler may ignore stop, so False retains its old
        # Future.cancel() meaning, not a claim that STOP was ignored.
        with self._life.lock:
            if self.future.done():return False
            self.stop_event.set()
            self._life.ready.set()
        # Future.cancel invokes callbacks synchronously. Do not hold the
        # lifecycle lock while a manager callback could need its own lock.
        return self.future.cancel()


class TaskManager:
    def __init__(self, *, max_workers: int = 4, thread_name_prefix: str = "jarvis-task",
                 max_pending: int = 64, history_limit: int = 128):
        workers = max(1, min(int(max_workers), 16))
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix=thread_name_prefix)
        self._max_pending = max(1, min(int(max_pending), 256))
        self._history_limit = max(1, min(int(history_limit), 512))
        self._tasks: dict[str, TaskHandle] = {}
        # Only immutable metadata is retained after completion. A weak handle
        # reference preserves get() for callers that still own the Future
        # without retaining its possibly private return value in this service.
        self._history: OrderedDict[str, TaskReceipt] = OrderedDict()
        self._recent_handles: weakref.WeakValueDictionary[str, TaskHandle] = weakref.WeakValueDictionary()
        self._lock = threading.RLock()
        self._closed = False

    def _complete(self, handle: TaskHandle) -> None:
        handle._life.ready.set()
        with handle._life.lock:
            if handle._life.finished_at is None:handle._life.finished_at = time.monotonic()
            receipt = handle.receipt()
        with self._lock:
            if self._tasks.get(handle.id) is not handle:return
            self._tasks.pop(handle.id, None)
            self._history[handle.id] = receipt
            self._recent_handles[handle.id] = handle
            while len(self._history)>self._history_limit:
                old,_ = self._history.popitem(last=False)
                self._recent_handles.pop(old,None)

    def submit(self, function: Callable[..., Any], *args: Any, **kwargs: Any) -> TaskHandle:
        with self._lock:
            if self._closed:
                raise RuntimeError("Диспетчер задач уже закрыт")
            # Do not count a completed callback waiting for the manager lock as
            # a queued task. It is safe to finalize its metadata here as well.
            for handle in tuple(self._tasks.values()):
                if handle.future.done():self._complete(handle)
            if len(self._tasks)>=self._max_pending:raise TaskQueueFull("Очередь JARVIS заполнена")
            task_id = uuid.uuid4().hex
            stop_event = threading.Event()
            life = _Lifecycle()
            created = time.monotonic()
            gate = threading.Event();accepted = False
            def worker():
                gate.wait()
                # ThreadPoolExecutor.submit may enqueue before a thread start
                # throws. An uncertain admission must never run later.
                if not accepted:raise CancelledError()
                # Linearize admission against cancel_all's broadcast: a
                # queued task cannot start between individual STOP signals.
                with self._lock,life.lock:
                    if stop_event.is_set():raise CancelledError()
                    life.started_at = time.monotonic()
                try:return function(*args, stop_event=stop_event, **kwargs)
                finally:
                    with life.lock:life.finished_at = time.monotonic()
            try:
                future = self._pool.submit(worker)
                handle = TaskHandle(task_id, future, stop_event, created, life)
                self._tasks[task_id] = handle
                future.add_done_callback(lambda _: self._complete(handle))
                accepted = True
                return handle
            except BaseException:
                stop_event.set()
                self._tasks.pop(task_id,None)
                raise
            finally:gate.set()

    def get(self, task_id: str) -> TaskHandle | None:
        with self._lock:
            return self._tasks.get(task_id) or self._recent_handles.get(task_id)

    def receipt(self, task_id: str) -> TaskReceipt | None:
        with self._lock:
            active = self._tasks.get(task_id)
            if active is None:return self._history.get(task_id)
        snapshot=active.receipt()
        with self._lock:
            return snapshot if self._tasks.get(task_id) is active else self._history.get(task_id,snapshot)

    def recent_receipts(self, limit: int = 20) -> tuple[TaskReceipt, ...]:
        with self._lock:
            return tuple(reversed(self._history.values()))[:max(0,min(int(limit),self._history_limit))]

    def cancel(self, task_id: str) -> bool:
        handle = self.get(task_id)
        return handle.cancel() if handle else False

    def cancel_all(self) -> int:
        """Signal only this manager's currently owned unfinished tasks; never wait or kill."""
        signaled = []
        with self._lock:
            # Mark every currently owned task before releasing the worker
            # admission lock. Future.cancel invokes completion callbacks;
            # run those outside the manager/lifecycle locks.
            for handle in tuple(self._tasks.values()):
                with handle._life.lock:
                    if not handle.future.done() and not handle.stop_event.is_set():
                        handle.stop_event.set()
                        handle._life.ready.set()
                        signaled.append(handle)
        for handle in signaled:handle.future.cancel()
        return len(signaled)

    def shutdown(self, *, wait: bool = True, cancel_pending: bool = True) -> None:
        with self._lock:
            if self._closed:return
            self._closed = True
            handles = tuple(self._tasks.values())
        for handle in handles:
            if cancel_pending and not handle.future.done():handle.cancel()
        self._pool.shutdown(wait=wait, cancel_futures=cancel_pending)
