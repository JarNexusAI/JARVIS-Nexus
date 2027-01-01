"""Temporary Windows toast-notification quiet mode with automatic restoration."""
from __future__ import annotations

import json
import hashlib
import hmac
import math
import os
import threading
import time
from pathlib import Path

from .paths import data_path
from .schedule_storage import ScheduleStorage, strict_json

STATE_FILE = data_path("notifications_state.json")
REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\PushNotifications"
VALUE_NAME = "ToastEnabled"


def _read_value():
    if os.name != "nt":
        raise RuntimeError("Управление системными уведомлениями доступно только в Windows.")
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH, 0, winreg.KEY_READ) as key:
            value, kind = winreg.QueryValueEx(key, VALUE_NAME)
            return True, value, kind
    except FileNotFoundError:
        return False, 1, 4  # DWORD default: enabled


def _write_value(exists: bool, value: int, kind: int = 4):
    if os.name != "nt":
        raise RuntimeError("Управление системными уведомлениями доступно только в Windows.")
    import winreg
    if exists:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, VALUE_NAME, 0, kind, int(value))
    else:
        # Restoring absence must never create an empty key.
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, VALUE_NAME)
        except FileNotFoundError:
            pass


# Only the documented DWORD values are safe to claim/restore. An unsupported
# type is never converted to a DWORD, and absence is distinct from enabled.
_APPLIED = (True, 0, 4)
_DEFAULT = (False, 1, 4)
_MAX_SECONDS = 7 * 24 * 3600
UI_DURATIONS = (900, 1800, 3600, 7200)
_KEYS = {"active", "previous_exists", "previous_value", "previous_kind", "restore_at"}
_CONFLICT = "\u041d\u0430\u0441\u0442\u0440\u043e\u0439\u043a\u0430 Windows \u0438\u0437\u043c\u0435\u043d\u0435\u043d\u0430 \u0432\u043d\u0435 JARVIS. \u0415\u0451 \u043d\u0435 \u0442\u0440\u043e\u0433\u0430\u044e."
_FAILED = "\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0431\u0435\u0437\u043e\u043f\u0430\u0441\u043d\u043e \u0443\u043f\u0440\u0430\u0432\u043b\u044f\u0442\u044c \u0442\u0438\u0445\u0438\u043c \u0440\u0435\u0436\u0438\u043c\u043e\u043c."
_CORRUPT = "\u0416\u0443\u0440\u043d\u0430\u043b \u0442\u0438\u0445\u043e\u0433\u043e \u0440\u0435\u0436\u0438\u043c\u0430 \u043f\u043e\u0432\u0440\u0435\u0436\u0434\u0451\u043d. \u041d\u0430\u0441\u0442\u0440\u043e\u0439\u043a\u0438 Windows \u043d\u0435 \u0442\u0440\u043e\u0433\u0430\u044e."

_UI_NOT_READY = "\u0421\u0435\u0440\u0432\u0438\u0441 \u0443\u0432\u0435\u0434\u043e\u043c\u043b\u0435\u043d\u0438\u0439 \u0435\u0449\u0451 \u043d\u0435 \u0433\u043e\u0442\u043e\u0432. \u041e\u0431\u043d\u043e\u0432\u0438\u0442\u0435 \u043f\u043e\u0437\u0436\u0435."
_UI_STALE = "\u0421\u043e\u0441\u0442\u043e\u044f\u043d\u0438\u0435 \u0438\u0437\u043c\u0435\u043d\u0438\u043b\u043e\u0441\u044c. \u041e\u0431\u043d\u043e\u0432\u0438\u0442\u0435 \u0438 \u043f\u043e\u0432\u0442\u043e\u0440\u0438\u0442\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0438\u0435."
_UI_IDLE = "\u0422\u0438\u0445\u0438\u0439 \u0440\u0435\u0436\u0438\u043c JARVIS \u043d\u0435 \u0430\u043a\u0442\u0438\u0432\u0435\u043d."
_UI_ACTIVE = "\u0422\u0438\u0445\u0438\u0439 \u0440\u0435\u0436\u0438\u043c JARVIS \u0430\u043a\u0442\u0438\u0432\u0435\u043d."
_UI_MANAGED_ELSEWHERE = "\u041d\u0430\u0441\u0442\u0440\u043e\u0439\u043a\u0430 Windows \u043d\u0435 \u0443\u043f\u0440\u0430\u0432\u043b\u044f\u0435\u0442\u0441\u044f JARVIS."


