"""Thin, testable adapter between JARVIS audio and a TinyASR streaming model."""
from __future__ import annotations

from contextlib import AbstractContextManager
from typing import Any, Iterable

import numpy as np

RATE = 16_000
PCM_CHUNK_BYTES = 5_120  # 160 ms at 16 kHz, mono, signed 16-bit PCM.


def _word_text(word: Any) -> str:
    if isinstance(word, str):
        return word.strip()
    if isinstance(word, dict):
        return str(word.get("text", word.get("word", ""))).strip()
    return str(getattr(word, "text", "") or "").strip()


def words_text(words: Any) -> str:
    if words is None:
        return ""
    if isinstance(words, str):
        return " ".join(words.split())
    if isinstance(words, dict):
        return _word_text(words)
    try:
        parts = [_word_text(word) for word in words]
    except TypeError:
        return _word_text(words)
    return " ".join(part for part in parts if part)


def event_text(event: Any) -> tuple[str, str]:
    """Return (kind, text) for TinyASR Commit/Partial events without hard coupling."""
    kind = type(event).__name__.lower()
    if kind == "commit" or hasattr(event, "words"):
        return "commit", words_text(getattr(event, "words", None))
    if kind == "partial" or hasattr(event, "open") or hasattr(event, "tail"):
        opened = words_text(getattr(event, "open", None))
        tail = words_text(getattr(event, "tail", None))
        return "partial", " ".join(part for part in (opened, tail) if part)
    return "other", ""


class TinyASRAdapter:
    """Owns one reusable model and converts JARVIS float audio to TinyASR PCM."""

    def __init__(self, model: Any, *, language: str = "ru"):
        self.model = model
        self.language = language

    @classmethod
    def load(cls, *, language: str = "ru", threads: int = 2, offline: bool = False,
             progress=None) -> "TinyASRAdapter":
        from .tinyasr_engine import load_model
        model = load_model(threads=threads, offline=offline, progress=progress)
        return cls(model, language=language)

    @staticmethod
    def pcm16(audio: np.ndarray) -> bytes:
        samples = np.asarray(audio, dtype=np.float32).reshape(-1)
        if not samples.size:
            return b""
        # Clip allocates our own buffer; scaling it in-place preserves the
        # exact PCM16 conversion while never mutating caller-owned audio.
        scaled = np.clip(samples, -1.0, 1.0)
        np.multiply(scaled, 32767.0, out=scaled)
        return scaled.astype("<i2").tobytes()

    def stream(self):
        return self.model.stream(language=self.language)

    def transcribe(self, audio: np.ndarray, terms=()) -> str:
        pcm = self.pcm16(audio)
        if not pcm:
            return ""
        whole = getattr(self.model, "transcribe_pcm", None)
        if whole is not None:  # полный проход по фразе точнее потокового
            return words_text(whole(pcm, self.language, terms))
        committed: list[str] = []
        try:
            with self.stream() as stream:
                for offset in range(0, len(pcm), PCM_CHUNK_BYTES):
                    events = stream.push(pcm[offset:offset + PCM_CHUNK_BYTES])
                    for event in events or ():
                        kind, text = event_text(event)
                        if kind == "commit" and text:
                            committed.append(text)
                for event in stream.finish() or ():
                    kind, text = event_text(event)
                    if kind == "commit" and text:
                        committed.append(text)
        except Exception as exc:
            raise RuntimeError(f"TinyASR распознавание завершилось ошибкой: {type(exc).__name__}: {exc}") from exc
        return " ".join(" ".join(committed).split())


class TinyASRLiveSession:
    """Persistent short-lived stream used to detect stop words during TTS playback."""

    def __init__(self, adapter: TinyASRAdapter):
        self.adapter = adapter
        self._manager: AbstractContextManager | None = None
        self._stream = None
        self._committed: list[str] = []
        self._partial = ""
        self._cached_text = ""

    def _ensure_open(self):
        if self._stream is None:
            self._manager = self.adapter.stream()
            self._stream = self._manager.__enter__()

    def push(self, audio_block: np.ndarray) -> str:
        pcm = self.adapter.pcm16(audio_block)
        if not pcm:
            return ""
        self._ensure_open()
        # A microphone block is 30 ms, well below TinyASR's one-second push limit.
        for event in self._stream.push(pcm) or ():
            kind, text = event_text(event)
            if kind == "commit" and text:
                self._committed.append(text)
                self._partial = ""
                self._cached_text = None
            elif kind == "partial" and text != self._partial:
                self._partial = text
                self._cached_text = None
        if self._cached_text is None:
            self._cached_text = " ".join(" ".join([*self._committed, self._partial]).split())
        return self._cached_text

    def close(self, *, flush: bool = False) -> str:
        if self._stream is None:
            return ""
        try:
            if flush:
                for event in self._stream.finish() or ():
                    kind, text = event_text(event)
                    if kind == "commit" and text:
                        self._committed.append(text)
                        self._cached_text = None
        finally:
            if self._manager is not None:
                self._manager.__exit__(None, None, None)
            self._manager = None
            self._stream = None
        result = " ".join(" ".join(self._committed).split())
        self._committed.clear()
        self._partial = ""
        self._cached_text = ""
        return result
