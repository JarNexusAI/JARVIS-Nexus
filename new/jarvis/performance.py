"""Lightweight resource budget and privacy-preserving latency diagnostics."""
from __future__ import annotations
import atexit
from collections import deque
import json
import math
import os
import queue
import re
import threading
import time
from pathlib import Path
from .paths import data_path

_MAX_LATENCY_LINES = 300
_FLUSH_BATCH_SIZE = 8
_FLUSH_WINDOW_SECONDS = 0.15
_MAX_TAIL_BYTES = 256 * 1024
_WRITER_RETRY_SECONDS = 10.0

def _build_version() -> str:
    try:
        value = (Path(__file__).resolve().parent.parent / "JARVIS_VERSION.txt").read_text("utf-8-sig").strip()
        return value if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:\.[0-9]+)?", value) else "unknown"
    except (OSError, ValueError):
        return "unknown"

_BUILD_VERSION = _build_version()
_EVENT_QUEUE: queue.Queue[str] = queue.Queue(maxsize=600)
_WRITER_LOCK = threading.Lock()
_WRITER_STARTED = False
_WRITER_RETRY_AT = 0.0
_WRITER_START_UNCERTAIN = False
_WRITER_THREAD: threading.Thread | None = None
_STOP = threading.Event()

# Existing numeric events only; no disk read or additional persistent telemetry.
# A bounded current-process view cannot infer end-to-end command correlation.
_RECENT_LOCK = threading.Lock()
_RECENT = deque(maxlen=_MAX_LATENCY_LINES)
_LATENCY_LABELS = {
    "command_dispatch": "Передача команды обработчику",
    "voice_endpoint_wait": "Ожидание конца речи",
    # main.handle timing includes hint preparation or an already recognized
    # correction; bool(heard) says nonempty, never acoustic accuracy.
    "recognition": "Финальная обработка распознавания (или уже готовый текст)",
    "tts_synthesis": "Синтез озвучки",
}
# Only source-owned current and previous diagnostic labels may reach reports.
# Unknown/malformed historical slugs never expose arbitrary file content.
_KNOWN_STAGES = frozenset({
    "command_dispatch","voice_endpoint_wait","recognition","tts_synthesis",
    "speech","journal_begin","journal_finish","command","startup_ui_import",
    "startup_ui_construct","startup_ui_ready","ui_frame_total","ui_over_budget",
    "ui_compose","recognition_fallback","unknown",
})
_LATENCY_INTENTS = frozenset({
    "какая скорость отклика", "какая у тебя скорость отклика",
    "покажи скорость отклика", "покажи замеры отклика",
    "покажи задержки jar", "какая задержка отклика",
})

def latency_status_intent(text):
    if type(text) is not str or len(text)>100 or "\n" in text or "\r" in text:
        return False
    clean=" ".join(text.casefold().strip().split()).removesuffix("?").rstrip()
    return clean in _LATENCY_INTENTS

def _remember_latency(stage, ms, success):
    if stage not in _LATENCY_LABELS:return
    with _RECENT_LOCK:
        _RECENT.append((stage,ms,success))

def latency_status_answer():
    with _RECENT_LOCK:
        rows=tuple(_RECENT)
    if not rows:
        return ("Пока нет замеров в текущем запуске. Это история отдельных этапов, "
                "не полная задержка команды или нейросети.")
    lines=["Замеры текущего запуска: история отдельных этапов, не полная задержка "
           "команды или нейросети и не подтверждение внешнего результата."]
    for stage,label in _LATENCY_LABELS.items():
        events=[(ms,ok) for key,ms,ok in rows if key==stage]
        if not events:continue
        times=sorted(ms for ms,ok in events)
        n=len(times);ok=sum(1 for _,success in events if success)
        p50=times[math.ceil(n*.5)-1];p95=times[math.ceil(n*.95)-1]
        outcome=(f"непустой текст {ok}, пустой {n-ok} (не оценка точности)"
                 if stage=="recognition" else f"успех этапа {ok}, неуспех {n-ok}")
        lines.append(f"{label}: {n} замеров, {outcome}; "
                     f"медиана {p50:.1f} мс, p95 {p95:.1f} мс.")
    return "\n".join(lines)



def frame_interval_ms(foreground: bool, *, eco: bool = False, quality: str = "auto",
                       overloaded: bool = False) -> int:
    """Prefer smooth animation while visible. Quality controls affect detail."""
    return 16


def effect_level(*, eco: bool = False, quality: str = "auto", overloaded: bool = False) -> float:
    """Normalized decorative effect budget; 0 disables optional effects."""
    mode = str(quality or "auto").lower()
    if mode == "off":
        return 0.0
    if mode == "low":
        return 0.35
    if mode == "medium":
        return 0.65
    if eco or (mode == "auto" and overloaded):
        return 0.35
    return 1.0


