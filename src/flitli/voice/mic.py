"""Record one spoken task from the microphone (needs the `voice` extra)."""

from __future__ import annotations

import array
import math
import os
import queue
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable

from .audio import RATE
from .vad import SpeechGate, analyse

MAX_SECONDS = 29.5  # Sarvam's limit per request is 30 s
muted = threading.Event()  # live input gate, independent of speech playback
SILENCE_MS = 750  # a pause this long ends what you said (was 1000, before that 1.3 s); pause_ms or FLITLI_SILENCE_MS changes it
FAST_PAUSE_MS = 700  # with speed "fast"; 500 ms cut people off between two words
EARLY_S = 0.35  # a pause this long sends the audio so far to hooks.pause
EARLY_MAX = 3  # most early looks per recording (each one may cost a speech-to-text call)


def _ms(value) -> int | None:
    """A pause in ms from a setting, or None when it is not set or not a number."""
    try:
        ms = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return ms if ms > 0 else None


def _pause_ms(cfg=None) -> int:
    """How long a pause ends what the person said, in ms: FLITLI_SILENCE_MS,
    then the pause_ms setting (config.toml, FLITLI_PAUSE_MS or --pause-ms),
    then the default for the speed setting. Kept between 300 ms (cuts people
    off) and 5000 ms."""
    ms = _ms(os.environ.get("FLITLI_SILENCE_MS")) or _ms(getattr(cfg, "pause_ms", None))
    if ms is None:
        ms = FAST_PAUSE_MS if getattr(cfg, "speed", "") == "fast" else SILENCE_MS
    return min(5000, max(300, ms))


def silence_s(cfg=None) -> float:
    """Seconds of quiet after speech that end a recording (see _pause_ms)."""
    return _pause_ms(cfg) / 1000


def turn_silence(cfg):
    """The pause that ends a turn in flitli live: the same setting, with or
    without --stream-input."""
    return silence_s(cfg)


