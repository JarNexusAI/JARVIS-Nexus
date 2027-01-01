"""Small explicit service container; dependencies are wired at application startup."""
from __future__ import annotations
import threading
from typing import Any


class ServiceContainer:
    def __init__(self):
        self._services: dict[str, Any] = {}
        self._sealed = False
        self._lock = threading.RLock()

    def register(self, name: str, service: Any, *, replace: bool = False) -> None:
        if not name or service is None:
            raise ValueError("Имя и экземпляр сервиса обязательны")
        with self._lock:
            if self._sealed:
                raise RuntimeError("Контейнер зависимостей уже зафиксирован")
            if name in self._services and not replace:
                raise ValueError(f"Сервис уже зарегистрирован: {name}")
            self._services[name] = service

    def get(self, name: str) -> Any:
        with self._lock:
            try:
                return self._services[name]
            except KeyError as exc:
                raise KeyError(f"Сервис не зарегистрирован: {name}") from exc

    def seal(self) -> None:
        with self._lock:
            self._sealed = True

    def names(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._services))
