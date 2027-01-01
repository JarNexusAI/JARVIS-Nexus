"""Typed, explicit registry of executable actions; no dynamic code evaluation."""
from __future__ import annotations
from dataclasses import dataclass, field
import re
import threading
from typing import Any, Callable, Mapping

_ID = re.compile(r"^[a-z][a-z0-9_.-]{1,95}$")
_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "object": dict, "array": list}


@dataclass(frozen=True)
class ParameterSpec:
    type: str = "string"
    required: bool = True
    description: str = ""
    enum: tuple[Any, ...] = ()

    def validate(self, name: str, value: Any) -> None:
        expected = _TYPES.get(self.type)
        if expected is None:
            raise ValueError(f"Неизвестный тип параметра {name}: {self.type}")
        if self.type == "number" and isinstance(value, bool):
            raise ValueError(f"Параметр {name} должен быть числом")
        if not isinstance(value, expected) or (self.type == "integer" and isinstance(value, bool)):
            raise ValueError(f"Параметр {name} должен иметь тип {self.type}")
        if self.enum and value not in self.enum:
            raise ValueError(f"Недопустимое значение параметра {name}")


@dataclass(frozen=True)
class ActionDefinition:
    id: str
    title: str
    handler: Callable[..., Any] = field(compare=False, repr=False)
    parameters: Mapping[str, ParameterSpec] = field(default_factory=dict)
    permissions: tuple[str, ...] = ()
    risk: str = "low"
    timeout_seconds: float = 30.0
    supports_cancel: bool = False
    description: str = ""
    source: str = "builtin"

    def __post_init__(self):
        if not _ID.fullmatch(self.id):
            raise ValueError("Некорректный идентификатор действия")
        if not self.title.strip():
            raise ValueError("У действия должно быть название")
        if self.risk not in {"low", "medium", "high", "critical"}:
            raise ValueError("Неизвестный уровень риска")
        if not (0 < float(self.timeout_seconds) <= 3600):
            raise ValueError("Тайм-аут должен быть в диапазоне 0..3600 секунд")

    def validate_arguments(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(arguments, Mapping):
            raise ValueError("Аргументы действия должны быть объектом")
        unknown = set(arguments) - set(self.parameters)
        if unknown:
            raise ValueError("Неизвестные параметры: " + ", ".join(sorted(map(str, unknown))))
        clean = dict(arguments)
        for name, spec in self.parameters.items():
            if name not in clean:
                if spec.required:
                    raise ValueError(f"Не задан обязательный параметр: {name}")
                continue
            spec.validate(name, clean[name])
        return clean


class ActionRegistry:
    def __init__(self):
        self._items: dict[str, ActionDefinition] = {}
        self._lock = threading.RLock()

    def register(self, definition: ActionDefinition, *, replace: bool = False) -> None:
        with self._lock:
            if definition.id in self._items and not replace:
                raise ValueError(f"Действие уже зарегистрировано: {definition.id}")
            self._items[definition.id] = definition

    def unregister(self, action_id: str) -> bool:
        with self._lock:
            return self._items.pop(action_id, None) is not None

    def get(self, action_id: str) -> ActionDefinition:
        with self._lock:
            try:
                return self._items[action_id]
            except KeyError as exc:
                raise KeyError(f"Неизвестное действие: {action_id}") from exc

    def list(self, *, category: str | None = None) -> tuple[ActionDefinition, ...]:
        with self._lock:
            items = tuple(self._items.values())
        return tuple(sorted(items, key=lambda item: (item.title.casefold(), item.id)))

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)
