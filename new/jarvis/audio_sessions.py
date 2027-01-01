"""Per-application Windows audio session controls (Core Audio via pycaw)."""
from __future__ import annotations

import os
import re
from contextlib import contextmanager

ALIASES = {
    "discord": ("discord",), "дискорд": ("discord",),
    "chrome": ("chrome",), "браузер": ("chrome", "msedge", "opera", "browser"),
    "opera": ("opera",), "опера": ("opera",), "opera gx": ("opera",),
    "steam": ("steam",), "стим": ("steam",),
    "telegram": ("telegram",), "телеграм": ("telegram",),
    "spotify": ("spotify",), "спотифай": ("spotify",),
    "firefox": ("firefox",), "файрфокс": ("firefox",),
    "edge": ("msedge",), "microsoft edge": ("msedge",),
    "vlc": ("vlc",),
}


def _windows_api():
    if os.name != "nt":
        raise RuntimeError("Индивидуальная громкость приложений доступна только в Windows.")
    try:
        import comtypes
        from pycaw.pycaw import AudioUtilities
    except Exception as exc:
        raise RuntimeError("Модуль управления громкостью приложений не установлен. Переустановите компоненты JARVIS.") from exc
    return comtypes, AudioUtilities


def _query_names(query: str) -> tuple[str, ...]:
    raw = str(query).strip().lower().replace("ё", "е")
    from . import chat_client
    chat = chat_client.app_target([raw])
    if chat is not None:
        return (chat_client.CLIENTS[chat][1],)
    return ALIASES.get(raw, (re.sub(r"\.exe$", "", raw),))


@contextmanager
def _session_context(query: str | None = None):
    """Keep COM initialized for the entire lifetime of session interfaces."""
    comtypes, AudioUtilities = _windows_api()
    initialized = False
    try:
        try:
            comtypes.CoInitialize()
            initialized = True
        except Exception:
            # Some host threads may already have an initialized apartment.
            initialized = False
        found = []
        for session in AudioUtilities.GetAllSessions():
            process = getattr(session, "Process", None)
            if process is None:
                continue
            try:
                name = str(process.name()).lower()
                pid = int(process.pid)
                control = session.SimpleAudioVolume
                volume = max(0, min(100, round(float(control.GetMasterVolume()) * 100)))
                muted = bool(control.GetMute())
            except Exception:
                continue
            from . import chat_client
            exact_chat = query is not None and chat_client.named_client(query) is not None
            if query is None or any(alias == name if exact_chat else alias in name for alias in _query_names(query)):
                found.append({"name": name, "pid": pid, "volume": volume,
                              "muted": muted, "control": control})
        # Yield only after the session list is built, but before COM is uninitialized.
        yield found
    finally:
        if initialized:
            try:
                comtypes.CoUninitialize()
            except Exception:
                pass


def list_sessions() -> list[dict]:
    with _session_context() as rows:
        return [{k: row[k] for k in ("name", "pid", "volume", "muted")} for row in rows]


def set_volume(query: str, level: int) -> tuple[int, list[str]]:
    level = max(0, min(100, int(level)))
    with _session_context(query) as rows:
        names = []
        for row in rows:
            row["control"].SetMasterVolume(level / 100.0, None)
            names.append(row["name"])
        return len(rows), sorted(set(names))


def adjust_volume(query: str, delta: int) -> tuple[int, int, list[str]]:
    with _session_context(query) as rows:
        updated = []
        names = []
        for row in rows:
            level = max(0, min(100, row["volume"] + int(delta)))
            row["control"].SetMasterVolume(level / 100.0, None)
            updated.append(level)
            names.append(row["name"])
        return len(rows), round(sum(updated) / len(updated)) if updated else 0, sorted(set(names))


def mute(query: str, enabled: bool = True) -> tuple[int, list[str]]:
    with _session_context(query) as rows:
        names = []
        for row in rows:
            row["control"].SetMute(bool(enabled), None)
            names.append(row["name"])
        return len(rows), sorted(set(names))
