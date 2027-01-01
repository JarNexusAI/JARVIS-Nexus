r"""Пути к пользовательским данным JARVIS в %LOCALAPPDATA%\Jarvis."""
from __future__ import annotations
import os
from pathlib import Path


def data_dir() -> Path:
    root = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    if root:
        # Steam gets an isolated profile so an old desktop install's selected
        # Whisper model or startup preferences cannot break the bundled build.
        folder = "JarvisSteam" if os.environ.get("JARVIS_STEAM_MODE") == "1" else "Jarvis"
        path = Path(root) / folder
    elif os.name == "nt":
        path = Path.home() / "AppData" / "Local" / "Jarvis"
    else:
        folder = "JarvisSteam" if os.environ.get("JARVIS_STEAM_MODE") == "1" else "Jarvis"
        path = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / folder
    path.mkdir(parents=True, exist_ok=True)
    return path


DATA_DIR = data_dir()

def data_path(name: str) -> Path:
    path = DATA_DIR / name
    path.parent.mkdir(parents=True, exist_ok=True)
    return path
