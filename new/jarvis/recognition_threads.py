"""Pure selection of TinyASR workers. No profile/UI/audio dependencies.

The saved preference is an explicit override; absent/invalid preference
preserves the bundled configuration. Selection is applied on model startup.
"""
from __future__ import annotations
from dataclasses import dataclass

PREF_KEY = "tinyasr_thread_mode"
USER_MODES = ("auto","1","2")


@dataclass(frozen=True)
class ThreadSelection:
    threads: int
    mode: str
    source: str
    clamped: bool = False


def _valid_cpu_count(value):
    return value if type(value) is int and value>0 else None


def automatic_threads(cpu_count):
    """Same conservative fallback as performance.recognition_cpu_threads."""
    count=_valid_cpu_count(cpu_count) or 8
    return min(2,max(1,count//8))


def _parse_mode(value,allow_advanced=False):
    if type(value) is int:
        value=str(value)
    elif isinstance(value,str):
        value=value.strip().lower()
    else:
        return None
    valid=("auto","1","2","3","4") if allow_advanced else USER_MODES
    return value if value in valid else None


def resolve_thread_selection(cfg,prefs_get,cpu_count):
    """User preference 1/2/auto > valid explicit config 1–4/auto > auto.

    Null/invalid saved value means use config. Explicit user choices are
    limited to 1 or 2, with auto conservative. Legacy configured 3/4 retained
    only when available CPU budget permits. Unknown CPU count caps at 2.
    """
    try:
        preference=_parse_mode(prefs_get(PREF_KEY,None))
    except (OSError,TypeError,ValueError):
        preference=None
    try:
        configured=_parse_mode(cfg.get("tinyasr_threads"),allow_advanced=True)
    except (AttributeError,TypeError):
        configured=None
    mode=preference or configured or "auto"
    source="preference" if preference is not None else "config" if configured is not None else "fallback"
    auto=automatic_threads(cpu_count)
    requested=auto if mode=="auto" else int(mode)
    cap=min(4,_valid_cpu_count(cpu_count) or 2)
    count=max(1,min(cap,requested))
    return ThreadSelection(count,mode,source,count!=requested)