def next_frame_schedule(now: float, previous_due: float | None, interval_ms: int,
                        previous_interval_ms: int | None = None) -> tuple[int, float]:
    """Schedule the next frame on a stable cadence and skip overruns, never catch up in a burst."""
    interval_ms = max(1, int(interval_ms))
    interval = interval_ms / 1000.0
    if previous_due is None or previous_interval_ms != interval_ms:
        due = float(now) + interval
    else:
        due = float(previous_due) + interval
        if due <= now:
            # Skip missed frame slots. Immediate 1 ms catch-up loops create CPU spikes
            # and visible judder after a slow render or a busy callback.
            skipped = int((float(now) - due) // interval) + 1
            due += skipped * interval
    wait_ms = max(1, int((due - float(now)) * 1000.0 + 0.5))
    return wait_ms, due



def is_foreground_process_window(hwnd: int, foreground_hwnd: int, owner_pid: int, foreground_pid: int,
                                 is_child: bool = False) -> bool:
    """Treat the main window, its child HWNDs, and owned app dialogs as foreground."""
    if not hwnd or not foreground_hwnd:
        return False
    return bool(foreground_hwnd == hwnd or is_child or
                (owner_pid and foreground_pid and owner_pid == foreground_pid))


def recognition_cpu_threads(cpu_count: int | None = None) -> int:
    """Keep speech recognition to a small CPU budget."""
    count = os.cpu_count() if cpu_count is None else cpu_count
    return min(2, max(1, (count or 8) // 8))


def recognition_token_budget(duration_seconds: float) -> int:
    """Scale decoder output ceiling with utterance length, capped at 128."""
    try:
        duration = float(duration_seconds)
    except (TypeError, ValueError):
        duration = 0.0
    if not math.isfinite(duration) or duration < 0:
        duration = 0.0
    return min(128, max(48, int(duration * 10 + 0.5)))


def _read_tail(path, limit):
    """Bounded bytes and lines; discard an incomplete leading record."""
    with path.open("rb") as stream:
        stream.seek(0, os.SEEK_END)
        end = stream.tell()
        start = max(0, end - _MAX_TAIL_BYTES)
        # Include the preceding delimiter when possible, so an exact boundary
        # does not discard a valid complete row.
        stream.seek(max(0,start-1))
        previous=stream.read(1) if start else b""
        raw=stream.read(_MAX_TAIL_BYTES)
        if start and previous != b"\n":
            sep=raw.find(b"\n")
            raw=raw[sep+1:] if sep>=0 else b""
    return raw.decode("utf-8",errors="replace").splitlines()[-limit:]


def _flush(rows: list[str]) -> None:
    if not rows:
        return
    rows = rows[-_MAX_LATENCY_LINES:]
    try:
        path = data_path("performance.jsonl")
        # Only the writer thread touches this file; retain a bounded tail.
        lines = []
        remaining = max(0, _MAX_LATENCY_LINES - len(rows))
        if remaining and path.exists():
            try:
                lines = _read_tail(path,remaining)
            except OSError:
                lines = []
        tmp = path.with_suffix(".jsonl.tmp")
        tmp.write_text("\n".join(lines + rows) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def _writer() -> None:
    # Coalesce closely spaced diagnostic events instead of rewriting the
    # bounded log for every isolated stage of the same command.
    batch: list[str] = []
    deadline = 0.0
    while not _STOP.is_set():
        wait = max(0., deadline - time.monotonic()) if batch else 1.0
        try:
            item = _EVENT_QUEUE.get(timeout=wait)
        except queue.Empty:
            if batch:
                _flush(batch)
                batch.clear()
            continue
        if not batch:
            deadline = time.monotonic() + _FLUSH_WINDOW_SECONDS
        batch.append(item)
        _EVENT_QUEUE.task_done()
        if len(batch) >= _FLUSH_BATCH_SIZE or time.monotonic() >= deadline:
            _flush(batch)
            batch.clear()
    while True:
        try:
            batch.append(_EVENT_QUEUE.get_nowait())
            _EVENT_QUEUE.task_done()
        except queue.Empty:
            break
    _flush(batch)


def _start_writer() -> bool:
    global _WRITER_STARTED, _WRITER_THREAD, _WRITER_RETRY_AT, _WRITER_START_UNCERTAIN
    with _WRITER_LOCK:
        if _STOP.is_set():return False
        if _WRITER_THREAD is not None:
            try:
                if _WRITER_THREAD.is_alive():return True
            except Exception:
                _WRITER_START_UNCERTAIN=True
                return False
        # Thread.start can raise after scheduling the thread. Retain the
        # exact reference and do not create another writer in that process,
        # even if an immediate is_alive() observation is false/uncertain.
        if _WRITER_START_UNCERTAIN:return False
        if time.monotonic() < _WRITER_RETRY_AT:return False
        try:
            thread=threading.Thread(target=_writer,name="JARVIS-performance-log",daemon=True)
        except Exception:
            _WRITER_STARTED=False
            _WRITER_RETRY_AT=time.monotonic()+_WRITER_RETRY_SECONDS
            return False
        _WRITER_THREAD=thread
        try:
            thread.start()
        except Exception:
            _WRITER_START_UNCERTAIN=True
            try:_WRITER_STARTED=thread.is_alive() is True
            except Exception:_WRITER_STARTED=False
            return _WRITER_STARTED
        _WRITER_STARTED=True
        return True


def _shutdown_writer() -> None:
    # Serialize the stop fence and reference with writer startup. Never join
    # under the lock, and never clear the stop signal or retry after shutdown.
    with _WRITER_LOCK:
        _STOP.set()
        thread=_WRITER_THREAD
    if thread is not None:
        try:
            if thread.is_alive():thread.join(timeout=1.5)
        except Exception:pass


atexit.register(_shutdown_writer)


def record_latency(stage: str, duration_ms: float, success: bool = True) -> None:
    """Queue bounded timings; never write transcripts, queries, URLs or user text."""
    safe_stage = re.sub(r"[^a-z0-9_.-]", "_", str(stage).lower())[:40] or "unknown"
    if safe_stage not in _KNOWN_STAGES:safe_stage="unknown"
    try:
        ms = float(duration_ms)
        if not math.isfinite(ms):
            return
        ms = max(0.0, min(600_000.0, ms))
    except (TypeError, ValueError, OverflowError):
        return
    _remember_latency(safe_stage, round(ms, 1), bool(success))
    row = json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                      "stage": safe_stage, "duration_ms": round(ms, 1), "build": _BUILD_VERSION,
                      "success": bool(success)}, ensure_ascii=False)
    if not _start_writer():return
    # Queue admission and shutdown share only this short, non-I/O lock.
    # A writer cannot drain and exit before a newly accepted late row.
    with _WRITER_LOCK:
        if _STOP.is_set():return
        try:
            _EVENT_QUEUE.put_nowait(row)
        except queue.Full:
            # Diagnostics must never delay the voice/command path.
            pass



class ResourceMonitor:
    """Low-cost background sampler for the JARVIS process and host system.

    Sampling is non-blocking for the UI thread. psutil is optional at runtime;
    unavailable metrics are reported as None rather than breaking startup.
    """
    def __init__(self, interval: float = 2.0):
        self.interval = max(1.0, min(10.0, float(interval)))
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._snapshot = {"available": False, "process_cpu": None, "process_ram": None,
                          "process_threads": None, "system_cpu": None, "system_ram": None,
                          "high_load": False, "sampled_at": 0.0}
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="JARVIS-resource-monitor", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def snapshot(self) -> dict:
        with self._lock:
            return dict(self._snapshot)

    def _run(self) -> None:
        try:
            import psutil
            process = psutil.Process(os.getpid())
            process.cpu_percent(None)  # prime the non-blocking counter
        except Exception:
            return
        while not self._stop.wait(self.interval):
            try:
                cpu = float(process.cpu_percent(None))
                ram = int(process.memory_info().rss)
                threads = int(process.num_threads())
                system_cpu = float(psutil.cpu_percent(None))
                system_ram = float(psutil.virtual_memory().percent)
                high = system_cpu >= 88 or system_ram >= 92 or cpu >= 65
                sample = {"available": True, "process_cpu": round(cpu, 1),
                          "process_ram": ram, "process_threads": threads,
                          "system_cpu": round(system_cpu, 1), "system_ram": round(system_ram, 1),
                          "high_load": bool(high), "sampled_at": time.time()}
            except Exception:
                continue
            with self._lock:
                self._snapshot = sample


def latency_summary(path=None, limit: int = _MAX_LATENCY_LINES) -> dict:
    """Summarize private numeric timing records without exposing user text."""
    path = path or data_path("performance.jsonl")
    groups: dict[str, list[float]] = {}
    successful: dict[str, list[float]] = {}
    failures: dict[str, int] = {}
    try:
        lines = _read_tail(path,max(1,min(2000,int(limit))))
    except OSError:
        lines = []
    for line in lines:
        try:
            row = json.loads(line)
            if type(row) is not dict:continue
            stage=row.get("stage");duration=row.get("duration_ms")
            if type(stage) is not str or not re.fullmatch(r"[a-z0-9_.-]{1,40}",stage) or type(duration) not in (int,float) or type(row.get("success")) is not bool:continue
            if stage not in _KNOWN_STAGES:stage="unknown"
            value = float(duration)
            if not math.isfinite(value) or value < 0:
                continue
            groups.setdefault(stage, []).append(min(value, 600_000.0))
            if row.get("success") is True:
                successful.setdefault(stage, []).append(min(value, 600_000.0))
            elif row.get("success") is False:
                failures[stage] = failures.get(stage, 0) + 1
        except (ValueError, TypeError, OverflowError, RecursionError):
            continue
    report = {}
    for stage, values in groups.items():
        ordered = sorted(values)
        p95_index = min(len(ordered)-1, max(0, math.ceil(len(ordered)*.95)-1))
        ok = sorted(successful.get(stage, []))
        report[stage] = {"count": len(values), "avg_ms": round(sum(values)/len(values), 1),
                         "p95_ms": round(ordered[p95_index], 1), "max_ms": round(ordered[-1], 1),
                         "p50_ms": round(ordered[max(0, math.ceil(len(ordered)*.5)-1)], 1),
                         "success_count": len(ok), "failure_count": failures.get(stage, 0),
                         "success_p50_ms": round(ok[max(0, math.ceil(len(ok)*.5)-1)], 1) if ok else None,
                         "success_p95_ms": round(ok[max(0, math.ceil(len(ok)*.95)-1)], 1) if ok else None}
    return report


def diagnose_latency(path=None, *, summary=None) -> list[str]:
    """Human-readable, conservative hints about observed slow stages."""
    if summary is None:summary = latency_summary(path)
    if not summary:
        return ["Пока недостаточно данных о задержках. Запустите JARVIS и несколько команд, затем повторите диагностику."]
    hints = []
    frame = summary.get("ui_frame_total") or summary.get("ui_over_budget")
    compose = summary.get("ui_compose")
    recognition = summary.get("recognition") or summary.get("recognition_fallback")
    command = summary.get("command")
    if frame and frame["p95_ms"] > 50:
        hints.append("Интерфейс периодически не укладывается в бюджет кадра. Попробуйте экономию ресурсов или низкое качество анимации.")
    if compose and compose["p95_ms"] > 24:
        hints.append("Дольше всего занимает сборка визуального кадра. Снизьте эффекты/анимацию и проверьте масштаб окна.")
    if recognition and recognition["p95_ms"] > 2500:
        hints.append("Распознавание речи работает медленно. Проверьте модель, режим CPU/GPU и наличие локальных моделей.")
    if command and command["p95_ms"] > 3000:
        hints.append("Некоторые команды выполняются долго. Проверьте внешнее приложение или сетевую интеграцию.")
    if not hints:
        hints.append("По сохранённым замерам выраженных задержек не обнаружено.")
    return hints


def resource_report(snapshot: dict | None = None) -> str:
    """Format the current process budget, suitable for diagnostics UI/logs."""
    state = snapshot if type(snapshot) is dict else {}
    if state.get("available") is not True:
        return "Метрики процесса JARVIS недоступны или ещё не измерены."
    def metric(key):
        value=state.get(key)
        if key in ("process_ram","process_threads"):
            minimum=1 if key=="process_threads" else 0
            return value if type(value) is int and minimum<=value<=2**63-1 else "—"
        try:
            if type(value) not in (int,float) or not math.isfinite(value) or value<0:return "—"
            if key in ("system_cpu","system_ram") and value>100:return "—"
            return value
        except (OverflowError,ValueError):return "—"
    ram=metric("process_ram")
    ram_mb=f"{ram/(1024*1024):.0f}" if ram!="—" else "—"
    return (f"JARVIS: CPU процесса {metric('process_cpu')}%, "
            f"RAM {ram_mb} МБ, потоков {metric('process_threads')}. "
            f"Система: CPU {metric('system_cpu')}%, RAM {metric('system_ram')}%.")

def splash_spread(elapsed_seconds: float) -> float:
    """Bounded particle dispersion for the startup sphere animation."""
    try:
        elapsed = float(elapsed_seconds)
    except (TypeError, ValueError):
        elapsed = 0.0
    if not math.isfinite(elapsed):
        elapsed = 0.0
    elapsed = max(0.0, elapsed)
    return max(0.0, 1.0 - elapsed / 2.2) ** 2


def splash_can_finish(part: float, shown: float, elapsed_seconds: float) -> bool:
    """The splash can leave only after completion, visual fill, and minimum time."""
    try:
        progress, visible, elapsed = float(part), float(shown), float(elapsed_seconds)
    except (TypeError, ValueError):
        return False
    if not all(math.isfinite(v) for v in (progress, visible, elapsed)):
        return False
    return progress >= 1.0 and visible > 0.97 and elapsed >= 2.5
