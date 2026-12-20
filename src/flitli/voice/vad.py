"""Tell speech from the room's own background noise (no microphone needed).

A fixed loudness level fails in real rooms: with a ceiling fan or street
noise it either cuts people off or never stops recording. SpeechGate instead
measures the background noise while nobody speaks and keeps updating it.
Audio counts as speech only when it is clearly louder than that noise, and a
recording starts only after a short run of speech. Steady noise, like a fan
that switches on, is learned as background, so it never keeps a recording open.

The gate works on 16-bit mono PCM in 10 ms frames and keeps time by counting
samples, never with a clock, so it gives the same answer on every computer.
mic.Recorder uses it to start and end a recording; anything else that has to
notice speech (for example stopping a spoken reply when the person talks)
can use it the same way: voice/barge.py does, giving the gate the level of
the reply's own echo so that flitli's voice coming back through the
microphone is not taken for the person.
"""

from __future__ import annotations

import array
import math
from collections import deque

from .audio import RATE

FRAME_MS = 10  # the gate decides once per frame
ONSET_MS = 90  # this much speech in a row starts a recording (a click or a knock is shorter)
RESUME_MS = 50  # after a pause, this much speech in a row means the person goes on (a click doesn't)
PREROLL_MS = 80  # audio kept from before the speech started, so the first word isn't cut
MARGIN_DB = 6.0  # speech is at least this much louder than the background noise
MIN_DB = -60.0  # and at least this loud (dB below full scale): a silent room isn't speech
LEARN_MS = 200  # with no noise level given, the first 200 ms only measure the room
STEADY_MS = 1000  # a sound this long that barely changes is background, not speech
STEADY_DB = 2.0  # "barely changes": its loudness varies less than this (standard deviation, dB)
QUIET_DB = 20 * math.log10(0.5 / 32768)  # loudness of digital silence (half a step of 16-bit audio), about -96

# How fast the noise level follows the room, per frame. It falls fast (a fan
# switched off), rises more slowly (speech itself never moves it), and
# rises fast when the sound is steady (a fan switched on).
FALL = 0.05  # about 200 ms
RISE = 0.02  # about 500 ms
RISE_STEADY = 0.05  # about 200 ms


def frame_db(samples: array.array) -> float:
    """Loudness of one frame of 16-bit samples, in dB below full scale."""
    if not samples:
        return QUIET_DB
    rms = math.sqrt(sum(s * s for s in samples) / len(samples))
    return 20 * math.log10(max(rms, 0.5) / 32768)


def _frames(pcm: bytes, rate: int) -> list[float]:
    step = max(1, rate * FRAME_MS // 1000)
    samples = array.array("h")
    samples.frombytes(pcm[: len(pcm) // 2 * 2])
    return [frame_db(samples[i : i + step]) for i in range(0, len(samples) - step + 1, step)]


def noise_floor(pcm: bytes, rate: int = RATE) -> float:
    """The background noise level of a whole clip, in dB: the loudness that
    the quietest tenth of its frames stay under."""
    levels = sorted(_frames(pcm, rate))
    return levels[len(levels) // 10] if levels else QUIET_DB


class SpeechGate:
    """Finds speech in a stream of 16-bit mono PCM, against the room's noise.

    Feed it audio in pieces of any size with `feed`. After that:
      started    True once a recording should start (ONSET_MS of speech in a row)
      start_byte where the recording starts in everything fed so far, PREROLL_MS
                 before the speech, so the first word is kept
      speaking   whether the last frame was speech
      quiet_s    seconds since the last speech, once started (audio time)
      floor_db   the background noise level it has measured

    Give `floor_db` when the noise level is already known (a whole clip, see
    noise_floor); without it the first LEARN_MS of audio is used to measure it.
    """

    def __init__(self, rate: int = RATE, floor_db: float | None = None) -> None:
        self.rate = rate
        self.step = max(1, rate * FRAME_MS // 1000)  # samples per frame
        self.floor_db = floor_db if floor_db is not None else QUIET_DB
        self._learn = 0 if floor_db is not None else LEARN_MS // FRAME_MS  # frames left to measure
        self._first = floor_db is None
        self._onset = max(1, ONSET_MS // FRAME_MS)
        self._resume = max(1, RESUME_MS // FRAME_MS)
        self._preroll = rate * PREROLL_MS // 1000  # samples
        self._recent: deque[float] = deque(maxlen=max(2, STEADY_MS // FRAME_MS))
        self._rest = b""
        self.frames = 0  # frames seen
        self.run = 0  # speech frames in a row
        self.speaking = False
        self.started = False
        self.start_byte = 0
        self._last = 0  # frames seen when speech last ended
        self._echo: float | None = None  # loudness the reply's own echo may reach, for this feed

    @property
    def quiet_s(self) -> float:
        """Seconds since the last speech (0 while speaking or before starting)."""
        if not self.started or self.speaking:
            return 0.0
        return (self.frames - self._last) * self.step / self.rate

    @property
    def steady(self) -> bool:
        """True when the last STEADY_MS has been one unchanging sound, like a fan."""
        return self._steady_mean() is not None

    def _steady_mean(self) -> float | None:
        """The loudness of the steady sound of the last STEADY_MS, or None."""
        recent = self._recent
        if len(recent) < recent.maxlen:
            return None
        mean = sum(recent) / len(recent)
        if sum((db - mean) ** 2 for db in recent) / len(recent) >= STEADY_DB * STEADY_DB:
            return None
        return mean

    def feed(self, pcm: bytes, echo_db: float | None = None) -> bool:
        """Add audio; True when a recording has started (now or before).

        `echo_db` is how loud flitli's own spoken reply may be in this audio
        (see barge.py): sound up to that level is taken for the echo, not
        for the person, and does not move the noise level either."""
        self._echo = echo_db
        data = self._rest + pcm
        size = self.step * 2
        whole = len(data) // size * size
        self._rest = data[whole:]
        samples = array.array("h")
        samples.frombytes(data[:whole])
        for i in range(0, len(samples), self.step):
            self._frame(frame_db(samples[i : i + self.step]))
        return self.started

    def _frame(self, db: float) -> None:
        self.frames += 1
        hum = self._steady_mean()  # a steady sound before this frame, like a fan
        self._recent.append(db)

        if self._learn:  # still measuring the room
            self._learn -= 1
            self.floor_db = db if self._first else min(self.floor_db, db)
            self._first = False
            return

        # this frame is that same steady sound, not someone talking over it
        steady = hum is not None and db < hum + STEADY_DB * 2
        echo = self._echo is not None and db <= self._echo
        speech = db >= MIN_DB and db > self.floor_db + MARGIN_DB and not steady and not echo
        if not speech:
            if self.speaking:
                self._last = self.frames - 1  # the speech ended before this frame
            self.speaking = False
            self.run = 0
            if echo:
                return  # the reply's own voice says nothing about the room
            rate = FALL if db < self.floor_db else RISE_STEADY if steady else RISE
            self.floor_db += (db - self.floor_db) * rate
            return
        self.run += 1
        if not self.started:
            if self.run >= self._onset:
                self.started = self.speaking = True
                first = self.frames - self.run  # frames before the run began
                self.start_byte = max(0, first * self.step - self._preroll) * 2
        elif self.run >= self._resume:
            self.speaking = True


def analyse(pcm: bytes, rate: int = RATE) -> SpeechGate:
    """Run a whole clip through a gate that knows the clip's noise level."""
    gate = SpeechGate(rate, floor_db=noise_floor(pcm, rate))
    gate.feed(pcm)
    return gate
