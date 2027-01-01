"""Persistent recurring reminders with a single bounded scheduler thread."""
from __future__ import annotations

import json
import math
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Callable

from .paths import data_path
from .schedule_storage import ScheduleStorage, ScheduleStorageConflict, strict_json

FILE = data_path("recurring_reminders.json")
MAX_ITEMS = 100
MIN_INTERVAL = 60
MAX_INTERVAL = 365 * 24 * 3600
MAX_MESSAGE = 300
DELIVERY_RETRY_SECONDS = 5.0
DELIVERY_PAUSE_SECONDS = 60.0


class ReminderAmbiguous(ValueError):
    """A singular voice cancellation matched more than one reminder."""


def _strict_reminder_document(raw):
    """Detect legacy load losses/ambiguous data before a new UI mutation."""
    if isinstance(raw,dict):
        if not set(raw).issubset({"schema_version","reminders"}) or "reminders" not in raw:
            raise ValueError("unknown reminder document")
        version=raw.get("schema_version",1)
        if type(version) is not int or version!=1:raise ValueError("unknown reminder schema")
        raw=raw["reminders"]
    if not isinstance(raw,list) or len(raw)>MAX_ITEMS:raise ValueError("invalid reminder list")
    keys={"id","message","interval_seconds","next_at","enabled","created_at"}
    seen=set()
    for row in raw:
        if not isinstance(row,dict) or set(row)!=keys:raise ValueError("incomplete/unknown reminder row")
        key=row["id"]
        if not isinstance(key,str) or not key.strip() or key!=key.strip() or len(key)>16 or key.casefold() in seen:
            raise ValueError("invalid/duplicate reminder id")
        seen.add(key.casefold())
        message=row["message"]
        if (not isinstance(message,str) or not message or len(message)>MAX_MESSAGE
                or message!=" ".join(message.split()).strip()):
            raise ValueError("invalid/normalized reminder message")
        interval=row["interval_seconds"]
        if type(interval) is not int or not MIN_INTERVAL<=interval<=MAX_INTERVAL:
            raise ValueError("invalid reminder interval")
        for field in ("next_at","created_at"):
            value=row[field]
            if type(value) not in (int,float) or not math.isfinite(value) or value<=0:
                raise ValueError("invalid reminder timestamp")
        if type(row["enabled"]) is not bool:raise ValueError("invalid reminder enabled flag")
    return raw


