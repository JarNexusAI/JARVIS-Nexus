"""TinyASR без Python-колеса: готовый tinyasr-cli (Rust) в режиме `serve`.

У пакета `tinyasr` на PyPI нет сборки под Windows, поэтому он требовал Rust на
компьютере пользователя. Здесь вместо него запускается отдельный процесс
tinyasr-cli.exe и модель en-ru-uk. Протокол: JSON-строки в stdin/stdout,
звук — float32 LE 16 кГц моно следом за строкой запроса.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import queue
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

import numpy as np

ENGINE_VERSION = "1.3.1"
ENGINE_URL = ("https://github.com/start-life/tinyasr-cli/releases/download/"
              f"v{ENGINE_VERSION}/tinyasr-cli-windows-x64.zip")
ENGINE_EXE = "tinyasr-cli.exe"
MODEL_FILE = "en-ru-uk.tzf"
MODEL_COMMIT = "ffbebc71d9064b5b8e2c5eacb3e9681737e61f10"
MODEL_URL = f"https://huggingface.co/LifeAi-dev/tinyasr/resolve/{MODEL_COMMIT}/{MODEL_FILE}"
MODEL_SHA256 = "78ab8bfdf294829dcc804ec9403283bb9ce4e69483ea59812c49ea5934b7ee69"
MODEL_NAME = "ru"
_CREATE_NO_WINDOW = 0x08000000


class EngineError(RuntimeError):
    pass


def engine_dir() -> Path:
    from .paths import data_path
    folder = data_path("models") / "tinyasr"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _download(url: str, limit: int, label: str, progress=None) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "JARVIS"})
    buffer = io.BytesIO()
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            total = int(response.headers.get("Content-Length") or 0)
            shown = -1
            while True:
                block = response.read(1 << 18)
                if not block:
                    break
                buffer.write(block)
                if buffer.tell() > limit:
                    raise EngineError(f"{label}: файл больше ожидаемого")
                if progress:
                    done = buffer.tell()
                    fraction = min(1, done / total) if total else 0
                    start, span = (.2, .18) if url == ENGINE_URL else (.4, .32)
                    amount = f"{done / 1048576:.1f} МБ"
                    if total:
                        amount += f" из {total / 1048576:.1f} МБ  ·  {fraction:.0%}"
                    progress(f"{label}   {amount}", start + fraction * span)
    except EngineError:
        raise
    except Exception as exc:
        raise EngineError(f"не удалось скачать {label} ({url}): {type(exc).__name__}: {exc}") from exc
    return buffer.getvalue()


def _write_atomic(path: Path, data: bytes) -> None:
    part = path.with_name(path.name + ".part")
    part.write_bytes(data)
    os.replace(part, path)


def _portable_file(name: str, expected: str, size: int):
    """Exact verified launcher-side TinyASR asset; never follow reparse points."""
    import stat
    exe = Path(os.environ.get("JARVIS_LAUNCHER_EXE", ""))
    if (os.environ.get("JARVIS_LAUNCHER_PROTOCOL") != "launcher-context-v1"
            or not exe.is_absolute() or exe.suffix.lower() != ".exe"):
        return None
    folder = exe.parent / "TinyASR"
    path = folder / name
    try:
        # A present but corrupted sidecar must not trigger a silent download.
        folder.lstat()
    except FileNotFoundError:
        return None
    try:
        for parent in (folder, *folder.parents):
            info = parent.lstat()
            if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise EngineError("Portable TinyASR integrity failure")
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400
                or info.st_size != size or _sha256(path) != expected):
            raise EngineError("Portable TinyASR integrity failure")
        return path
    except OSError:
        raise EngineError("Portable TinyASR integrity failure") from None


def ensure_model(folder: Path, *, offline: bool = False, progress=None) -> Path:
    path = folder / MODEL_FILE
    if path.is_file() and _sha256(path) == MODEL_SHA256:
        return path
    portable = _portable_file(MODEL_FILE, MODEL_SHA256, 38257705)
    if portable is not None:return portable
    if offline or os.environ.get("JARVIS_PORTABLE_RUNTIME") == "1":
        raise EngineError(f"нет исправной модели {path}, а включён офлайн-режим")
    data = _download(MODEL_URL, 64 << 20, "модель речи (38 МБ)", progress)
    if hashlib.sha256(data).hexdigest() != MODEL_SHA256:
        raise EngineError("контрольная сумма модели не совпала, файл не сохранён")
    _write_atomic(path, data)
    return path


def ensure_engine(folder: Path, *, offline: bool = False, progress=None) -> Path:
    path = folder / ENGINE_EXE
    expected = "3bb6156ab422b2102b0e80a6836f0edc00e458e64c4b94e32e53846d0b90c420"
    if path.is_file() and _sha256(path) == expected:
        return path
    portable = _portable_file(ENGINE_EXE, expected, 4874041)
    if portable is not None:return portable
    if offline or os.environ.get("JARVIS_PORTABLE_RUNTIME") == "1":
            raise EngineError(f"{path} изменился после установки; удалите его и запустите снова")
    if offline:
        raise EngineError(f"нет движка {path}, а включён офлайн-режим")
    archive = _download(ENGINE_URL, 32 << 20, "движок TinyASR", progress)
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
            member = next(n for n in bundle.namelist() if n.lower().rsplit("/", 1)[-1] == ENGINE_EXE)
            data = bundle.read(member)
    except (zipfile.BadZipFile, StopIteration) as exc:
        raise EngineError(f"в скачанном архиве нет {ENGINE_EXE}") from exc
    if hashlib.sha256(data).hexdigest() != expected:
        raise EngineError("Не совпала контрольная сумма движка TinyASR")
    _write_atomic(path, data)
    return path


class EngineProcess:
    """Один процесс `tinyasr-cli serve` с загруженной моделью."""

    def __init__(self, command, model_path, *, threads: int = 2, log_path=None):
        self.command = [str(part) for part in command]
        self.model_path = str(model_path)
        self.threads = max(1, int(threads))
        self.log_path = log_path
        self.version = ""
        self.last_error = ""
        self._proc = None
        self._replies: queue.Queue = queue.Queue()
        self._live: queue.Queue = queue.Queue()
        self._write_lock = threading.Lock()
        self._request_lock = threading.RLock()
        self._file_id = 0

    # --- процесс ---
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self) -> None:
        with self._request_lock:
            self.close()
            self._replies, self._live = queue.Queue(), queue.Queue()
            log = subprocess.DEVNULL
            if self.log_path:
                log = open(self.log_path, "ab")
            try:
                self._proc = subprocess.Popen(
                    self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
                    creationflags=_CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
            except OSError as exc:
                raise EngineError(f"не удалось запустить движок: {exc}") from exc
            finally:
                if log is not subprocess.DEVNULL:
                    log.close()
            threading.Thread(target=self._read, args=(self._proc, self._replies, self._live),
                             daemon=True, name="JARVIS-tinyasr-reader").start()
            self.version = self._request({"op": "hello"}, "hello", timeout=15).get("version", "")
            self._request({"op": "load", "name": MODEL_NAME, "path": self.model_path,
                           "threads": self.threads, "para": False}, "loaded", timeout=90)

    @staticmethod
    def _read(proc, replies, live):
        try:
            for line in proc.stdout:
                try:
                    message = json.loads(line.decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    continue
                kind = message.get("ev")
                if kind == "live" or (kind == "error" and message.get("op") == "push"):
                    live.put(message)
                else:
                    replies.put(message)
        except (OSError, ValueError):
            pass
        finally:
            replies.put({"ev": "eof"})

    def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)
        try:
            proc.stdout.close()
        except OSError:
            pass

    # --- обмен ---
    def _send(self, header: dict, samples=None) -> None:
        proc = self._proc
        if proc is None or proc.poll() is not None:
            raise EngineError("процесс TinyASR остановлен")
        payload = b""
        if samples is not None:
            header = {**header, "samples": int(samples.size)}
            payload = samples.astype("<f4", copy=False).tobytes()
        line = (json.dumps(header, ensure_ascii=False) + "\n").encode("utf-8")
        with self._write_lock:
            try:
                proc.stdin.write(line + payload)
                proc.stdin.flush()
            except (OSError, ValueError) as exc:
                raise EngineError(f"связь с TinyASR потеряна: {exc}") from exc

    def _wait(self, expected, timeout: float) -> dict:
        deadline = time.monotonic() + timeout
        while True:
            try:
                message = self._replies.get(timeout=max(0.01, deadline - time.monotonic()))
            except queue.Empty:
                self.close()  # зависший процесс перезапустится при следующем запросе
                raise EngineError(f"TinyASR не ответил за {timeout:g} с")
            kind = message.get("ev")
            if kind in expected:
                return message
            if kind == "eof":
                self.close()
                raise EngineError("процесс TinyASR завершился")
            if kind == "error":
                self.last_error = str(message.get("message", "неизвестная ошибка"))
                raise EngineError(f"TinyASR ({message.get('op')}): {self.last_error}")

    def _request(self, header, expected, samples=None, timeout: float = 30) -> dict:
        self._send(header, samples)
        return self._wait((expected,) if isinstance(expected, str) else expected, timeout)

    # --- распознавание ---
    def transcribe(self, samples: np.ndarray, language: str = "ru", terms=()) -> list:
        with self._request_lock:
            for attempt in (1, 2):
                try:
                    if not self.alive():
                        self.start()
                    return self._transcribe(samples, language, terms)
                except EngineError:
                    if attempt == 2:
                        raise
                    self.close()
        return []

    def _transcribe(self, samples, language, terms):
        self._file_id += 1
        file_id = self._file_id
        header = {"op": "file", "id": file_id, "model": MODEL_NAME, "lang": language, "beam": 4}
        if terms:
            header["terms"] = list(terms)[:64]
        self._request(header, "file_ready", samples)
        words = []
        while True:
            reply = self._request({"op": "next", "id": file_id}, ("file_words", "file_done"))
            if reply["ev"] == "file_done":
                return words
            words.extend(reply.get("words") or ())

    def live_start(self, language: str = "ru") -> None:
        with self._request_lock:
            if not self.alive():
                self.start()
            while not self._live.empty():
                self._live.get_nowait()
            self._request({"op": "start", "model": MODEL_NAME, "lang": language, "beam": 1}, "started")

    def live_push(self, samples: np.ndarray) -> list:
        """Не блокирует микрофон: возвращает события, уже присланные движком."""
        self._send({"op": "push"}, samples)
        events = []
        while True:
            try:
                message = self._live.get_nowait()
            except queue.Empty:
                return events
            if message.get("ev") == "error":
                raise EngineError(str(message.get("message")))
            events.extend(message.get("events") or ())

    def live_finish(self) -> list:
        with self._request_lock:
            return self._request({"op": "finish"}, "finished").get("events") or []

    def live_abort(self) -> None:
        with self._request_lock:
            if self.alive():
                self._request({"op": "abort"}, "aborted", timeout=10)


class Commit:
    def __init__(self, words):
        self.words = words


class Partial:
    def __init__(self, opened, tail):
        self.open, self.tail = opened, tail


def _events(raw):
    for event in raw:
        if event.get("type") == "commit":
            yield Commit(event.get("words") or [])
        elif event.get("type") == "partial":
            yield Partial(event.get("open") or [], event.get("tail") or [])


class _Stream:
    def __init__(self, engine: EngineProcess, language: str):
        self.engine, self.language, self._finished = engine, language, False

    def __enter__(self):
        self.engine.live_start(self.language)
        return self

    def push(self, pcm: bytes):
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
        np.divide(samples, 32767.0, out=samples)
        return list(_events(self.engine.live_push(samples)))

    def finish(self):
        events = list(_events(self.engine.live_finish()))
        self._finished = True
        return events

    def __exit__(self, *_):
        if not self._finished:
            try:
                self.engine.live_abort()
            except EngineError as exc:
                print("TinyASR abort:", exc)


class CliModel:
    """Интерфейс модели, который ожидает TinyASRAdapter."""

    def __init__(self, engine: EngineProcess):
        self.engine = engine

    def stream(self, language: str = "ru"):
        return _Stream(self.engine, language)

    def transcribe_pcm(self, pcm: bytes, language: str = "ru", terms=()) -> list:
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
        np.divide(samples, 32767.0, out=samples)
        return self.engine.transcribe(samples, language, terms)


def load_model(*, threads: int = 2, offline: bool = False, progress=None) -> CliModel:
    folder = engine_dir()
    custom = None if os.environ.get("JARVIS_PORTABLE_RUNTIME") == "1" else os.environ.get("JARVIS_TINYASR_CLI")
    if custom:
        command = [custom]
    else:
        if os.name != "nt" or sys.maxsize <= 2**32:
            raise EngineError("встроенный движок рассчитан только на Windows x64")
        command = [ensure_engine(folder, offline=offline, progress=progress)]
    if progress:
        progress("Проверка языковой модели", .4)
    model = ensure_model(folder, offline=offline, progress=progress)
    if progress:
        progress("Запускаю TinyASR...", 0.75)
    engine = EngineProcess([*command, "serve"], model, threads=threads, log_path=folder / "engine.log")
    engine.start()
    if progress: progress("Подготовка микрофона", .94)
    return CliModel(engine)
