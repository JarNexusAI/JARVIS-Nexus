"""Микрофон -> фразы -> текст. Единственный движок распознавания — TinyASR."""
from __future__ import annotations

import collections
import math
import os
import queue
import re
import time

import numpy as np
import sounddevice as sd

from . import voice, assistant_name as identity
from .endpoint_mode import resolve_phrase_end_mode
from .performance import record_latency
from .recognition_threads import resolve_thread_selection
from .tinyasr_adapter import TinyASRAdapter, TinyASRLiveSession

RATE, BLOCK = 16000, 480
BLOCK_DURATION_MS = BLOCK * 1000 / RATE
DEFAULT_PHRASE_END_SILENCE_MS = 3000
MAX_PHRASE_SECONDS = 30
_METER_EVERY_N_BLOCKS = 1  # 30 ms audio blocks -> about 33 visual meter updates/sec


def phrase_end_silence_blocks(duration_ms: int = DEFAULT_PHRASE_END_SILENCE_MS) -> int:
    """Return the number of audio blocks to keep listening after the last voiced block."""
    try:
        value = int(duration_ms)
    except (TypeError, ValueError):
        value = DEFAULT_PHRASE_END_SILENCE_MS
    value = max(500, min(6000, value))
    return max(1, int(math.ceil(value / BLOCK_DURATION_MS)))

STOP_WORDS = ("стоп", "хватит", "замолчи", "тихо", "достаточно", "остановись", "прекрати")
# Precompute the short FFT window and frequency-band ranges once, not on every
# 30 ms audio callback. This reduces allocations and CPU use in the hot path.
_METER_WINDOW = np.hanning(BLOCK).astype(np.float32)
_freq_edges = np.geomspace(80, 6000, 25) * 1024 / RATE
_METER_BANDS = tuple((max(0, int(a)), max(int(a) + 1, int(b))) for a, b in zip(_freq_edges, _freq_edges[1:]))
# Contiguous bands permit a single vectorized reduction instead of 24 Python
# slice/mean calls in the real-time meter callback. Keep the original path
# if a later frequency layout is not contiguous or exceeds the spectrum.
_METER_STARTS = np.asarray([a for a, _ in _METER_BANDS], dtype=np.intp)
_METER_WIDTHS = np.asarray([b - a for a, b in _METER_BANDS], dtype=np.float32)
_METER_STOP = _METER_BANDS[-1][1]
_METER_CONTIGUOUS = (len(_METER_BANDS) == 24
                     and all(0 <= a < b for a, b in _METER_BANDS)
                     and all(b == c for (_, b), (c, _) in zip(_METER_BANDS, _METER_BANDS[1:])))
_METER_STARTS.setflags(write=False)
_METER_WIDTHS.setflags(write=False)



def microphones():
    api = sd.default.hostapi
    return {
        d["name"]: i
        for i, d in enumerate(sd.query_devices())
        if d["max_input_channels"] > 0 and d["hostapi"] == api
    }


def adaptive_phrase_end_blocks(voiced_blocks: int, ceiling: int) -> int:
    """Short commands finish promptly; longer speech gets a longer pause allowance.
    Maintain the explicit configured ceiling and retain a fixed-mode fallback.
    """
    voiced_blocks = max(0, int(voiced_blocks))
    ceiling = max(1, int(ceiling))
    duration = voiced_blocks * BLOCK_DURATION_MS
    target_ms = 810 if duration <= 1500 else (1200 if duration <= 3600 else 1800)
    return min(ceiling, max(1, math.ceil(target_ms / BLOCK_DURATION_MS)))


