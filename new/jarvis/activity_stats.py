"""Opt-in, local foreground-app duration counters. Disabled by default.

Only executable basenames and aggregate seconds per calendar date are retained.
No windows, text, paths, URLs or per-sample history are stored.
"""
from __future__ import annotations

import ctypes
import datetime as dt
import hashlib
import json
import os
import tempfile
import threading
import time
from copy import deepcopy
from ctypes import wintypes
from pathlib import Path

from .paths import data_path

FILE = data_path("activity_stats.json")
MAX_DAYS = 90
MAX_APPS = 200
MAX_BYTES = 1_000_000
SAMPLE_SECONDS = 10
IDLE_SECONDS = 300


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def _foreground_process_name() -> str | None:
    if os.name != "nt":
        return None
    import psutil
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return None
    try:
        name = psutil.Process(int(pid.value)).name()
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        return None
    if name.lower().startswith("jarvis") or name.lower() in {"python.exe", "pythonw.exe"}:
        return None
    return name[:80]


def _idle_seconds() -> float:
    if os.name != "nt":
        return 0
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
    user32.GetLastInputInfo.restype = wintypes.BOOL
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        return float('inf')
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    get_tick = kernel32.GetTickCount64
    get_tick.argtypes = []
    get_tick.restype = ctypes.c_ulonglong
    current = int(get_tick()) & 0xFFFFFFFF
    return float((current - int(info.dwTime)) & 0xFFFFFFFF) / 1000.0



def _default():
    return {"enabled": False, "days": {}}


def _app_name(name):
    # Process basename only, never a path, title or full command line.
    return (type(name) is str and 0 < len(name) <= 80
            and not any(ord(x) < 32 or 0xD800 <= ord(x) <= 0xDFFF or x in "/\\" for x in name))


def _strict_state(raw):
    if type(raw) is not dict or set(raw) != {"enabled", "days"}:
        raise ValueError("Invalid activity statistics")
    if type(raw["enabled"]) is not bool or type(raw["days"]) is not dict:
        raise ValueError("Invalid activity opt-in")
    days = {}
    for day, apps in raw["days"].items():
        if type(day) is not str or dt.date.fromisoformat(day).isoformat() != day:
            raise ValueError("Invalid statistics date")
        if type(apps) is not dict:
            raise ValueError("Invalid statistics counters")
        cleaned = {}
        for name, seconds in apps.items():
            if not _app_name(name) or type(seconds) is not int or not 0 <= seconds <= 86400:
                raise ValueError("Invalid statistics counter")
            # Legacy versions did not enforce the per-day app count on write.
            if len(cleaned) < MAX_APPS:
                cleaned[name] = seconds
        days[day] = cleaned
    return {"enabled": raw["enabled"], "days": dict(sorted(days.items())[-MAX_DAYS:])}