def _unavailable_ui(initialized, message):
    return {"initialized":initialized, "available":False, "active":False,
            "remaining_seconds":0, "can_disable":False, "can_restore":False,
            "token":None, "message":message}


def _valid_registry(value):
    return (type(value) is tuple and len(value) == 3 and type(value[0]) is bool
            and type(value[1]) is int and type(value[2]) is int and value[2] == 4
            and (value[1] in (0, 1) if value[0] else value == _DEFAULT))


def _is_applied(value):
    return _valid_registry(value) and value == _APPLIED


def _previous(state):
    return state["previous_exists"], state["previous_value"], state["previous_kind"]


def _validate_state(state, now):
    if type(state) is not dict:
        raise ValueError("quiet mode journal must be an object")
    if not state:
        return {}
    # Accept only the exact legacy active format or schema 1. A partially
    # written, extra-field, duplicate-key or wrong-type document is not empty.
    keys = set(state)
    if keys not in (_KEYS, _KEYS | {"schema_version"}):
        raise ValueError("unexpected quiet mode journal fields")
    if "schema_version" in state and (type(state["schema_version"]) is not int
                                      or state["schema_version"] != 1):
        raise ValueError("unsupported quiet mode journal version")
    if state["active"] is not True or not _valid_registry(_previous(state)):
        raise ValueError("invalid previous registry value")
    until = state["restore_at"]
    if type(until) not in (int, float) or not math.isfinite(until) or until <= 0:
        raise ValueError("invalid restoration time")
    if until > now + _MAX_SECONDS + 60:
        raise ValueError("restoration time exceeds quiet mode limit")
    return dict(state)