def balanced_phrase_end_blocks(voiced_blocks: int, ceiling: int, resumed_pause_blocks: int = 0) -> int:
    """Conservative opt-in acoustic pause budget, not a completeness detector.

    Give short wake/command phrases 1.2 s and longer utterances 1.5/1.8 s.
    Once the speaker has actually resumed after a >=300 ms silence, allow
    that measured hesitation plus 450 ms, capped at 2.1 s and the user's
    configured ceiling. No ASR, semantic prediction or extra worker.
    """
    voiced=max(0,int(voiced_blocks))
    ceiling=max(1,int(ceiling))
    resumed=max(0,int(resumed_pause_blocks))
    duration=voiced*BLOCK_DURATION_MS
    base_ms=1200 if duration<=1500 else (1500 if duration<=3600 else 1800)
    grace_ms=min(2100,resumed*BLOCK_DURATION_MS+450) if resumed*BLOCK_DURATION_MS>=300 else 0
    return min(ceiling,max(1,math.ceil(max(base_ms,grace_ms)/BLOCK_DURATION_MS)))


def split(blocks, pause, adaptive=False, on_endpoint=None, *, balanced=False, on_activity=None,
          receipt_valid=None):
    """Режет поток на фразы. Порог сам подстраивается под тихий микрофон."""
    levels = collections.deque(maxlen=300)
    before = collections.deque(maxlen=10)
    buf, silence, voiced, resumed_pause = [], 0, 0, 0
    threshold, tick = 0.0012, 0
    scope=None
    def reset_scope(*,notify=True):
        nonlocal buf,silence,voiced,resumed_pause,threshold,tick,scope
        if notify and buf and on_activity is not None:on_activity("end")
        levels.clear();before.clear()
        buf,silence,voiced,resumed_pause=[],0,0,0
        threshold,tick,scope=.0012,0,None
    for packet in blocks:
        if receipt_valid is None:
            block=packet
        else:
            receipt,block=packet
            if not receipt_valid(receipt):
                reset_scope();continue
            if scope is not None and not receipt_valid(scope):reset_scope()
            if scope is None:scope=receipt
        level = float(np.abs(block).mean())
        # Learn the noise floor only while no utterance is active. Re-estimating
        # from a speech-containing window can raise the threshold above a quiet
        # speaker's level and incorrectly split one phrase into fragments.
        if not buf:
            levels.append(level)
            tick += 1
            # Re-estimate ambient noise 3 times/second, not on every audio block.
            if tick == 1 or tick % 10 == 0:
                threshold = max(float(np.percentile(levels, 10)) * 2.5, 0.0012)
        loud = level > threshold
        if not buf:
            before.append(block)
            if loud:
                buf, voiced = list(before), 1
                if on_activity is not None:on_activity("start")
            continue
        buf.append(block)
        if balanced and loud and silence:
            resumed_pause=max(resumed_pause,silence)
        silence = 0 if loud else silence + 1
        voiced += loud
        if loud and voiced==3 and on_activity is not None:on_activity("heard")
        # The adaptive mode shortens the silence window for compact commands.
        # Fixed mode preserves the configured pause; both retain the 30-second ceiling.
        if balanced:
            target=balanced_phrase_end_blocks(voiced,pause(),resumed_pause)
        else:
            target=adaptive_phrase_end_blocks(voiced, pause()) if adaptive else pause()
        if silence >= target or len(buf) > int(MAX_PHRASE_SECONDS * RATE / BLOCK):
            if on_activity is not None:on_activity("end")
            if voiced >= 3:
                audio = np.concatenate(buf)
                audio=audio * min(60, 0.6 / (np.abs(audio).max() + 1e-9))
                if receipt_valid is not None and not receipt_valid(scope):
                    reset_scope(notify=False);continue
                if on_endpoint is not None:
                    on_endpoint(silence * BLOCK_DURATION_MS)
                if receipt_valid is not None and not receipt_valid(scope):
                    reset_scope(notify=False);continue
                yield audio if receipt_valid is None else (scope,audio)
            buf, silence, resumed_pause = [], 0, 0
            before.clear()


def plain_words(text: str) -> str:
    """Нижний регистр без пунктуации: TinyASR расставляет точки и запятые."""
    return " ".join(re.findall(r"\w+", str(text).lower().replace("ё", "е")))


