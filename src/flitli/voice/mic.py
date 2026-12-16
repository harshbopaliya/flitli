"""Record one spoken task from the microphone (needs the `voice` extra)."""

from __future__ import annotations

import array
import math
import sys
import threading
import time

from .audio import RATE

MAX_SECONDS = 29.5  # Sarvam's limit per request is 30 s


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
    at the time limit, or '' while recording.
    """

    SILENCE_S, WAIT_S = 1.3, 8.0

    def __init__(self, max_seconds: float = MAX_SECONDS, wait_seconds: float = WAIT_S) -> None:
        try:
            import sounddevice
        except ImportError:
            raise RuntimeError('the microphone needs the voice extra: pip install -e ".[voice]"') from None
        self.level = 0.0
        self.max_seconds, self.wait_seconds = max_seconds, wait_seconds
        self._chunks: list[bytes] = []
        self._started = time.monotonic()
        self._spoke_at = 0.0
        self._stream = sounddevice.RawInputStream(samplerate=RATE, channels=1, dtype="int16",
                                                  blocksize=RATE // 20, callback=self._on_audio)
        self._stream.start()

    def _on_audio(self, data, frames, when, status) -> None:
        raw = bytes(data)
        self._chunks.append(raw)
        samples = array.array("h")
        samples.frombytes(raw)
        rms = math.sqrt(sum(s * s for s in samples) / max(len(samples), 1))
        self.level = min(1.0, rms / 2500)
        if self.level > 0.12:
            self._spoke_at = time.monotonic()

    def finished(self) -> str:
        now = time.monotonic()
        if now - self._started > self.max_seconds:
            return "long"
        if self._spoke_at and now - self._spoke_at > self.SILENCE_S:
            return "pause"
        if not self._spoke_at and now - self._started > self.wait_seconds:
            return "silent"
        return ""

    def stop(self) -> bytes:
        """The recording so far (empty when nobody spoke)."""
        self._stream.stop()
        self._stream.close()
        return b"".join(self._chunks) if self._spoke_at else b""
