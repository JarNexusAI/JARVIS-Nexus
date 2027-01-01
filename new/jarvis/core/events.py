"""In-process event bus. Subscriber failures never break publishers."""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime, timezone
import threading
import uuid
from typing import Any, Callable


@dataclass(frozen=True)
class Event:
    name: str
    payload: dict[str, Any] = field(default_factory=dict)
    event_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    occurred_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    correlation_id: str | None = None


class EventBus:
    def __init__(self):
        self._subscribers: dict[str, dict[str, Callable[[Event], None]]] = {}
        self._lock = threading.RLock()

    def subscribe(self, name: str, callback: Callable[[Event], None]) -> Callable[[], None]:
        if not name or not callable(callback):
            raise ValueError("Нужны имя события и функция-подписчик")
        token = uuid.uuid4().hex
        with self._lock:
            self._subscribers.setdefault(name, {})[token] = callback
        def unsubscribe() -> None:
            with self._lock:
                bucket = self._subscribers.get(name, {})
                bucket.pop(token, None)
                if not bucket:
                    self._subscribers.pop(name, None)
        return unsubscribe

    def publish(self, event: Event) -> list[Exception]:
        with self._lock:
            callbacks = tuple(self._subscribers.get(event.name, {}).values()) + tuple(self._subscribers.get("*", {}).values())
        errors = []
        for callback in callbacks:
            try:
                callback(event)
            except Exception as exc:  # event consumers are isolated from one another
                errors.append(exc)
        return errors