class ReminderManager:
    def __init__(self, path: Path | None = None, on_fire: Callable[[str], None] | None = None,
                 *, start_worker: bool = True, clock: Callable[[], float] = time.time):
        self.path = Path(path or FILE)
        self.on_fire = on_fire or (lambda _message: None)
        self.clock = clock
        self._condition = threading.Condition()
        self._storage = ScheduleStorage(self.path,256_000)
        self._startup_deferred = False
        self._items = self._load()
        self._closed = False
        self._thread = None
        if start_worker:
            self._thread = threading.Thread(target=self._run, name="JARVIS-recurring-reminders", daemon=True)
            self._thread.start()

    def _load(self):
        source=self._storage.load_bytes()
        if source is None:return []
        try:
            _strict_reminder_document(strict_json(source))
        except (ValueError,TypeError,OverflowError,UnicodeError,RecursionError):
            self._storage.mark_issue("\u0424\u0430\u0439\u043b \u043d\u0430\u043f\u043e\u043c\u0438\u043d\u0430\u043d\u0438\u0439 \u043f\u043e\u0432\u0440\u0435\u0436\u0434\u0451\u043d \u0438\u043b\u0438 \u0441\u043e\u0434\u0435\u0440\u0436\u0438\u0442 \u043d\u0435\u0434\u043e\u043f\u0443\u0441\u0442\u0438\u043c\u044b\u0435 \u0437\u0430\u043f\u0438\u0441\u0438.")
        try:
            raw=json.loads(source.decode("utf-8"))
            if isinstance(raw,dict):raw=raw.get("reminders",[])
            if not isinstance(raw,list):return []
        except (UnicodeError,json.JSONDecodeError,RecursionError):
            return []
        result = []
        now = self.clock()
        for item in raw[:MAX_ITEMS]:
            if not isinstance(item, dict):
                continue
            message = " ".join(str(item.get("message", "")).split()).strip()[:MAX_MESSAGE]
            try:
                interval = int(item.get("interval_seconds", 0))
                next_at = float(item.get("next_at", 0))
                created_at = float(item.get("created_at", now))
            except (TypeError, ValueError, OverflowError):
                continue
            if (not message or not MIN_INTERVAL <= interval <= MAX_INTERVAL or next_at <= 0
                    or not math.isfinite(next_at) or not math.isfinite(created_at)):
                continue
            if next_at < now - interval:
                next_at = now + min(interval, 300)
                if item.get("enabled",True) and not self._storage.issue:
                    self._startup_deferred = True
            result.append({"id": str(item.get("id", uuid.uuid4().hex[:8]))[:16],
                           "message": message, "interval_seconds": interval, "next_at": next_at,
                           "enabled": bool(item.get("enabled", True)), "created_at": created_at})
        return result

    def _save_locked(self, *, strict=False):
        payload = json.dumps({"schema_version": 1, "reminders": self._items}, ensure_ascii=False, indent=2)
        self._storage.commit(payload.encode("utf-8"),strict=strict)
        self._startup_deferred = False

    @staticmethod
    def _validate_ui_input(message, interval_seconds):
        if not isinstance(message,str) or not message or len(message)>MAX_MESSAGE:
            raise ValueError("\u0422\u0435\u043a\u0441\u0442 \u043d\u0430\u043f\u043e\u043c\u0438\u043d\u0430\u043d\u0438\u044f \u0434\u043e\u043b\u0436\u0435\u043d \u0441\u043e\u0434\u0435\u0440\u0436\u0430\u0442\u044c \u043e\u0442 1 \u0434\u043e 300 \u0441\u0438\u043c\u0432\u043e\u043b\u043e\u0432.")
        if message!=" ".join(message.split()) or any(ord(c)<32 or 127<=ord(c)<160 for c in message):
            raise ValueError("\u0422\u0435\u043a\u0441\u0442 \u0441\u043e\u0434\u0435\u0440\u0436\u0438\u0442 \u043d\u0435\u0434\u043e\u043f\u0443\u0441\u0442\u0438\u043c\u044b\u0435 \u043f\u0440\u043e\u0431\u0435\u043b\u044b \u0438\u043b\u0438 \u0443\u043f\u0440\u0430\u0432\u043b\u044f\u044e\u0449\u0438\u0435 \u0441\u0438\u043c\u0432\u043e\u043b\u044b.")
        if type(interval_seconds) is not int or not MIN_INTERVAL<=interval_seconds<=MAX_INTERVAL:
            raise ValueError("\u0418\u043d\u0442\u0435\u0440\u0432\u0430\u043b \u0434\u043e\u043b\u0436\u0435\u043d \u0431\u044b\u0442\u044c \u043e\u0442 1 \u043c\u0438\u043d\u0443\u0442\u044b \u0434\u043e 365 \u0434\u043d\u0435\u0439.")
        return message,interval_seconds

    def add_for_ui(self, message: str, interval_seconds: int, expected_rows: list[dict]) -> dict:
        """Commit one confirmed recurring reminder, then publish the new state."""
        message,interval=self._validate_ui_input(message,interval_seconds)
        if not isinstance(expected_rows,list) or any(not isinstance(row,dict) for row in expected_rows):
            raise ValueError("\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u043f\u043e\u043b\u0443\u0447\u0438\u0442\u044c \u0430\u043a\u0442\u0443\u0430\u043b\u044c\u043d\u044b\u0439 \u0441\u043f\u0438\u0441\u043e\u043a \u043d\u0430\u043f\u043e\u043c\u0438\u043d\u0430\u043d\u0438\u0439.")
        with self._condition:
            if self._closed:raise ScheduleStorageConflict("\u041f\u043b\u0430\u043d\u0438\u0440\u043e\u0432\u0449\u0438\u043a \u043d\u0430\u043f\u043e\u043c\u0438\u043d\u0430\u043d\u0438\u0439 \u043e\u0441\u0442\u0430\u043d\u043e\u0432\u043b\u0435\u043d.")
            self._storage.require_current()
            if [dict(item) for item in self._items if item.get("enabled")]!=expected_rows:
                raise ScheduleStorageConflict("\u0421\u043f\u0438\u0441\u043e\u043a \u043d\u0430\u043f\u043e\u043c\u0438\u043d\u0430\u043d\u0438\u0439 \u0438\u0437\u043c\u0435\u043d\u0438\u043b\u0441\u044f. \u041e\u0431\u043d\u043e\u0432\u0438\u0442\u0435 \u0435\u0433\u043e \u0438 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0434\u0438\u0442\u0435 \u0441\u043d\u043e\u0432\u0430.")
            if len(self._items)>=MAX_ITEMS:raise ValueError("\u0414\u043e\u0441\u0442\u0438\u0433\u043d\u0443\u0442 \u043b\u0438\u043c\u0438\u0442 \u0432 100 \u043d\u0430\u043f\u043e\u043c\u0438\u043d\u0430\u043d\u0438\u0439.")
            used={item["id"].casefold() for item in self._items}
            identifier=None
            for _ in range(16):
                candidate=uuid.uuid4().hex[:8]
                if candidate.casefold() not in used:
                    identifier=candidate;break
            if identifier is None:raise OSError("\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0441\u043e\u0437\u0434\u0430\u0442\u044c \u0443\u043d\u0438\u043a\u0430\u043b\u044c\u043d\u044b\u0439 ID \u043d\u0430\u043f\u043e\u043c\u0438\u043d\u0430\u043d\u0438\u044f.")
            now=self.clock()
            if type(now) not in (float,int) or not math.isfinite(now) or now<=0 or not math.isfinite(now+interval):
                raise ValueError("\u041d\u0435\u0434\u043e\u043f\u0443\u0441\u0442\u0438\u043c\u043e\u0435 \u0432\u0440\u0435\u043c\u044f \u043f\u043b\u0430\u043d\u0438\u0440\u043e\u0432\u0449\u0438\u043a\u0430.")
            item={"id":identifier,"message":message,"interval_seconds":interval,
                  "next_at":now+interval,"enabled":True,"created_at":now}
            candidate=self._items+[item]
            _strict_reminder_document(candidate)
            payload=json.dumps({"schema_version":1,"reminders":candidate},ensure_ascii=False,indent=2)
            self._storage.commit(payload.encode("utf-8"),strict=True)
            self._items=candidate
            self._startup_deferred=False
            self._condition.notify_all()
            return dict(item)

    def _require_legacy_mutation_locked(self):
        if self._closed:raise ScheduleStorageConflict("Планировщик напоминаний остановлен.")
        self._storage.require_current()

    def _commit_legacy_mutation_locked(self,candidate):
        # Voice mutations share the strict disk policy with the UI and due
        # claims. Do not alter live rows before durable persistence succeeds.
        _strict_reminder_document(candidate)
        payload=json.dumps({"schema_version":1,"reminders":candidate},ensure_ascii=False,indent=2).encode("utf-8")
        self._storage.commit(payload,strict=True)
        self._items=candidate
        self._startup_deferred=False
        self._condition.notify_all()

    def add(self, message: str, interval_seconds: int) -> dict:
        message = " ".join(str(message).split()).strip()[:MAX_MESSAGE]
        interval = int(interval_seconds)
        if not message:
            raise ValueError("Текст напоминания не может быть пустым")
        if not MIN_INTERVAL <= interval <= MAX_INTERVAL:
            raise ValueError("Интервал должен быть от 1 минуты до 365 дней")
        with self._condition:
            self._require_legacy_mutation_locked()
            if len(self._items) >= MAX_ITEMS:
                raise ValueError(f"Достигнут лимит в {MAX_ITEMS} повторяющихся напоминаний")
            used={row["id"].casefold() for row in self._items}
            for _ in range(16):
                identifier=uuid.uuid4().hex[:8]
                if identifier.casefold() not in used:break
            else:raise OSError("Не удалось создать уникальный ID напоминания.")
            now=self.clock()
            item={"id":identifier,"message":message,
                  "interval_seconds":interval,"next_at":now+interval,
                  "enabled":True,"created_at":now}
            self._commit_legacy_mutation_locked(self._items+[item])
            return dict(item)

    def list(self) -> list[dict]:
        with self._condition:
            return [dict(item) for item in self._items if item.get("enabled")]

    def list_for_ui(self) -> list[dict]:
        """Strict local view; never claim an empty list after a damaged load."""
        with self._condition:
            if self._closed:raise OSError("Reminder manager is closed")
            self._storage.require_current()
            return [dict(item) for item in self._items if item.get("enabled")]

    def cancel(self, identifier_or_text: str) -> bool:
        needle = " ".join(str(identifier_or_text).split()).casefold()
        if not needle:return False
        with self._condition:
            self._require_legacy_mutation_locked()
            # Singular cancellation must not remove multiple alarms merely
            # because their messages contain the same word. Prefer exact ID,
            # then exact text, then a unique partial match. Bulk cancellation
            # remains available only via the explicit cancel-all operation.
            matches=[item for item in self._items if item["id"].casefold()==needle]
            if not matches:
                matches=[item for item in self._items if item["message"].casefold()==needle]
            if not matches:
                matches=[item for item in self._items if needle in item["message"].casefold()]
            if not matches:return False
            if len(matches)!=1:raise ReminderAmbiguous("Ambiguous reminder cancellation")
            selected=matches[0]
            self._commit_legacy_mutation_locked([item for item in self._items if item is not selected])
            return True

    def cancel_exact(self, identifier: str, expected: dict) -> bool:
        """Cancel one displayed reminder by exact ID + current snapshot.

        Unlike legacy text search, never match substrings or multiple IDs.
        False means stale/missing/ambiguous; on save failure restore memory.
        """
        if not isinstance(identifier,str) or not identifier or not isinstance(expected,dict):
            return False
        with self._condition:
            matches=[i for i,item in enumerate(self._items) if item["id"]==identifier]
            if len(matches)!=1:return False
            index=matches[0]
            current=self._items[index]
            if not current.get("enabled") or dict(current)!=expected:return False
            if self._closed:return False
            self._storage.require_current()
            old=self._items
            self._items=old[:index]+old[index+1:]
            try:self._save_locked(strict=True)
            except Exception:
                self._items=old
                raise
            self._condition.notify_all()
            return True

    def cancel_all(self) -> int:
        with self._condition:
            self._require_legacy_mutation_locked()
            count = len(self._items)
            self._commit_legacy_mutation_locked([])
            return count

    def _claim_due_locked(self, now):
        """Commit a due occurrence before publishing or delivering it.

        The manager lock is held by the caller. A successful local commit
        advances from now; a failed commit leaves both memory and delivery
        unchanged. A process crash after commit and before callback can lose
        one occurrence: this deliberately prefers at-most-once over repeats.
        """
        if type(now) not in (int, float) or not math.isfinite(now) or now <= 0:
            return [], DELIVERY_PAUSE_SECONDS
        due = [item for item in self._items
               if item.get("enabled") and item["next_at"] <= now]
        if not due:
            return [], None
        if self._storage.issue:
            return [], DELIVERY_PAUSE_SECONDS
        try:
            advances = {item["id"]: now + item["interval_seconds"] for item in due}
            if any(not math.isfinite(value) or value <= now for value in advances.values()):
                return [], DELIVERY_PAUSE_SECONDS
            candidate = [dict(item, next_at=advances[item["id"]])
                         if item["id"] in advances else dict(item)
                         for item in self._items]
            _strict_reminder_document(candidate)
            payload = json.dumps({"schema_version": 1, "reminders": candidate},
                                 ensure_ascii=False, indent=2).encode("utf-8")
        except (ValueError, TypeError, OverflowError, UnicodeError, KeyError):
            self._storage.mark_issue("Invalid reminder delivery state; restart after repair.")
            return [], DELIVERY_PAUSE_SECONDS
        try:
            self._storage.commit(payload, strict=True)
        except ScheduleStorageConflict:
            # Storage conflicts are sticky. Never overwrite an externally
            # changed/damaged schedule or deliver an occurrence from it.
            return [], DELIVERY_PAUSE_SECONDS
        except OSError:
            # A transient write failure can be retried. The due rows and
            # expected bytes have not changed, so no duplicate is delivered.
            return [], DELIVERY_RETRY_SECONDS
        self._items = candidate
        self._startup_deferred = False
        return [(item["id"], item["message"]) for item in due], None

    def _persist_startup_deferral_locked(self):
        # Read-only construction keeps the existing deferred view. Only the
        # actual scheduler (or a separately confirmed mutation) commits it.
        # Once durable, a restart cannot move the same overdue deadline again.
        if not self._startup_deferred:return None
        try:self._save_locked(strict=True)
        except ScheduleStorageConflict:return DELIVERY_PAUSE_SECONDS
        except OSError:return DELIVERY_RETRY_SECONDS
        return None

    def _run(self):
        retry_at = 0.0
        while True:
            with self._condition:
                if self._closed:
                    return
                # A spurious wake/notify cannot turn a failed save into a
                # tight retry loop; the monotonic deadline survives clock edits.
                remaining = retry_at - time.monotonic()
                if remaining > 0:
                    self._condition.wait(timeout=min(DELIVERY_PAUSE_SECONDS, remaining))
                    continue
                now = self.clock()
                delay = self._persist_startup_deferral_locked()
                due = []
                if delay is None:due, delay = self._claim_due_locked(now)
                if delay is not None:
                    retry_at = time.monotonic() + delay
                    self._condition.wait(timeout=delay)
                    continue
                retry_at = 0.0
                if not due:
                    next_at = min((item["next_at"] for item in self._items if item.get("enabled")), default=None)
                    timeout = 60.0 if next_at is None else max(0.1, min(60.0, next_at - now))
                    self._condition.wait(timeout=timeout)
                    continue
                identifiers={identifier for identifier,_ in due}
                # Capture the actual committed row object and immutable data
                # while holding the manager lock. Reusing a canceled ID (even
                # with identical values) is not the same claimed occurrence.
                claims={item["id"]:(item,dict(item)) for item in self._items
                        if item["id"] in identifiers and item.get("enabled")}
            for identifier, message in due:
                # A cancellation that happened after claim but before this
                # check suppresses delivery. Do not hold the scheduler lock
                # across an arbitrary callback; a callback already started
                # cannot be undone by cancellation.
                with self._condition:
                    if self._closed:
                        return
                    claim=claims.get(identifier)
                    if (claim is None or claim[1]["message"]!=message
                            or not any(item is claim[0] and item==claim[1] for item in self._items)):
                        continue
                    # External file replacement after the durable claim must
                    # not deliver a stale occurrence. This is the immediate
                    # in-process admission boundary; a started callback cannot
                    # be undone by later cancellation.
                    try:self._storage.require_current()
                    except OSError:continue
                try:
                    self.on_fire(message)
                except Exception:
                    pass

    def close(self):
        with self._condition:
            self._closed = True
            self._condition.notify_all()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)


