"""Shared endpoint mode resolution matching the existing Listener exactly."""
from __future__ import annotations
import json
import os
from pathlib import Path

ENV_KEY="JARVIS_PHRASE_END_MODE"
MODE_KEY="phrase_end_mode"


def resolve_phrase_end_mode(cfg,prefs_get,env):
    """Env (even invalid/empty) > saved preference > bundled config > fixed."""
    mode=env.get(ENV_KEY,prefs_get(MODE_KEY,cfg.get(MODE_KEY,"fixed")))
    selected=str(mode).strip().lower()
    return selected if selected in ("adaptive","adaptive_safe") else "fixed"


def bundled_endpoint_config(env=None):
    """Read the same resource config main.py selects; direct source fallback."""
    env=os.environ if env is None else env
    root=Path(env["JARVIS_RESOURCE_DIR"]) if env.get("JARVIS_RESOURCE_DIR") else Path(__file__).resolve().parents[1]
    try:
        raw=json.loads((root/"config.json").read_text("utf-8"))
    except (OSError,UnicodeError,json.JSONDecodeError):
        return {}
    return raw if isinstance(raw,dict) else {}
