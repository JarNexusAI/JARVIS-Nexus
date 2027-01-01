"""Stable, serializable result contract shared by JARVIS services."""
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ActionStatus(str, Enum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    NEEDS_APPROVAL = "needs_approval"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class ActionResult:
    status: ActionStatus
    action_id: str
    data: dict[str, Any] = field(default_factory=dict)
    error_code: str | None = None
    message: str = ""
    duration_ms: int = 0
    run_id: str | None = None

    @property
    def success(self) -> bool:
        return self.status is ActionStatus.SUCCEEDED

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value, "action_id": self.action_id,
            "data": self.data, "error_code": self.error_code,
            "message": self.message, "duration_ms": max(0, int(self.duration_ms)),
            "run_id": self.run_id,
        }