def _unique_pairs(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("Duplicate statistics key")
        obj[key] = value
    return obj


def _check_supported():
    if os.name != "nt":
        raise RuntimeError("\u0421\u0442\u0430\u0442\u0438\u0441\u0442\u0438\u043a\u0430 \u0434\u043e\u0441\u0442\u0443\u043f\u043d\u0430 \u0442\u043e\u043b\u044c\u043a\u043e \u0432 Windows.")
    import psutil  # noqa: F401


class ActivityStatsController:
    """Independent lifecycle, one consent token per worker, strict local storage."""

    def __init__(self, path: Path, *, probe=_foreground_process_name, idle=_idle_seconds,
                 support=_check_supported, sample_seconds=SAMPLE_SECONDS, clock=time.monotonic):
        self.path = Path(path)
        self._probe = probe
        self._idle = idle
        self._support = support
        self._sample_seconds = sample_seconds
        self._clock = clock
        self._lock = threading.RLock()
        self._state = _default()
        self._loaded = False
        self._storage_ok = False
        self._signature = None
        self._revision = 0
        self._worker = None
        self._stop = None

    def _link(self, path):
        # Refuse redirected files/directories, including Windows junctions.
        return path.is_symlink() or getattr(path, "is_junction", lambda: False)()

    def _check_path(self):
        for folder in self.path.parents:
            if self._link(folder):
                raise OSError("Redirected statistics directory")
        if self._link(self.path) or (self.path.exists() and not self.path.is_file()):
            raise OSError("Invalid statistics file")

    def _read(self):
        self._check_path()
        try:
            with self.path.open("rb") as stream:
                data = stream.read(MAX_BYTES + 1)
        except FileNotFoundError:
            return None
        if len(data) > MAX_BYTES:
            raise ValueError("Oversized statistics file")
        return data

    @staticmethod
    def _digest(data):
        return hashlib.sha256(data).digest() if data is not None else None

    def _load_locked(self):
        if self._loaded:
            return
        self._loaded = True
        try:
            data = self._read()
            state = _default() if data is None else _strict_state(
                json.loads(data.decode("utf8"), object_pairs_hook=_unique_pairs))
            self._state = state
            self._signature = self._digest(data)
            self._storage_ok = True
        except (OSError, ValueError, UnicodeError, TypeError):
            self._state = _default()
            self._storage_ok = False
        self._revision += 1

    def _save_locked(self, state):
        if not self._storage_ok:
            raise RuntimeError("\u0425\u0440\u0430\u043d\u0438\u043b\u0438\u0449\u0435 \u0441\u0442\u0430\u0442\u0438\u0441\u0442\u0438\u043a\u0438 \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u043d\u043e; \u0444\u0430\u0439\u043b \u043d\u0435 \u0438\u0437\u043c\u0435\u043d\u0435\u043d.")
        temp = None
        try:
            if self._digest(self._read()) != self._signature:
                raise OSError("Statistics file changed")
            encoded = json.dumps(state, ensure_ascii=False, separators=(",", ":")).encode("utf8")
            if len(encoded) > MAX_BYTES:
                raise ValueError("Statistics file too large")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._check_path()
            with tempfile.NamedTemporaryFile(dir=self.path.parent, prefix=self.path.name+".",
                                             suffix=".tmp", delete=False) as stream:
                temp = Path(stream.name)
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            # Check again after preparing the fully flushed replacement.
            if self._digest(self._read()) != self._signature:
                raise OSError("Statistics file changed")
            os.replace(temp, self.path)
            self._signature = self._digest(encoded)
        except (OSError, ValueError, UnicodeError, TypeError) as exc:
            self._storage_ok = False
            self._revision += 1
            raise RuntimeError("\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0431\u0435\u0437\u043e\u043f\u0430\u0441\u043d\u043e \u0441\u043e\u0445\u0440\u0430\u043d\u0438\u0442\u044c \u0441\u0442\u0430\u0442\u0438\u0441\u0442\u0438\u043a\u0443.") from exc
        finally:
            if temp is not None:
                try:
                    temp.unlink(missing_ok=True)
                except OSError:
                    pass

    def _disable_runtime_locked(self):
        # Prevent stale worker samples immediately, even if disk commit fails.
        if self._stop is not None:
            self._stop.set()
        if self._state["enabled"]:
            self._state = {**self._state, "enabled": False}
            self._revision += 1

    def _active_locked(self, token):
        return (self._state["enabled"] is True and self._storage_ok and
                token is self._stop and token is not None and not token.is_set())

    def _verify_consent_locked(self, token):
        if not self._active_locked(token):
            return False
        try:
            if self._digest(self._read()) == self._signature:
                return True
        except (OSError, ValueError, UnicodeError, TypeError):
            pass
        # A different process may have revoked consent. Do not collect any
        # further foreground names based on the stale in-memory permission.
        self._storage_ok = False
        self._revision += 1
        self._disable_runtime_locked()
        return False

    def _record(self, token, name, seconds, now=None):
        if not _app_name(name) or type(seconds) is not int or seconds <= 0:
            return
        with self._lock:
            if not self._active_locked(token):
                return
            day = (now or dt.datetime.now()).date().isoformat()
            proposed = deepcopy(self._state)
            per_app = proposed["days"].setdefault(day, {})
            if name not in per_app and len(per_app) >= MAX_APPS:
                return
            per_app[name] = min(86400, per_app.get(name, 0) + seconds)
            proposed["days"] = dict(sorted(proposed["days"].items())[-MAX_DAYS:])
            try:
                self._save_locked(proposed)
            except RuntimeError:
                self._disable_runtime_locked()
                return
            self._state = proposed

    def _run(self, token):
        last = self._clock()
        try:
            while not token.wait(self._sample_seconds):
                now = self._clock()
                elapsed = max(0, min(int(self._sample_seconds*2), int(now-last)))
                last = now
                # Stop is checked between calls. A call already started may
                # finish, but its result can never be recorded after stop.
                with self._lock:
                    if not self._verify_consent_locked(token):
                        break
                try:
                    if self._idle() >= IDLE_SECONDS:
                        continue
                    with self._lock:
                        if not self._verify_consent_locked(token):
                            break
                    name = self._probe()
                    if name and elapsed:
                        self._record(token, name, elapsed)
                except Exception:
                    # No foreground/process metadata in diagnostic output.
                    continue
        finally:
            with self._lock:
                if self._stop is token and self._worker is threading.current_thread():
                    self._worker = None
                    self._stop = None
                    self._revision += 1

    def _begin_locked(self):
        # A prior stopped thread may still be blocked in an OS call. Never
        # clear its token or start a second collector before it exits.
        if self._worker is not None:
            if self._active_locked(self._stop) and self._worker.is_alive():
                return False
            if self._worker.is_alive():
                raise RuntimeError("\u041f\u0440\u0435\u0434\u044b\u0434\u0443\u0449\u0438\u0439 \u0441\u0431\u043e\u0440 \u0435\u0449\u0435 \u043e\u0441\u0442\u0430\u043d\u0430\u0432\u043b\u0438\u0432\u0430\u0435\u0442\u0441\u044f; \u043f\u043e\u0432\u0442\u043e\u0440\u0438\u0442\u0435 \u043f\u043e\u0437\u0436\u0435.")
        self._support()
        token = threading.Event()
        worker = threading.Thread(target=self._run, args=(token,), name="JARVIS-activity-stats", daemon=True)
        proposed = {**self._state, "enabled": True}
        # Commit explicit opt-in before any probe. On restore this validates
        # the same persisted state against external changes before startup.
        self._save_locked(proposed)
        self._state = proposed
        self._stop, self._worker = token, worker
        self._revision += 1
        try:
            worker.start()
        except Exception:
            self._disable_runtime_locked()
            self._worker = self._stop = None
            self._save_locked(self._state)
            raise
        return True

    def initialize(self):
        with self._lock:
            self._load_locked()
            if self._state["enabled"] is True and self._storage_ok:
                try:
                    self._begin_locked()
                except Exception:
                    self._disable_runtime_locked()

    def _snapshot_locked(self):
        running = bool(self._active_locked(self._stop) and self._worker is not None and self._worker.is_alive())
        stopping = bool(self._worker is not None and self._worker.is_alive() and not running)
        return {"enabled": bool(self._state["enabled"]), "running": running, "stopping": stopping,
                "storage_ok": self._storage_ok, "loaded": self._loaded, "revision": self._revision}

    def status_for_ui(self):
        # No reads, writes, workers or OS calls from a UI refresh.
        with self._lock:
            return self._snapshot_locked()

    def _expect_locked(self, expected):
        actual = self._snapshot_locked()
        if (type(expected) is not dict or expected.keys() != actual.keys() or
                any(type(expected[k]) is not type(v) or expected[k] != v for k,v in actual.items())):
            raise RuntimeError("\u0421\u043e\u0441\u0442\u043e\u044f\u043d\u0438\u0435 \u0438\u0437\u043c\u0435\u043d\u0438\u043b\u043e\u0441\u044c; \u043e\u0431\u043d\u043e\u0432\u0438\u0442\u0435 \u044d\u043a\u0440\u0430\u043d.")

    def set_enabled_for_ui(self, enabled, expected):
        if type(enabled) is not bool:
            raise ValueError("Expected explicit boolean consent")
        with self._lock:
            self._expect_locked(expected)
            if not self._loaded:
                raise RuntimeError("\u0421\u0442\u0430\u0442\u0438\u0441\u0442\u0438\u043a\u0430 \u0435\u0449\u0451 \u043d\u0435 \u0438\u043d\u0438\u0446\u0438\u0430\u043b\u0438\u0437\u0438\u0440\u043e\u0432\u0430\u043d\u0430.")
            if enabled:
                try:
                    self._begin_locked()
                except Exception:
                    self._disable_runtime_locked()
                    raise
                return self._snapshot_locked()
            worker, error = self._stop_locked()
        self._join(worker)
        if error:
            raise error
        return self.status_for_ui()

    def start(self):
        with self._lock:
            self._load_locked()
            try:
                return self._begin_locked()
            except Exception:
                self._disable_runtime_locked()
                raise

    def _stop_locked(self):
        self._disable_runtime_locked()
        worker = self._worker
        try:
            self._save_locked(self._state)
            return worker, None
        except RuntimeError as exc:
            return worker, RuntimeError("\u0421\u0431\u043e\u0440 \u043e\u0441\u0442\u0430\u043d\u043e\u0432\u043b\u0435\u043d \u0432 \u044d\u0442\u043e\u043c \u0441\u0435\u0430\u043d\u0441\u0435, \u043d\u043e \u043d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0441\u043e\u0445\u0440\u0430\u043d\u0438\u0442\u044c \u043e\u0442\u043a\u043b\u044e\u0447\u0435\u043d\u0438\u0435; \u043f\u0440\u0438 \u043f\u0435\u0440\u0435\u0437\u0430\u043f\u0443\u0441\u043a\u0435 \u043e\u043d\u043e \u043d\u0435 \u0433\u0430\u0440\u0430\u043d\u0442\u0438\u0440\u043e\u0432\u0430\u043d\u043e.")

    @staticmethod
    def _join(worker):
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=2)

    def stop(self):
        with self._lock:
            self._load_locked()
            worker, error = self._stop_locked()
        self._join(worker)
        if error:
            raise error

    def report_snapshot(self):
        with self._lock:
            self._load_locked()
            return deepcopy(self._state)

    def reset(self):
        with self._lock:
            self._load_locked()
            proposed = {**self._state, "days": {}}
            try:
                self._save_locked(proposed)
            except RuntimeError:
                self._disable_runtime_locked()
                raise
            self._state = proposed


