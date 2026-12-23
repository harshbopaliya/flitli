"""Barge-in: the person can talk over a spoken reply, as they would over
another person (#47). No microphone or speaker needed here.

A reply is played in short chunks (play_chunks), so it can stop between any
two of them, mid-sentence. While it plays, the microphone stays open and
BargeIn listens with vad.SpeechGate. The microphone also hears the reply
itself, from the speakers, so Echo keeps the loudness of what was just
played, and BargeIn measures how loud that comes back in the first moments
of the reply. Only sound clearly louder than that echo counts as the person
talking. Headphones remove the echo altogether.

Once the person talks over the reply, BargeIn sets the `stop` event (the
reply stops within one chunk) and keeps recording until they pause, so
their words can become the next task. Time is counted in audio samples, or
with a clock that a test can drive, never with sleeps.
"""

from __future__ import annotations

import array
import math
import threading
import time
from collections import deque
from typing import Callable

from .audio import RATE
from .vad import FRAME_MS, SpeechGate, frame_db

CHUNK_MS = 40  # a reply is handed to the speaker this much at a time, so it stops within 40 ms
ECHO_MS = 600  # the reply's own voice can still come back this long after it was handed over: a laptop's
# speaker and microphone buffers alone add 300 to 400 ms, Bluetooth more
LEAD_MS = 20  # and the sound card may play a chunk up to this long after it was handed over
LEARN_MS = 800  # the start of an audible reply measures how loud its echo is: the lag above, then some of it
DRIFT_DB = 0.2  # the measured echo grows at most this much per block, so a person starting to talk does not hide in it
ECHO_MARGIN_DB = 6.0  # the person must be this much louder than the echo
AUDIBLE_DB = -50.0  # a reply quieter than this (dB below full scale) leaves no echo worth guarding
MIN_COUPLING_DB = -30.0  # nor more than this much quieter: a laptop microphone's own noise suppression
# hides the echo at one moment and lets it through at the next
MAX_COUPLING_DB = 10.0  # the echo is never taken to be more than 10 dB louder than the reply
MAX_SECONDS = 29.5  # longest new task recorded over a reply (Sarvam's limit is 30 s)


def levels(pcm: bytes, rate: int) -> list[float]:
    """Loudness of each FRAME_MS frame of 16-bit mono `pcm`, in dB below full scale."""
    step = max(1, rate * FRAME_MS // 1000)
    samples = array.array("h")
    samples.frombytes(pcm[: len(pcm) // 2 * 2])
    return [frame_db(samples[i : i + step]) for i in range(0, len(samples), step)]


class Echo:
    """What the speaker has played and when, so the microphone side knows
    how loud flitli's own voice may come back. Safe to use from two threads."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self._frames: deque[tuple[float, float]] = deque()  # (when it plays, dB)
        self._lock = threading.Lock()

    def played(self, pcm: bytes, rate: int) -> None:
        """`pcm` (16-bit mono at `rate`) starts playing now."""
        now = self.clock()
        with self._lock:
            for i, db in enumerate(levels(pcm, rate)):
                self._frames.append((now + i * FRAME_MS / 1000, db))
            while self._frames and self._frames[0][0] < now - 2 * ECHO_MS / 1000:
                self._frames.popleft()

    def level(self, now: float | None = None) -> float | None:
        """The loudest the reply was in the last ECHO_MS (up to LEAD_MS ahead),
        or None when nothing audible played then."""
        now = self.clock() if now is None else now
        lo, hi = now - ECHO_MS / 1000, now + LEAD_MS / 1000
        with self._lock:
            loudest = max((db for when, db in self._frames if lo <= when <= hi), default=None)
        return loudest if loudest is not None and loudest >= AUDIBLE_DB else None


class BargeIn:
    """Follows the microphone while a reply is spoken, block by block.

    `feed` returns True once the person talks over the reply (and sets
    `stop`). After that it keeps the recording going: `finished()` says when
    they paused, and `audio()` is what they said, from just before they
    started, ready for speech-to-text.
    """

    def __init__(self, echo: Echo | None = None, stop: threading.Event | None = None, rate: int = RATE,
                 floor_db: float | None = None, silence_s: float = 1.0, max_seconds: float = MAX_SECONDS) -> None:
        self.gate = SpeechGate(rate, floor_db=floor_db)
        self.echo, self.stop, self.rate = echo, stop, rate
        self.silence_s, self.max_seconds = silence_s, max_seconds
        self.coupling: float | None = None  # how much louder (dB) the echo is than the reply played
        self._learn = LEARN_MS // FRAME_MS  # frames of audible reply left to measure the echo
        self._chunks: list[bytes] = []
        self._bytes = 0

    @property
    def cut_in(self) -> bool:
        """True once the person has talked over the reply."""
        return self.gate.started

    def echo_db(self) -> float | None:
        """How loud the reply's echo may be in the audio arriving now (None: no echo)."""
        ref = self.echo.level() if self.echo is not None else None
        if ref is None:
            return None
        if self._learn > 0 or self.coupling is None:
            return math.inf  # still measuring: nothing counts as the person yet
        return ref + self.coupling + ECHO_MARGIN_DB

    def feed(self, pcm: bytes) -> bool:
        """Add microphone audio; True once the person has talked over the reply."""
        self._chunks.append(pcm)
        self._bytes += len(pcm)
        ref = self.echo.level() if self.echo is not None else None
        if ref is not None and self._learn > 0:
            for db in levels(pcm, self.rate):
                if self._learn <= 0:
                    break
                self._learn -= 1
                self.coupling = db - ref if self.coupling is None else max(self.coupling, db - ref)
            self.coupling = max(MIN_COUPLING_DB, min(MAX_COUPLING_DB, self.coupling))
        elif ref is not None and not self.gate.started:
            # an echo that comes back a little louder than measured (a louder word, the
            # microphone turning itself up) moves the measure, instead of counting as the person
            loudest = max(levels(pcm, self.rate), default=ref + self.coupling)
            if loudest <= ref + self.coupling + ECHO_MARGIN_DB:
                self.coupling = min(MAX_COUPLING_DB, self.coupling + max(0.0, min(DRIFT_DB, loudest - ref - self.coupling)))
        was = self.gate.started
        self.gate.feed(pcm, self.echo_db())
        if self.gate.started and not was and self.stop is not None:
            self.stop.set()
        return self.gate.started

    def seconds(self) -> float:
        return self._bytes / 2 / self.rate

    def finished(self) -> bool:
        """True once the person who talked over the reply has paused (or at the time limit)."""
        if self.seconds() > self.max_seconds:
            return True
        return self.gate.started and self.gate.quiet_s > self.silence_s

    def audio(self) -> bytes:
        """What the person said over the reply, from just before they started (empty if nothing)."""
        if not self.gate.started:
            return b""
        return b"".join(self._chunks)[self.gate.start_byte :]


def play_chunks(pcm: bytes, rate: int, write: Callable[[bytes], object], stop: threading.Event | None = None,
                echo: Echo | None = None, chunk_ms: int = CHUNK_MS) -> int:
    """Play 16-bit mono `pcm` by handing `write` one short chunk at a time
    (a sound card's write blocks while the chunk plays). Stops before the
    next chunk once `stop` is set. Returns the number of samples played."""
    size = max(1, rate * chunk_ms // 1000) * 2
    played = 0
    for i in range(0, len(pcm) // 2 * 2, size):
        if stop is not None and stop.is_set():
            break
        chunk = pcm[i : i + size]
        if echo is not None:
            echo.played(chunk, rate)
        write(chunk)
        played += len(chunk) // 2
    return played