class NotificationController:
    def __init__(self, path: Path | None = None, *, clock=time.time, auto_timer=True):
        self.path = Path(path or STATE_FILE)
        self.clock = clock
        self._lock = threading.RLock()
        self._timer = None
        self._generation = 0
        self._ui_secret = os.urandom(32)
        self._last_issue = ""
        self._storage = ScheduleStorage(self.path, 16_000)
        self._state = self._load()
        if auto_timer:
            # Startup should not prevent other optional services from loading.
            # Never fall back to a default registry value after a bad journal.
            try:
                self.restore_or_schedule()
            except Exception as exc:
                self._last_issue = str(exc)
                # A transient registry read failure on restart must not lose
                # a still-owned recovery operation or its deadline.
                if self._state and not self._storage.issue and self._timer is None:
                    try:
                        with self._lock:
                            self._schedule_locked(30)
                    except Exception:
                        pass

    def _load(self):
        raw = self._storage.load_bytes()
        if raw is None:
            return {}
        try:
            return _validate_state(strict_json(raw), self.clock())
        except (ValueError, UnicodeError, TypeError, OverflowError):
            self._storage.mark_issue(_CORRUPT)
            return {}

    def _save(self, state):
        payload = json.dumps(state, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8") + b"\n"
        self._storage.commit(payload, strict=True)
        self._state = dict(state)

    def _cancel_timer_locked(self):
        self._generation += 1
        old, self._timer = self._timer, None
        if old is not None and old is not threading.current_thread():
            old.cancel()

    def _schedule_locked(self, seconds: float):
        generation = self._generation + 1
        timer = threading.Timer(max(0.1, seconds), self._on_timer, args=(generation,))
        timer.daemon = True
        timer.name = "JARVIS-notifications-restore"
        # Start new timer before replacing the old one. A failed start must
        # never remove the timer which already owns an earlier deadline.
        timer.start()
        old, self._timer = self._timer, timer
        self._generation = generation
        if old is not None and old is not threading.current_thread():
            old.cancel()

    def _on_timer(self, generation):
        with self._lock:
            if generation != self._generation or not self._state:
                return
            self._timer = None
            self._generation += 1
            try:
                self._storage.require_current()
                remaining = self._state["restore_at"] - self.clock()
                if remaining > 0:
                    if not _is_applied(_read_value()):
                        self._retire_locked()
                        self._last_issue = _CONFLICT
                        return
                    self._schedule_locked(remaining)
                    self._last_issue = ""
                    return
                self._restore_locked()
            except Exception as exc:
                self._last_issue = str(exc)
                # Transient registry errors may resolve; retry only our exact
                # still-valid durable journal. A disk conflict stays blocked.
                if self._state and not self._storage.issue:
                    try:
                        self._schedule_locked(30)
                    except Exception:
                        pass

    def _retire_locked(self):
        self._save({})
        self._cancel_timer_locked()

    def _restore_locked(self, _expected_current=None):
        self._storage.require_current()
        if not self._state:
            return "\u0412\u0440\u0435\u043c\u0435\u043d\u043d\u043e\u0435 \u043e\u0442\u043a\u043b\u044e\u0447\u0435\u043d\u0438\u0435 JARVIS \u043d\u0435 \u0430\u043a\u0442\u0438\u0432\u043d\u043e; \u0442\u0435\u043a\u0443\u0449\u0435\u0435 \u0441\u043e\u0441\u0442\u043e\u044f\u043d\u0438\u0435 Windows \u043d\u0435 \u043c\u0435\u043d\u044f\u044e."
        previous = _previous(self._state)
        # Only restore if the exact JARVIS value is still in the registry.
        # A user change to exactly the same DWORD cannot be distinguished;
        # Windows has no compare-and-swap API for an individual registry value.
        current = _read_value()
        if _expected_current is not None and (not _valid_registry(current) or current != _expected_current):
            raise RuntimeError(_UI_STALE)
        if not _is_applied(current):
            self._retire_locked()
            self._last_issue = _CONFLICT
            return _CONFLICT
        if previous != _APPLIED:
            self._storage.require_current()
            # Final registry check occurs immediately before the single write.
            if not _is_applied(_read_value()):
                if _expected_current is not None:
                    raise RuntimeError(_UI_STALE)
                self._retire_locked()
                self._last_issue = _CONFLICT
                return _CONFLICT
            _write_value(*previous)
            # Do not report a successful restoration if it was not observed.
            confirmed = _read_value()
            if not _valid_registry(confirmed) or confirmed != previous:
                raise RuntimeError(_FAILED)
        self._retire_locked()
        self._last_issue = ""
        return "\u0412\u043e\u0441\u0441\u0442\u0430\u043d\u043e\u0432\u0438\u043b \u043f\u0440\u0435\u0436\u043d\u0435\u0435 \u0441\u043e\u0441\u0442\u043e\u044f\u043d\u0438\u0435 \u0441\u0438\u0441\u0442\u0435\u043c\u043d\u044b\u0445 \u0443\u0432\u0435\u0434\u043e\u043c\u043b\u0435\u043d\u0438\u0439."

    def disable_for(self, seconds: int) -> str:
        return self._disable_for(seconds)

    def _disable_for(self, seconds: int, _expected_current=None) -> str:
        seconds = max(60, min(int(seconds), _MAX_SECONDS))
        with self._lock:
            self._storage.require_current()
            current = _read_value()
            if _expected_current is not None and (not _valid_registry(current) or current != _expected_current):
                raise RuntimeError(_UI_STALE)
            if self._state:
                if not _is_applied(current):
                    self._retire_locked()
                    self._last_issue = _CONFLICT
                    return _CONFLICT
                # Extending an existing quiet period does not write the
                # registry again, and retains the original restore value.
                old_state = dict(self._state)
                state = dict(old_state, schema_version=1, restore_at=self.clock() + seconds)
                self._save(state)
                try:
                    self._schedule_locked(seconds)
                except Exception:
                    self._save(old_state)
                    raise
            else:
                if not _valid_registry(current):
                    raise RuntimeError(_FAILED)
                if current == _APPLIED:
                    return "\u0423\u0432\u0435\u0434\u043e\u043c\u043b\u0435\u043d\u0438\u044f Windows \u0443\u0436\u0435 \u043e\u0442\u043a\u043b\u044e\u0447\u0435\u043d\u044b. \u0418\u0445 \u043d\u0430\u0441\u0442\u0440\u043e\u0439\u043a\u0443 \u043d\u0435 \u043c\u0435\u043d\u044f\u044e."
                # Commit the previous value and deadline before any registry
                # mutation, so a process exit after the write is recoverable.
                state = {"schema_version": 1, "active": True,
                         "previous_exists": current[0], "previous_value": current[1],
                         "previous_kind": current[2], "restore_at": self.clock() + seconds}
                self._save(state)
                try:
                    self._schedule_locked(seconds)
                except Exception:
                    self._retire_locked()
                    raise
                self._storage.require_current()
                latest = _read_value()
                if not _valid_registry(latest) or latest != current:
                    self._retire_locked()
                    self._last_issue = _CONFLICT
                    return _CONFLICT
                try:
                    _write_value(*_APPLIED)
                except Exception:
                    # Keep ambiguous writes recoverable even after a failed
                    # return. If a fresh read proves no longer applied, retire
                    # the ownership rather than claim a future external change.
                    try:
                        if not _is_applied(_read_value()):
                            self._retire_locked()
                    except Exception:
                        pass
                    raise
                if not _is_applied(_read_value()):
                    self._retire_locked()
                    self._last_issue = _CONFLICT
                    raise RuntimeError(_FAILED)
            self._last_issue = ""
        return f"\u041e\u0442\u043a\u043b\u044e\u0447\u0438\u043b \u0441\u0438\u0441\u0442\u0435\u043c\u043d\u044b\u0435 \u0432\u0441\u043f\u043b\u044b\u0432\u0430\u044e\u0449\u0438\u0435 \u0443\u0432\u0435\u0434\u043e\u043c\u043b\u0435\u043d\u0438\u044f \u043d\u0430 {self._format(seconds)}. \u0417\u0430\u0442\u0435\u043c \u043e\u043d\u0438 \u0432\u043e\u0441\u0441\u0442\u0430\u043d\u043e\u0432\u044f\u0442\u0441\u044f \u0430\u0432\u0442\u043e\u043c\u0430\u0442\u0438\u0447\u0435\u0441\u043a\u0438."

    @staticmethod
    def _format(seconds: int) -> str:
        minutes = max(1, int(seconds) // 60)
        if minutes % 60 == 0:
            return f"{minutes // 60} \u0447"
        return f"{minutes} \u043c\u0438\u043d"

    def restore_or_schedule(self):
        with self._lock:
            self._storage.require_current()
            if not self._state:
                return
            if not _is_applied(_read_value()):
                self._retire_locked()
                self._last_issue = _CONFLICT
                return
            remaining = self._state["restore_at"] - self.clock()
            if remaining <= 0:
                self._restore_locked()
            else:
                try:
                    self._schedule_locked(remaining)
                except Exception:
                    # With no timer, safely restore now rather than leaving
                    # the user's notifications disabled for an unknown time.
                    self._restore_locked()
                    raise

    def enable(self) -> str:
        with self._lock:
            return self._restore_locked()

    def _snapshot_locked(self):
        # Exactly one verified journal read and a typed registry observation.
        # Read only: this never creates a singleton, saves a journal, or starts
        # a timer. The opaque token hides original registry details from the UI.
        self._storage.require_current()
        current = _read_value()
        if not _valid_registry(current):
            return _unavailable_ui(True, _UI_MANAGED_ELSEWHERE), None
        raw = self._storage.expected
        journal = hashlib.sha256(raw).hexdigest() if raw is not None else None
        token_data = json.dumps([journal, self._generation, current], separators=(",", ":")).encode("ascii")
        token = hmac.new(self._ui_secret, token_data, hashlib.sha256).hexdigest()
        active = bool(self._state) and _is_applied(current)
        can_disable = active or (not self._state and not _is_applied(current))
        remaining = max(0, int(self._state["restore_at"] - self.clock())) if active else 0
        if self._state and not active:
            message = _CONFLICT
        elif active:
            message = _FAILED if self._last_issue else _UI_ACTIVE
        else:
            message = _UI_IDLE if can_disable else _UI_MANAGED_ELSEWHERE
        return {"initialized":True, "available":True, "active":active,
                "remaining_seconds":remaining, "can_disable":can_disable,
                "can_restore":active, "token":token, "message":message}, current

    def snapshot_for_ui(self):
        with self._lock:
            try:
                return self._snapshot_locked()[0]
            except Exception:
                return _unavailable_ui(True, _FAILED)

    def _require_ui_exact(self, expected_token, action):
        snapshot, current = self._snapshot_locked()
        token = snapshot["token"]
        if (type(expected_token) is not str or len(expected_token) != 64
                or not expected_token.isascii() or token is None
                or not hmac.compare_digest(token, expected_token)
                or not snapshot[action]):
            raise RuntimeError(_UI_STALE)
        return current

    def disable_for_ui(self, seconds, expected_token):
        if type(seconds) is not int or seconds not in UI_DURATIONS:
            raise ValueError("Unsupported quiet-mode duration")
        with self._lock:
            current = self._require_ui_exact(expected_token, "can_disable")
            message = self._disable_for(seconds, _expected_current=current)
            snapshot = self.snapshot_for_ui()
            if not snapshot["available"]:
                message = message + " " + _FAILED
            elif not snapshot["active"]:
                message = _CONFLICT
            return {"snapshot":snapshot, "message":message}

    def restore_for_ui(self, expected_token):
        with self._lock:
            current = self._require_ui_exact(expected_token, "can_restore")
            message = self._restore_locked(_expected_current=current)
            snapshot = self.snapshot_for_ui()
            if not snapshot["available"]:
                message = message + " " + _FAILED
            elif snapshot["active"]:
                message = _FAILED
            return {"snapshot":snapshot, "message":message}

    def status(self) -> str:
        with self._lock:
            try:
                self._storage.require_current()
                if not self._state:
                    return self._last_issue or "\u0412\u0440\u0435\u043c\u0435\u043d\u043d\u043e\u0435 \u043e\u0442\u043a\u043b\u044e\u0447\u0435\u043d\u0438\u0435 \u0443\u0432\u0435\u0434\u043e\u043c\u043b\u0435\u043d\u0438\u0439 \u043d\u0435 \u0430\u043a\u0442\u0438\u0432\u043d\u043e."
                if not _is_applied(_read_value()):
                    return _CONFLICT
                remaining = max(0, int(self._state["restore_at"] - self.clock()))
                if self._last_issue:
                    return self._last_issue
                return "\u0423\u0432\u0435\u0434\u043e\u043c\u043b\u0435\u043d\u0438\u044f \u0432\u0440\u0435\u043c\u0435\u043d\u043d\u043e \u043e\u0442\u043a\u043b\u044e\u0447\u0435\u043d\u044b. \u0410\u0432\u0442\u043e\u043c\u0430\u0442\u0438\u0447\u0435\u0441\u043a\u043e\u0435 \u0432\u043e\u0441\u0441\u0442\u0430\u043d\u043e\u0432\u043b\u0435\u043d\u0438\u0435: " + self._format(remaining)
            except Exception as exc:
                return str(exc)


_singleton = None
_singleton_lock = threading.Lock()


def manager() -> NotificationController:
    global _singleton
    with _singleton_lock:
        if _singleton is None:
            _singleton = NotificationController()
        return _singleton


def snapshot_for_ui():
    # Settings may be constructed before main() has initialized the optional
    # service. Never invoke manager() here (it restores timers on construction).
    with _singleton_lock:
        service = _singleton
    return service.snapshot_for_ui() if service is not None else _unavailable_ui(False, _UI_NOT_READY)


def _initialized_for_ui():
    with _singleton_lock:
        service = _singleton
    if service is None:
        raise RuntimeError(_UI_NOT_READY)
    return service


def disable_for_ui(seconds, expected_token):
    return _initialized_for_ui().disable_for_ui(seconds, expected_token)


def restore_for_ui(expected_token):
    return _initialized_for_ui().restore_for_ui(expected_token)


def open_center() -> str:
    if os.name != "nt":
        raise RuntimeError("Центр уведомлений доступен только в Windows.")
    import pyautogui
    # Win+N opens Notifications on Windows 11; Win+A opens Action Center on Windows 10.
    import sys
    pyautogui.hotkey("win", "n" if sys.getwindowsversion().build >= 22000 else "a")
    return "Открыл центр уведомлений Windows. Содержимое можно посмотреть в его панели."
