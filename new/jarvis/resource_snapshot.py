"""One-shot light current-JARVIS resource sampling, no process enumeration.

Called only by an explicitly requested, background diagnostic refresh.
No persistent thread, profile/file access, commands or system mutations.
"""
from __future__ import annotations
import math
import time

SAMPLE_SECONDS=.15
UI_BACKENDS={"qt":"Qt / NEXUS"}
ASR_BACKENDS={"tinyasr":"TinyASR","vosk":"Vosk"}


def backend_key(value,allowed):
    return value.strip().lower() if isinstance(value,str) and len(value)<=32 and value.strip().lower() in allowed else None


def _attempt(callback):
    try:return callback()
    except Exception:return None


def _number(value,maximum=None):
    if type(value) not in (float,int):return None
    try:
        if not math.isfinite(value) or value<0 or (maximum is not None and value>maximum):return None
        return round(float(value),1)
    except (OverflowError,ValueError):return None


def _integer(value,minimum=0):
    return value if type(value) is int and minimum<=value<=2**63-1 else None


def sample_current_resources(*,backend_provider=None,ui_backend=None,psutil_module=None,
                             sleeper=time.sleep,clock=time.time):
    """Return optional own-process and host percentages; prime CPU counters.

    Process CPU uses psutil's per-logical-core definition and may exceed 100%.
    Backend labels indicate selected/active implementation, not ASR readiness or
    confirmed GPU hardware. No process names/PIDs, app lists, or paths returned.
    """
    result={"available":False,"process_cpu":None,"process_ram":None,
            "process_threads":None,"system_cpu":None,"system_ram":None,
            "sampled_at":None,"recognition_backend":None,
            "ui_backend":backend_key(ui_backend,UI_BACKENDS)}
    if backend_provider is not None:
        result["recognition_backend"]=backend_key(_attempt(backend_provider),ASR_BACKENDS)
    if psutil_module is None:
        try:import psutil as psutil_module
        except ImportError:psutil_module=None
    if psutil_module is not None:
        # psutil.Process() resolves only this Python process.
        proc=_attempt(lambda:psutil_module.Process())
        if proc is not None:
            result["process_ram"]=_integer(_attempt(lambda:proc.memory_info().rss))
            result["process_threads"]=_integer(_attempt(lambda:proc.num_threads()),1)
        result["system_ram"]=_number(_attempt(lambda:psutil_module.virtual_memory().percent),100)
        # A first call is a baseline, NOT a real zero reading.
        process_prime=proc is not None and _attempt(lambda:proc.cpu_percent(interval=None)) is not None
        system_prime=_attempt(lambda:psutil_module.cpu_percent(interval=None)) is not None
        if process_prime or system_prime:
            try:sleeper(SAMPLE_SECONDS)
            except Exception:pass
            else:
                if process_prime:result["process_cpu"]=_number(_attempt(lambda:proc.cpu_percent(interval=None)))
                if system_prime:result["system_cpu"]=_number(_attempt(lambda:psutil_module.cpu_percent(interval=None)),100)
    result["available"]=any(result[key] is not None for key in (
        "process_cpu","process_ram","process_threads","system_cpu","system_ram"))
    sampled=_attempt(clock)
    if type(sampled) in (int,float):
        try:
            if sampled>0 and math.isfinite(sampled):result["sampled_at"]=sampled
        except (ValueError,OverflowError):pass
    return result


def normalize_resource_snapshot(raw):
    """Treat missing, invalid or explicitly unavailable metrics as unknown."""
    if not isinstance(raw,dict):raw={}
    allowed=raw.get("available") is not False
    result={
        "process_cpu":_number(raw.get("process_cpu")) if allowed else None,
        "process_ram":_integer(raw.get("process_ram")) if allowed else None,
        "process_threads":_integer(raw.get("process_threads"),1) if allowed else None,
        "system_cpu":_number(raw.get("system_cpu"),100) if allowed else None,
        "system_ram":_number(raw.get("system_ram"),100) if allowed else None,
        "recognition_backend":backend_key(raw.get("recognition_backend"),ASR_BACKENDS),
        "ui_backend":backend_key(raw.get("ui_backend"),UI_BACKENDS),
        "sampled_at":None,
    }
    sampled=raw.get("sampled_at")
    if type(sampled) in (int,float):
        try:
            if sampled>0 and math.isfinite(sampled):result["sampled_at"]=sampled
        except (ValueError,OverflowError):pass
    result["available"]=any(result[key] is not None for key in (
        "process_cpu","process_ram","process_threads","system_cpu","system_ram"))
    return result