class OnsetLatch:
    """RAM-only single activity flag; never audio, text or action authority.

    A revocation swaps an object token (atomic assignment). Any concurrent
    earlier write retains its old token and can never become current again.
    """
    def __init__(self):
        self.epoch=object();self.slot=None
    def invalidate(self):
        self.epoch=object();self.slot=None
    @property
    def pending(self):
        slot=self.slot
        return slot is not None and slot[0] is self.epoch
    def transition(self,phase,scope):
        if phase=="end":
            self.invalidate();return
        epoch=self.epoch
        if phase=="start":
            self.slot=(epoch,scope,False) if scope is not None else None
        elif phase=="heard":
            slot=self.slot
            if slot is not None and slot[0] is epoch and scope is slot[1] and scope is not None and not slot[2]:
                self.slot=(epoch,scope,True)
            elif slot is None or slot[0] is not epoch or scope is not slot[1]:self.invalidate()
    def matches(self,scope):
        slot=self.slot
        return bool(slot is not None and slot[0] is self.epoch and scope is not None and slot[1] is scope)
    def active(self,scope):
        slot=self.slot
        return bool(slot is not None and slot[0] is self.epoch and scope is not None and slot[1] is scope and slot[2])


class Listener:
    def __init__(self, cfg, progress):
        progress("Загружаю TinyASR...", 0.18)
        selection = resolve_thread_selection(cfg, voice.opt, os.cpu_count())
        self.asr_threads = selection.threads
        self.asr_thread_mode = selection.mode
        self.asr_thread_source = selection.source
        try:
            self.tinyasr = TinyASRAdapter.load(
                language=str(cfg.get("tinyasr_language") or "ru"),
                threads=self.asr_threads,
                offline=bool(cfg.get("tinyasr_offline", False)),
                progress=progress,
            )
        except Exception as exc:
            raise RuntimeError(f"не удалось запустить TinyASR: {exc}") from exc
        self.backend = "tinyasr"
        self._tinyasr_watch = None
        self._watch_text = None
        self._watch_stop_words = ""
        self._watch_generation = None
        self._watch_audio = collections.deque(maxlen=40)
        self._watch_peaks = collections.deque(maxlen=self._watch_audio.maxlen)
        self._watch_echo = collections.deque(maxlen=40)
        self._watch_since_probe = 0

        self.q = queue.Queue(maxsize=24)
        self._onset=OnsetLatch();self.onset_scope=None
        # The host explicitly owns live microphone STOP admission.
        self.live_stop_scope=None
        # Pure host scalar/object receipt; no Qt or inference in capture.
        self.phrase_scope=None
        self._capture_stream=None
        self._stop_input_epoch=object()
        self._watch_input_receipt=None
        self.level, self.restart = 0, False
        try:
            self.phrase_end_silence_ms = int(cfg.get("phrase_end_silence_ms", DEFAULT_PHRASE_END_SILENCE_MS))
        except (TypeError, ValueError):
            self.phrase_end_silence_ms = DEFAULT_PHRASE_END_SILENCE_MS
        self.phrase_end_silence_blocks = phrase_end_silence_blocks(self.phrase_end_silence_ms)
        self.pause = self.phrase_end_silence_blocks
        # An explicit fixed override preserves the original pause behaviour.
        mode = resolve_phrase_end_mode(cfg, voice.opt, os.environ)
        self.adaptive_endpoint = mode == 'adaptive'
        self.balanced_endpoint = mode == 'adaptive_safe'
        self.last_error = ""
        self.peak, self.bands = .6, [0.0] * 24
        self._meter_counter = 0

    def analyze(self, block):
        """Low-allocation 24-band meter for the 30 ms audio callback."""
        spectrum = np.abs(np.fft.rfft(block * _METER_WINDOW, 1024))
        if _METER_CONTIGUOUS and _METER_STOP <= len(spectrum):
            sums = np.add.reduceat(spectrum[:_METER_STOP], _METER_STARTS)
            bands = np.asarray(sums / _METER_WIDTHS, dtype=np.float32)
        else:
            bands = np.fromiter((float(spectrum[a:b].mean()) for a, b in _METER_BANDS), dtype=np.float32, count=24)
        peak = max(float(bands.max()), self.peak * .995, .6)
        self.peak = peak
        self.bands = (np.clip(bands / peak - .04, 0, 1) ** .7).tolist()

    def clear(self):
        # GUI/host may clear while recognition owns a decoder. Revoke only
        # this receipt; the consumer closes the old watch on its own thread.
        self._stop_input_epoch=object()
        latch=getattr(self,"_onset",None)
        if latch is not None:latch.invalidate()
        with self.q.mutex:
            self.q.queue.clear()

    def capture_epoch_current(self,receipt):
        return (isinstance(receipt,tuple) and len(receipt)==2
                and receipt[0] is self._stop_input_epoch and not self.restart)

    def capture_receipt(self):
        epoch=self._stop_input_epoch
        provider=self.phrase_scope
        if self.restart or not callable(provider):return None
        scope=provider()
        if scope is None or epoch is not self._stop_input_epoch or self.restart:return None
        return epoch,scope

    def capture_current(self,receipt):
        if not self.capture_epoch_current(receipt):return False
        now=self.capture_receipt()
        if now is None or not self.capture_epoch_current(receipt):return False
        before,current=receipt[1],now[1]
        # Task generation, command epoch and device use exact value; the
        # wake-name identity is the exact captured object, not equality.
        return (before[:2]==current[:2] and before[2] is current[2]
                and before[3]==current[3] and before[4] is current[4]
                and before[5]==current[5])

    def _onset_event(self,phase):
        try:
            scope=self.onset_scope() if self.onset_scope is not None and phase!="end" else None
            self._onset.transition(phase,scope)
        except Exception:self._onset.invalidate()
    def onset_ticket(self):
        try:
            if not self._onset.pending or self.onset_scope is None:return None
            scope=self.onset_scope()
            if not self._onset.matches(scope):
                self._onset.invalidate();return None
            return scope if self._onset.active(scope) else None
        except Exception:
            self._onset.invalidate();return None
    def onset_active(self):return self.onset_ticket() is not None

    stopped_at, _hits = 0.0, 0

    def _close_watch(self):
        session, self._tinyasr_watch = self._tinyasr_watch, None
        self._hits = 0
        self._watch_text = None
        self._watch_stop_words = ""
        if session is not None:
            try:
                session.close(flush=False)
            except Exception as exc:
                print("прерывание TinyASR:", exc)

    def _reset_stop_audio(self):
        self._watch_generation = None
        self._watch_input_receipt = None
        self._watch_audio = collections.deque(maxlen=40)
        self._watch_peaks = collections.deque(maxlen=self._watch_audio.maxlen)
        self._watch_echo = collections.deque(maxlen=40)
        self._watch_since_probe = 0

    @staticmethod
    def _stop_phrase(heard, spoken):
        phrase = identity.stop_text(heard)
        words = phrase.split()
        if phrase in identity.STOP and phrase not in ("стоп", "стоп стоп"):
            return f" {phrase} " not in f" {identity.plain(spoken)} "
        # Ordinary speech/empty partials cannot stop the assistant. Avoid
        # normalizing the entire TTS echo window unless the transcript is
        # already an exact sequence of potential stop words.
        if not words or len(words) > 3 or any(w not in STOP_WORDS for w in words):
            return False
        echo = set(plain_words(spoken).split())
        return all(w not in echo for w in words)

    def _echo_guard(self, spoken):
        # A rolling ASR window can still contain the end of the prior TTS
        # chunk even after _reading has advanced to the next chunk.
        return " ".join([spoken or "", *self._watch_echo])

    def _live_stop_receipt(self):
        # No host lease means no decoding or microphone-driven cancellation.
        scope=getattr(self,"live_stop_scope",None)
        try:
            if not callable(scope):return None
            epoch=getattr(self,"_stop_input_epoch",None)
            person=identity.current
            host=scope()
            if (host is None or epoch is None or epoch is not self._stop_input_epoch
                    or person is not identity.current):return None
            return epoch,person,host
        except Exception:return None

    @staticmethod
    def _same_live_stop_input(left,right):
        return bool(left is not None and right is not None and left[0] is right[0]
                    and left[1] is right[1] and left[2]==right[2])

    def _live_stop_current(self,receipt):
        return self._same_live_stop_input(receipt,self._live_stop_receipt())

    def _retire_live_stop_watch(self):
        # Consumer-owned decoder only; GUI changes merely revoke its receipt.
        self._close_watch()
        self._reset_stop_audio()

    def _apply_live_stop(self, heard, generation, spoken, input_receipt=None):
        receipt=self._live_stop_receipt() if input_receipt is None else input_receipt
        if not self._live_stop_current(receipt):return False
        if (self._stop_phrase(heard, self._echo_guard(spoken)) and self._live_stop_current(receipt)
                and voice.stop_speaking(expected_event=generation)):
            self.stopped_at = time.time()
            callback = getattr(self, "on_live_stop", None)
            if callback and self._live_stop_current(receipt):
                callback()
            print("Voice stop accepted during speech")
            self._close_watch()
            self._reset_stop_audio()
            return True
        return False

    def watch(self, block, input_receipt=...):
        """Fast, bounded stop recognition independent of normal phrase endpoint."""
        receipt=self._live_stop_receipt() if input_receipt is ... else input_receipt
        if receipt is None or not self._live_stop_current(receipt):
            if self._watch_generation is not None or self._tinyasr_watch is not None:
                self._retire_live_stop_watch()
            return
        generation, text = voice.speech_snapshot()
        if generation is None:
            if self._watch_generation is not None or self._tinyasr_watch is not None:
                self._close_watch()
                self._reset_stop_audio()
            return
        # Any speech generation invalidates a visual onset candidate.
        latch=getattr(self,"_onset",None)
        if latch is not None and latch.pending:latch.invalidate()
        if (self._watch_generation is not generation or
                not self._same_live_stop_input(self._watch_input_receipt,receipt)):
            self._retire_live_stop_watch()
            self._watch_generation = generation
            self._watch_input_receipt = receipt
        if not self._live_stop_current(receipt):
            self._retire_live_stop_watch();return
        try:
            # feed() owns a fresh mono copy per block. Reduce each only once.
            block_peak = float(np.max(np.abs(block)))
            self._watch_audio.append(block)
            self._watch_peaks.append(block_peak)
            # The current TTS chunk is normally unchanged for dozens of
            # 30-ms blocks. Keep exactly the same echo entries, but tokenize
            # the chunk once until it changes or the watch resets.
            if text != self._watch_text:
                self._watch_text = text
                self._watch_stop_words = " ".join(w for w in plain_words(text).split() if w in STOP_WORDS or w in ("отмена", "отбой", "дальше", "я", "сам", "сама"))
            self._watch_echo.append(self._watch_stop_words)
            self._watch_since_probe += 1
            if not self._live_stop_current(receipt):
                self._retire_live_stop_watch();return
            if self._tinyasr_watch is None:
                self._tinyasr_watch = TinyASRLiveSession(self.tinyasr)
            # Normal phrase recognition already normalizes to .6. Apply a
            # bounded rolling gain here too so live stop words are not inaudible.
            peak = max(self._watch_peaks)
            gain = min(60., .6/(peak+1e-9))
            if not self._live_stop_current(receipt):
                self._retire_live_stop_watch();return
            text_now = self._tinyasr_watch.push(block * gain)
            if not self._live_stop_current(receipt):
                self._retire_live_stop_watch();return
            self._hits = self._hits + 1 if self._stop_phrase(text_now, self._echo_guard(text)) else 0
            if self._hits >= 2 and self._apply_live_stop(text_now, generation, text, receipt):
                return
            # Final recognition of a short rolling window is independent of
            # the user's 3 s endpoint and covers missing/live partial events.
            if self._watch_since_probe >= 24 and len(self._watch_audio) >= 24:
                self._watch_since_probe = 0
                if peak < .0012:
                    return
                audio = np.concatenate(self._watch_audio)
                self._close_watch()
                if not self._live_stop_current(receipt):
                    self._retire_live_stop_watch();return
                heard = self.quick(audio * gain)
                if not self._live_stop_current(receipt):
                    self._retire_live_stop_watch();return
                active, spoken = voice.speech_snapshot()
                if active is generation:
                    self._apply_live_stop(heard, generation, spoken, receipt)
        except Exception as exc:
            self.last_error = f"TinyASR stop monitor: {type(exc).__name__}"
            print("Voice stop monitor unavailable:", type(exc).__name__)
            self._close_watch()

    def phrases(self, device, *, stream_valid=None):
        stream=object()
        def feed(data, *_):
            if self._capture_stream is not stream:return
            receipt=self.capture_receipt()
            mono = data[:, 0]
            self.level = float(np.sqrt(np.mean(mono * mono)))
            # Audio blocks arrive every 30 ms. Update the lightweight meter once
            # per block (~33 fps); the UI interpolates its animation up to 60 fps.
            self._meter_counter += 1
            if self._meter_counter % _METER_EVERY_N_BLOCKS == 0:
                self.analyze(mono)
            if receipt is None:return
            block = mono.copy()
            if self._capture_stream is not stream or not self.capture_current(receipt):return
            try:
                self.q.put_nowait((receipt,block))
            except queue.Full:
                # Audio continuity is no longer known; revoke the old
                # pre-roll/phrase rather than stitching a gap into a command.
                if self._capture_stream is stream and self.capture_current(receipt):self.clear()

        def blocks():
            # Пустая очередь — нормальная ситуация: не объявляем микрофон
            # неисправным при тишине или переключении модели/устройства.
            while not self.restart and (stream_valid is None or stream_valid()):
                # Pin before dequeue so clear/off/on between dequeue and
                # watch cannot reinterpret that block as a new input owner.
                receipt=self._live_stop_receipt()
                try:
                    capture,block = self.q.get(timeout=3)
                except queue.Empty:
                    continue
                if not self.capture_current(capture):
                    self._retire_live_stop_watch()
                    yield None,None
                    continue
                self.watch(block,receipt)
                # Existing stop monitor is untouched. A playback interval
                # invalidates only the visual candidate, never final audio.
                if self._onset.pending:
                    try:
                        if voice.is_playing():self._onset.invalidate()
                    except Exception:self._onset.invalidate()
                if not self.capture_current(capture):
                    yield None,None
                    continue
                yield capture,block

        self.restart = False
        self.clear()
        # A muted/temporarily revoked scope drops packets without reopening
        # the stream in a hot loop. Only a changed physical device stops it.
        if stream_valid is not None and not stream_valid():return
        self._capture_stream=stream
        try:
            with sd.InputStream(
                device=device,
                samplerate=RATE,
                channels=1,
                blocksize=BLOCK,
                dtype="float32",
                callback=feed,
            ):
                yield from split(blocks(), lambda: self.pause, adaptive=self.adaptive_endpoint,
                                 on_endpoint=lambda ms: record_latency('voice_endpoint_wait', ms, True),
                                 balanced=getattr(self,"balanced_endpoint",False),on_activity=self._onset_event,
                                 receipt_valid=self.capture_current)
        finally:
            if self._capture_stream is stream:self._capture_stream=None
            self._onset.invalidate()

    def quick(self, audio, hints=""):
        """Распознаёт фразу целиком; результат окончательный."""
        terms = [t.strip() for t in str(hints).split(",") if t.strip()][:64]
        return self.tinyasr.transcribe(audio, terms)

    text = slow = quick

    @staticmethod
    def is_stop_transcript(audio, text):
        """Проверяет уже распознанную короткую фразу без повторного вызова TinyASR."""
        if len(audio) > RATE * 2.5:
            return False
        return identity.stop_text(text) in identity.STOP

    def is_stop(self, audio):
        """Независимое распознавание короткой фразы для остановки занятого сценария."""
        if len(audio) > RATE * 2.5:
            return False
        try:
            return self.is_stop_transcript(audio, self.quick(audio))
        except Exception:
            return False