_singleton = None
_singleton_lock = threading.Lock()


def _default_fire(message: str):
    from . import voice
    voice.speak("Повторяющееся напоминание. " + message)


def manager() -> ReminderManager:
    global _singleton
    with _singleton_lock:
        if _singleton is None or _singleton._closed:
            _singleton = ReminderManager(on_fire=_default_fire)
        return _singleton

def existing_manager() -> ReminderManager | None:
    """Return an existing live manager for UI inspection; never create a worker."""
    with _singleton_lock:
        return _singleton if _singleton is not None and not _singleton._closed else None


def add_for_ui(message: str, interval_seconds: int, expected_rows: list[dict]) -> dict:
    """Explicit UI Add only. First creation starts an empty worker safely.

    A missing manager with a pre-existing file is unavailable, not an empty
    schedule. Never activate latent jobs from this path.
    """
    global _singleton
    ReminderManager._validate_ui_input(message,interval_seconds)
    with _singleton_lock:
        if _singleton is not None and not _singleton._closed:
            return _singleton.add_for_ui(message,interval_seconds,expected_rows)
        if not isinstance(expected_rows,list) or expected_rows:
            raise ScheduleStorageConflict("\u0421\u043f\u0438\u0441\u043e\u043a \u043d\u0430\u043f\u043e\u043c\u0438\u043d\u0430\u043d\u0438\u0439 \u0438\u0437\u043c\u0435\u043d\u0438\u043b\u0441\u044f. \u041e\u0431\u043d\u043e\u0432\u0438\u0442\u0435 \u0435\u0433\u043e \u0438 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0434\u0438\u0442\u0435 \u0441\u043d\u043e\u0432\u0430.")
        fresh=ReminderManager(path=FILE,on_fire=_default_fire,start_worker=False)
        try:
            with fresh._condition:
                fresh._storage.require_current()
                if fresh._storage.expected is not None or fresh._items:
                    raise ScheduleStorageConflict("\u0424\u0430\u0439\u043b \u043d\u0430\u043f\u043e\u043c\u0438\u043d\u0430\u043d\u0438\u0439 \u0441\u0443\u0449\u0435\u0441\u0442\u0432\u0443\u0435\u0442, \u043d\u043e \u043f\u043b\u0430\u043d\u0438\u0440\u043e\u0432\u0449\u0438\u043a \u043d\u0435 \u0437\u0430\u043f\u0443\u0449\u0435\u043d.")
                # Empty worker cannot fire. Start it before persistence so a failed
                # Thread.start never leaves a saved but unscheduled new reminder.
                worker=threading.Thread(target=fresh._run,name="JARVIS-recurring-reminders",daemon=True)
                worker.start()
                fresh._thread=worker
                item=fresh.add_for_ui(message,interval_seconds,expected_rows)
            _singleton=fresh
            return item
        except Exception:
            fresh.close()
            raise
