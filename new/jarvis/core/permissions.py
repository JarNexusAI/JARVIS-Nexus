"""Permission checks with short-lived, one-use approvals bound to exact arguments."""
from __future__ import annotations
from dataclasses import dataclass
from enum import IntEnum
import hashlib
import json
import secrets
import threading
import time
from typing import Any, Iterable


class RiskLevel(IntEnum):
    LOW = 0
    MEDIUM = 1
    HIGH = 2
    CRITICAL = 3


@dataclass(frozen=True)
class ApprovalRequest:
    token: str
    action_id: str
    permissions: tuple[str, ...]
    expires_at: float


class PermissionManager:
    """No persistent blanket grants: approvals are scoped to action+args and expire."""
    def __init__(self, *, approval_ttl: float = 120.0):
        self.approval_ttl = max(5.0, min(float(approval_ttl), 900.0))
        self._approvals: dict[str, tuple[str, str, float]] = {}
        self._denied: set[str] = set()
        self._lock = threading.RLock()

    @staticmethod
    def _fingerprint(action_id: str, arguments: dict[str, Any]) -> str:
        encoded = json.dumps(arguments, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256((action_id + "\0" + encoded).encode("utf-8")).hexdigest()

    def request_approval(self, action_id: str, arguments: dict[str, Any], permissions: Iterable[str]) -> ApprovalRequest:
        token = secrets.token_urlsafe(24)
        expires = time.monotonic() + self.approval_ttl
        fingerprint = self._fingerprint(action_id, arguments)
        perms = tuple(sorted(set(str(p) for p in permissions)))
        with self._lock:
            self._approvals[token] = (action_id, fingerprint, expires)
        return ApprovalRequest(token, action_id, perms, expires)

    def authorize(self, action_id: str, arguments: dict[str, Any], *, risk: str = "low",
                  permissions: Iterable[str] = (), approval_token: str | None = None,
                  allow_low_risk: bool = True) -> bool:
        if risk not in {"low", "medium", "high", "critical"} or risk == "critical":
            return False
        perms = tuple(str(p) for p in permissions)
        if any(p in self._denied for p in perms):
            return False
        if risk == "low" and allow_low_risk and not perms:
            return True
        if not approval_token:
            return False
        fingerprint = self._fingerprint(action_id, arguments)
        with self._lock:
            record = self._approvals.pop(approval_token, None)  # single-use even on mismatch
        return bool(record and record[0] == action_id and record[1] == fingerprint and record[2] >= time.monotonic())

    def deny_permission(self, permission: str) -> None:
        with self._lock:
            self._denied.add(str(permission))

    def allow_permission(self, permission: str) -> None:
        with self._lock:
            self._denied.discard(str(permission))

    def revoke_all_pending(self) -> int:
        with self._lock:
            count = len(self._approvals)
            self._approvals.clear()
            return count