def level(raw: bytes) -> float:
    """Loudness of 16-bit PCM, 0..1, for drawing (speech is found by vad.SpeechGate)."""
    samples = array.array("h")
    samples.frombytes(raw[: len(raw) // 2 * 2])
    rms = math.sqrt(sum(s * s for s in samples) / max(len(samples), 1))
    return min(1.0, rms / 2500)


def trailing_silence(pcm: bytes, rate: int = RATE, floor_db: float | None = None) -> float:
    """Seconds of quiet at the end of `pcm` (how long ago the speaker stopped).
    Quiet means no speech above the room's noise, measured from the clip
    itself unless `floor_db` is given."""
    if not rate:
        return 0.0
    gate = _gate(pcm, rate, floor_db)
    return gate.quiet_s if gate.started else len(pcm) // 2 / rate


def has_speech(pcm: bytes, rate: int = RATE, floor_db: float | None = None) -> bool:
    """True when `pcm` holds speech above the room's noise (a click or a
    steady fan doesn't count), measured from the clip unless `floor_db` is given."""
    return bool(pcm) and _gate(pcm, rate, floor_db).started


def _gate(pcm: bytes, rate: int, floor_db: float | None) -> SpeechGate:
    if floor_db is None:
        return analyse(pcm, rate)
    gate = SpeechGate(rate, floor_db=floor_db)
    gate.feed(pcm)
    return gate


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
    """Follows one recording, block by block (no microphone needed): when it
    starts, when it is quiet, and when to take an early look.

    Speech is found by vad.SpeechGate against the room's own noise, and time
    is counted in audio, so the same audio always gives the same events.
    """

    def __init__(self, early_s: float = EARLY_S, early_max: int = EARLY_MAX, rate: int = RATE) -> None:
        self.gate = SpeechGate(rate)
        self.early_s, self.early_left = early_s, early_max
        self._paused = True

    @property
    def started(self) -> bool:
        return self.gate.started

    @property
    def quiet_s(self) -> float:
        """Seconds of quiet since the last speech (0 before anyone spoke)."""
        return self.gate.quiet_s

    def feed(self, pcm: bytes) -> str:
        """'start' when speech starts, 'pause' once per short pause, else ''."""
        was = self.gate.started
        self.gate.feed(pcm)
        if not self.gate.started:
            return ""
        if not was:
            self._paused = False
            return "start"
        if self.gate.speaking:
            self._paused = False
            return ""
        if not self._paused and self.early_left > 0 and self.gate.quiet_s >= self.early_s:
            self._paused = True
            self.early_left -= 1
            return "pause"
        return ""

    def audio(self, pcm: bytes) -> bytes:
        """The recording in `pcm` (everything fed so far): from just before the
        speech started, or empty when nobody spoke."""
        return pcm[self.gate.start_byte:] if self.gate.started else b""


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
    Speech is told from the room's noise by vad.SpeechGate; the recording
    starts just before the speech, not when the microphone opened.
    """

    WAIT_S = 8.0

    def __init__(self, max_seconds: float = MAX_SECONDS, wait_seconds: float = WAIT_S,
                 stream_factory=None, silence=None) -> None:
        try:
            import sounddevice
        except ImportError:
            raise RuntimeError('the microphone needs the voice extra: pip install -e ".[voice]"') from None
        self.level = 0.0
        self.max_seconds, self.wait_seconds = max_seconds, wait_seconds
        self.silence_s = silence_s() if silence is None else silence
        self.stream_factory, self.uplink = stream_factory, None
        self._vad = Vad(early_s=min(EARLY_S, self.silence_s / 2))
        self._chunks: list[bytes] = []
        self._started = time.monotonic()
        self._stream = sounddevice.RawInputStream(samplerate=RATE, channels=1, dtype="int16",
                                                  blocksize=RATE // 20, callback=self._on_audio)
        self._stream.start()

    def _on_audio(self, data, frames, when, status) -> None:
        if muted.is_set():
            return
        raw = bytes(data)
        self._chunks.append(raw)
        self.level = level(raw)
        event = self._vad.feed(raw)
        if event == "start":
            self.uplink = self.stream_factory() if self.stream_factory else None
            if self.uplink:
                self.uplink.push(self._vad.audio(b"".join(self._chunks)))
            else:
                _fire(hooks.speech)
        elif self.uplink:
            self.uplink.push(raw)
        elif event == "pause":
            _fire(hooks.pause, self._vad.audio(b"".join(self._chunks)))

    def finished(self) -> str:
        if time.monotonic() - self._started > self.max_seconds:
            return "long"
        if self._vad.started and self._vad.quiet_s > self.silence_s:
            return "pause"
        if not self._vad.started and time.monotonic() - self._started > self.wait_seconds:
            return "silent"
        return ""

    def stop(self, submit=False) -> bytes:
        """The recording so far, from just before the speech (empty when nobody spoke)."""
        self._stream.stop()
        self._stream.close()
        if self.uplink and not submit:
            self.uplink.cancel()
        return self._vad.audio(b"".join(self._chunks))


def overhear(cut, until: threading.Event) -> None:  # pragma: no cover - needs a microphone
    """Feed the microphone to `cut` (a barge.BargeIn) while a reply plays.
    Returns once `until` is set, or, if the person talked over the reply,
    once they pause."""
    import sounddevice

    blocks: queue.Queue[bytes] = queue.Queue()
    with sounddevice.RawInputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=RATE // 20,
                                    callback=lambda data, frames, when, status: blocks.put(
                                        bytes(len(data)) if muted.is_set() else bytes(data))):
        while True:
            try:
                cut.feed(blocks.get(timeout=0.1))
            except queue.Empty:
                pass
            if cut.cut_in:
                if cut.finished():
                    return
            elif until.is_set():
                return


def follow(feed: Callable[[bytes], None], until: threading.Event) -> None:  # pragma: no cover - needs a microphone
    """Feed the microphone to `feed` (voice.session.Link.feed) in short blocks
    until `until` is set: the whole task, with stay_connected."""
    import sounddevice

    blocks: queue.Queue[bytes] = queue.Queue()
    with sounddevice.RawInputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=RATE // 20,
                                    callback=lambda data, frames, when, status: blocks.put(
                                        b"" if muted.is_set() else bytes(data))):
        while not until.is_set():
            try:
                feed(blocks.get(timeout=0.1))
            except queue.Empty:
                feed(b"")  # still lets an idle session close


class EarStream:  # pragma: no cover - needs a microphone
    """The always-open microphone between tasks (#125): feeds an ear.Ear and
    calls `on_task(pcm)` (on the audio thread) for each spoken task it hears.
    `level` (0..1) is the current loudness, for drawing."""

    def __init__(self, ear, on_task: Callable[[bytes], None]) -> None:
        try:
            import sounddevice
        except ImportError:
            raise RuntimeError('the microphone needs the voice extra: pip install -e ".[voice]"') from None
        self.ear, self.on_task, self.level = ear, on_task, 0.0
        self._stream = sounddevice.RawInputStream(samplerate=RATE, channels=1, dtype="int16",
                                                  blocksize=RATE // 20, callback=self._on_audio)
        self._stream.start()

    def _on_audio(self, data, frames, when, status) -> None:
        if muted.is_set():
            return
        raw = bytes(data)
        self.level = level(raw)
        task = self.ear.feed(raw)
        if task:
            self.on_task(task)

    def close(self) -> None:
        self._stream.stop()
        self._stream.close()
        self.ear.reset()
