"""Always listening between tasks (#125, was #8): speak, and a task starts.

With the `always_listen` setting, `flitli live` keeps the microphone open
while nothing runs, so the person can just talk, the way they do in the
Skydive demo, without clicking the butterfly or pressing the shortcut first.

Ear decides what in that open microphone is a task. It works on 16-bit mono
PCM blocks of any size and keeps time by counting samples, never with a
clock, so the same audio always gives the same answer (tests feed it made-up
sound). By default submission waits for a complete utterance. With streaming
enabled, detected speech may leave the computer after MIN_SPEECH_S, including
the short lead-in, even if the sound is subsequently dropped:

- speech is told from the room's noise by vad.SpeechGate, so a ceiling fan,
  traffic or a click never opens a task;
- a cough or a one-word "hm" (less than MIN_SPEECH_S of sound) is dropped;
- a sound that stays on, like a fan or a mixer switched on, is dropped: by
  the end of it the room's noise level has risen to meet it (RISE_DB);
- the task ends after a pause of `silence_s`, or at `max_s`;
- while idle, only the last PREROLL_KEEP_S of audio is kept, so hours of
  listening use no memory and nothing older than that is ever sent.

The overlay stops feeding it (and calls `reset`) while a task runs, while
flitli speaks and for a moment after, so flitli never hears its own voice as
a new task. The microphone itself is opened by mic.listen_between_tasks.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from .audio import RATE
from .vad import SpeechGate

MIN_SPEECH_S = 0.5  # less sound than this (a cough, a knock, "hm") is not a task
PREROLL_KEEP_S = 0.3  # audio kept from before the speech while waiting, so the first word isn't cut
RESET_S = 2.0  # while nobody speaks, start a fresh gate this often (it remembers the room's noise)
MAX_S = 29.5  # the longest task (Sarvam's limit is 30 s per request)
RISE_DB = 6.0  # a "task" after which the room's noise is this much louder was a noise switched on


@dataclass
class Ear:
    """Finds whole spoken tasks in an always-open microphone.

    Feed it audio with `feed`; it returns the spoken task (PCM from just
    before the speech to the end of the pause) once one is heard, else None.
    `on_speech` is called once per task, when it has lasted MIN_SPEECH_S
    (live.py warms the model then: a cough never opens a paid session).
    `hearing` is True while someone is talking to it, for drawing.
    """

    rate: int = RATE
    silence_s: float = 1.0
    max_s: float = MAX_S
    min_speech_s: float = MIN_SPEECH_S
    on_speech: Callable[[], None] | None = None
    stream_factory: Callable | None = None
    uplink: object = field(default=None, init=False)
    completed: object = field(default=None, init=False)
    heard: int = field(default=0, init=False)  # tasks heard
    dropped: int = field(default=0, init=False)  # short sounds dropped (coughs, knocks)

    def __post_init__(self) -> None:
        self._floor: float | None = None  # the room's noise, kept across gates
        self._new_gate()

    def _new_gate(self, keep: bytes = b"") -> None:
        self._gate = SpeechGate(self.rate, floor_db=self._floor)
        self._audio = bytearray()
        self._told = False
        self._onset_floor: float | None = None  # the noise level when the speech started
        if keep:
            self._feed_gate(keep)

    def _feed_gate(self, pcm: bytes) -> None:
        self._audio += pcm
        self._gate.feed(pcm)

    @property
    def hearing(self) -> bool:
        return self._gate.started

    def _spoken_s(self) -> float:
        """Seconds from the start of the speech to the end of the last speech."""
        gate = self._gate
        start = (gate.start_byte // 2) / self.rate
        end = len(self._audio) // 2 / self.rate - gate.quiet_s
        return max(0.0, end - start)

    def feed(self, pcm: bytes) -> bytes | None:
        """Add microphone audio; the spoken task once one has ended, else None."""
        if not pcm:
            return None
        self._feed_gate(pcm)
        gate = self._gate
        self._floor = gate.floor_db if not gate._learn else self._floor
        if not gate.started:
            if gate.run == 0 and len(self._audio) // 2 > self.rate * RESET_S:
                keep = int(self.rate * PREROLL_KEEP_S) * 2
                self._new_gate(bytes(self._audio[-keep:]))
            return None
        if self._onset_floor is None:
            self._onset_floor = gate.floor_db
        spoken = self._spoken_s()
        if self.uplink:
            self.uplink.push(pcm)
        if not self._told and spoken >= self.min_speech_s:
            self._told = True
            try:
                self.uplink = self.stream_factory() if self.stream_factory else None
                if self.uplink:
                    self.uplink.push(bytes(self._audio[gate.start_byte:]))
                elif self.on_speech:
                    self.on_speech()
            except Exception:  # a warm-up that fails only loses the head start
                pass
        length = (len(self._audio) - gate.start_byte) // 2 / self.rate
        if gate.quiet_s < self.silence_s and length < self.max_s:
            return None
        task = bytes(self._audio[gate.start_byte:])
        rose = gate.floor_db > self._onset_floor + RISE_DB
        keep = int(self.rate * PREROLL_KEEP_S) * 2
        self._new_gate(bytes(self._audio[-keep:]) if gate.quiet_s >= PREROLL_KEEP_S else b"")
        if spoken < self.min_speech_s or rose:
            if self.uplink:
                self.uplink.cancel()
                self.uplink = None
            self.dropped += 1
            return None
        self.completed, self.uplink = self.uplink, None
        self.heard += 1
        return task

    def reset(self) -> None:
        """Forget anything half heard (a task started, or flitli is speaking).
        The room's noise level is kept."""
        if self.uplink:
            self.uplink.cancel()
            self.uplink = None
        self._new_gate()


REST_S = 1.2  # after flitli last spoke or worked, wait this long before listening again (its own echo)
IDLE_KINDS = ("idle", "listening", "done", "error")  # the butterfly's states in which nothing runs


def should_listen(on: bool, busy: bool, recording: bool, answering: bool, typing: bool,
                  kind: str, since_work_s: float) -> bool:
    """Whether the always-open microphone should be open now: the setting is
    on, no task runs, nothing else is recording or typed, flitli isn't
    speaking, and it stopped working or speaking at least REST_S ago."""
    return (on and not busy and not recording and not answering and not typing
            and kind in IDLE_KINDS and since_work_s >= REST_S)
