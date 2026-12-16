"""Record one spoken task from the microphone (needs the `voice` extra)."""

from __future__ import annotations

import array
import math
import os
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable

from .audio import RATE

MAX_SECONDS = 29.5  # Sarvam's limit per request is 30 s
LOUD = 0.12  # loudness (0..1) that counts as speech
SILENCE_MS = 1000  # a pause this long ends the task (was 1.3 s); FLITLI_SILENCE_MS changes it
EARLY_S = 0.35  # a pause this long sends the audio so far to hooks.pause
EARLY_MAX = 3  # most early looks per recording (each one may cost a speech-to-text call)


def silence_s() -> float:
    """Seconds of quiet after speech that end a recording. FLITLI_SILENCE_MS,
    kept between 300 ms (cuts people off) and 5000 ms."""
    try:
        ms = int(os.environ.get("FLITLI_SILENCE_MS", "") or SILENCE_MS)
    except ValueError:
        ms = SILENCE_MS
    return min(5000, max(300, ms)) / 1000


def level(raw: bytes) -> float:
    """Loudness of 16-bit PCM, 0..1."""
    samples = array.array("h")
    samples.frombytes(raw[: len(raw) // 2 * 2])
    rms = math.sqrt(sum(s * s for s in samples) / max(len(samples), 1))
    return min(1.0, rms / 2500)


def _quiet_bytes(pcm: bytes, rate: int, block_s: float = 0.05) -> int:
    step = max(2, int(rate * block_s) * 2)
    end = len(pcm) // 2 * 2
    quiet = 0
    while end > 0:
        start = max(0, end - step)
        if level(pcm[start:end]) > LOUD:
            break
        quiet += end - start
        end = start
    return quiet


def trailing_silence(pcm: bytes, rate: int = RATE) -> float:
    """Seconds of quiet at the end of `pcm` (how long ago the speaker stopped)."""
    return _quiet_bytes(pcm, rate) / (2 * rate) if rate else 0.0


def has_speech(pcm: bytes, rate: int = RATE) -> bool:
    """True when any part of `pcm` is loud enough to be speech."""
    return _quiet_bytes(pcm, rate) < len(pcm) // 2 * 2


@dataclass
class Hooks:
    """Called while someone is talking, on their own thread, so the next step
    can start early. live.py sets them; both are optional."""

    speech: Callable[[], None] | None = None  # someone started talking
    pause: Callable[[bytes], None] | None = None  # a short pause: the audio so far


hooks = Hooks()


def _fire(fn: Callable | None, *args) -> None:
    if fn is None:
        return

    def run() -> None:
        try:
            fn(*args)
        except Exception:  # an early start that fails only loses the head start
            pass

    threading.Thread(target=run, daemon=True).start()


class Vad:
    """Tells speech from quiet, one block at a time (no microphone needed)."""

    def __init__(self, early_s: float = EARLY_S, early_max: int = EARLY_MAX) -> None:
        self.spoke_at = 0.0
        self.early_s, self.early_left = early_s, early_max
        self._paused = True

    def feed(self, loudness: float, now: float) -> str:
        """'start' at the first speech, 'pause' once per short pause, else ''."""
        if loudness > LOUD:
            first = not self.spoke_at
            self.spoke_at, self._paused = now, False
            return "start" if first else ""
        if not self._paused and self.early_left > 0 and now - self.spoke_at >= self.early_s:
            self._paused = True
            self.early_left -= 1
            return "pause"
        return ""


def record_until_enter(max_seconds: float = MAX_SECONDS) -> bytes:  # pragma: no cover - needs a microphone
    try:
        import sounddevice
    except ImportError:
        raise SystemExit('the microphone needs the voice extra: pip install -e ".[voice]"') from None
    chunks: list[bytes] = []
    finished = threading.Event()

    def on_audio(data, frames, when, status) -> None:
        chunks.append(bytes(data))

    def wait_for_enter() -> None:
        sys.stdin.readline()
        finished.set()

    print(f"Listening... speak, then press Enter (up to {int(max_seconds)} seconds).", flush=True)
    with sounddevice.RawInputStream(samplerate=RATE, channels=1, dtype="int16", callback=on_audio):
        threading.Thread(target=wait_for_enter, daemon=True).start()
        finished.wait(max_seconds)
    return b"".join(chunks)


class Recorder:  # pragma: no cover - needs a microphone
    """Records from the microphone until the speaker pauses.

    `level` (0..1) is the current loudness, for drawing. `finished()` says why
    it should stop: 'pause' after speech, 'silent' when nobody spoke, 'long'
    at the time limit, or '' while recording. While recording it calls
    `hooks.speech` when talking starts and `hooks.pause` at short pauses.
    """

    WAIT_S = 8.0

    def __init__(self, max_seconds: float = MAX_SECONDS, wait_seconds: float = WAIT_S) -> None:
        try:
            import sounddevice
        except ImportError:
            raise RuntimeError('the microphone needs the voice extra: pip install -e ".[voice]"') from None
        self.level = 0.0
        self.max_seconds, self.wait_seconds = max_seconds, wait_seconds
        self.silence_s = silence_s()
        self._vad = Vad(early_s=min(EARLY_S, self.silence_s / 2))
        self._chunks: list[bytes] = []
        self._started = time.monotonic()
        self._stream = sounddevice.RawInputStream(samplerate=RATE, channels=1, dtype="int16",
                                                  blocksize=RATE // 20, callback=self._on_audio)
        self._stream.start()

    def _on_audio(self, data, frames, when, status) -> None:
        raw = bytes(data)
        self._chunks.append(raw)
        self.level = level(raw)
        event = self._vad.feed(self.level, time.monotonic())
        if event == "start":
            _fire(hooks.speech)
        elif event == "pause":
            _fire(hooks.pause, b"".join(self._chunks))

    def finished(self) -> str:
        now = time.monotonic()
        spoke_at = self._vad.spoke_at
        if now - self._started > self.max_seconds:
            return "long"
        if spoke_at and now - spoke_at > self.silence_s:
            return "pause"
        if not spoke_at and now - self._started > self.wait_seconds:
            return "silent"
        return ""

    def stop(self) -> bytes:
        """The recording so far (empty when nobody spoke)."""
        self._stream.stop()
        self._stream.close()
        return b"".join(self._chunks) if self._vad.spoke_at else b""