_controller = ActivityStatsController(FILE)


def initialize():
    _controller.initialize()


def status_for_ui():
    return _controller.status_for_ui()


def set_enabled_for_ui(enabled, expected):
    return _controller.set_enabled_for_ui(enabled, expected)

def start() -> str:
    return "Включил локальную статистику активных приложений. Она выключена по умолчанию и не отправляет данные в интернет." if _controller.start() else "Статистика активности уже включена. Данные хранятся локально."


def stop() -> str:
    _controller.stop()
    return "Выключил статистику активности. Уже собранные данные сохранены локально."


def status() -> str:
    state = _controller.status_for_ui()
    if not state["storage_ok"]:
        return "\u0421\u0431\u043e\u0440 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d; \u0445\u0440\u0430\u043d\u0438\u043b\u0438\u0449\u0435 \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u043d\u043e." if state["loaded"] else "Статистика активности выключена."
    return "Статистика активности включена." if state["running"] else "Статистика активности выключена."


def report(days: int = 1) -> str:
    days = max(1, min(int(days), 90))
    state = _controller.report_snapshot()
    today = dt.date.today()
    cutoff = (today - dt.timedelta(days=days-1)).isoformat()
    rows = [(day, apps) for day, apps in sorted(state["days"].items())
            if cutoff <= day <= today.isoformat()]
    enabled = _controller.status_for_ui()["running"]
    if not rows:
        return "Данных пока нет. Включите сбор командой «включи статистику активности»; она не собирает историю задним числом."
    totals = {}
    for _day, apps in rows:
        for app, seconds in apps.items():
            totals[app] = totals.get(app, 0) + int(seconds)
    if not totals:
        return "За выбранный период статистика пока пуста."
    top = sorted(totals.items(), key=lambda item: item[1], reverse=True)[:12]
    total = sum(totals.values())
    label = "сегодня" if days == 1 else f"за {days} дней"
    lines = [f"Активность приложений {label}. Учтено: {total // 3600} ч {(total % 3600) // 60} мин.",
             "Сбор включён." if enabled else "Сбор сейчас выключен."]
    for app, seconds in top:
        lines.append(f"• {app}: {seconds // 3600} ч {(seconds % 3600) // 60} мин")
    return "\n".join(lines)


def reset() -> None:
    _controller.reset()
