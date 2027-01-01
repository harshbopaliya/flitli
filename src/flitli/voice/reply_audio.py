"""The talker's own voice (#168): its spoken reply, played as it streams in.

Gemini Live's native-audio model and OpenAI Realtime answer in audio, with a
transcript of what they said. Flitli used to show the transcript and then
read it out again with a second text-to-speech call, which added a second or
more before anything was heard. Now the talker hands its audio to a
ReplyAudio as it arrives, and the first chunk can play at once.

ReplyAudio is filled on the talker's network thread (add, finish, cancel)
and read on the thread that plays it (stream). play_stream hands it to a
speaker in short chunks, like barge.play_chunks, so `stop` cuts it off
within one chunk and `echo` is told what was played. No audio device here."""

from __future__ import annotations

import re
import threading
import time
from typing import Callable, Iterator

from .barge import CHUNK_MS

RATE = 24000  # both live talkers send 16-bit mono PCM at 24 kHz
PREBUFFER_MS = 120  # play once this much has come (or all of it), so a slow network doesn't stutter at the start
_SENTENCE = re.compile(r"(?<=[!?।॥؟۔])\s*|(?<=[^\W\d]\.)\s+")  # not after "3." or "e.g" mid-word
STALL_S = 20.0  # no new audio for this long and the reply is not finished: give up on the rest


def rate_of(mime: str, default: int = RATE) -> int:
    """'audio/pcm;rate=24000' -> 24000."""
    for part in (mime or "").split(";"):
        key, _, value = part.strip().partition("=")
        if key.strip().lower() == "rate" and value.strip().isdigit():
            return int(value.strip())
    return default


class ReplyAudio:
    """One spoken reply from the talker, as 16-bit mono PCM chunks at `rate`.
    Safe to fill from one thread and read from another."""

    def __init__(self, rate: int = RATE, clock: Callable[[], float] = time.monotonic) -> None:
        self.rate, self.clock = rate, clock
        self._chunks: list[bytes] = []
        self._cond = threading.Condition()
        self.done = False  # no more audio will come
        self.cancelled = False  # dropped: the server cut it, or flitli no longer wants it
        self._claimed = False

    def add(self, pcm: bytes) -> None:
        if not pcm:
            return
        with self._cond:
            if self.done:
                return
            self._chunks.append(pcm)
            self._cond.notify_all()

    def finish(self) -> None:
        with self._cond:
            self.done = True
            self._cond.notify_all()

    def cancel(self) -> None:
        """Stop it: whatever plays it stops before its next chunk."""
        with self._cond:
            self.cancelled = self.done = True
            self._cond.notify_all()

    def claim(self) -> bool:
        """True for the first caller only: that one plays it."""
        with self._cond:
            if self._claimed:
                return False
            self._claimed = True
            return True

    @property
    def claimed(self) -> bool:
        with self._cond:
            return self._claimed

    @property
    def has_audio(self) -> bool:
        with self._cond:
            return bool(self._chunks) and not self.cancelled

    def pcm(self) -> bytes:
        with self._cond:
            return b"".join(self._chunks)

    def samples(self) -> int:
        with self._cond:
            return sum(len(c) for c in self._chunks) // 2

    def wait(self, timeout: float | None = None) -> bool:
        """Wait until it is finished (or cancelled). True if it is."""
        with self._cond:
            return self._cond.wait_for(lambda: self.done, timeout)

    def stream(self, stop: threading.Event | None = None, prebuffer_ms: int = PREBUFFER_MS,
               stall_s: float = STALL_S) -> Iterator[bytes]:
        """The audio as it arrives, from the start, until it is finished,
        cancelled or `stop` is set. Starts once `prebuffer_ms` has come."""
        i = 0
        started = False
        need = self.rate * prebuffer_ms // 1000 * 2
        last = self.clock()
        while True:
            with self._cond:
                while True:
                    if self.cancelled or (stop is not None and stop.is_set()):
                        return
                    ready = len(self._chunks) > i
                    if ready and (started or self.done or sum(len(c) for c in self._chunks[i:]) >= need):
                        break
                    if self.done and not ready:
                        return
                    if self.clock() - last > stall_s:
                        return
                    self._cond.wait(0.02)
                batch, i = self._chunks[i:], len(self._chunks)
            started = True
            last = self.clock()
            for chunk in batch:
                yield chunk


class Revoiced(ReplyAudio):
    """The talker's words in Flitli's own voice, sentence by sentence as they
    are written, so a talker with a voice of its own and the text-to-speech
    that reads every other line don't sound like two people. `make(text)`
    returns one sentence as (pcm, rate); it runs on this reply's own thread."""

    def __init__(self, make: Callable[[str], tuple[bytes, int]]) -> None:
        super().__init__(RATE)
        self._make = make
        self._words, self._text_done, self._thread = "", False, None
        self._queue: list[str] = []

    def write(self, text: str) -> None:
        """More of its words: each finished sentence is made into speech now."""
        self._words += text
        parts = _SENTENCE.split(self._words)
        self._words = parts.pop()
        if self._words.rstrip().endswith(".") and not self._words.rstrip()[:-1].endswith(tuple("0123456789")):
            parts.append(self._words)  # a full stop at the end of what has come: don't wait for the next word
            self._words = ""
        self._say(" ".join(p.strip() for p in parts if p.strip()))

    def _say(self, sentence: str) -> None:
        if not sentence.strip():
            return
        with self._cond:
            self._queue.append(sentence.strip())
            self._cond.notify_all()
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()

    def finish(self) -> None:
        """No more words; it is done once the last of them has been made."""
        self._say(self._words)
        self._words = ""
        with self._cond:
            self._text_done = True
            self._cond.notify_all()
        if self._thread is None:
            super().finish()

    def _run(self) -> None:
        from .audio import resample

        try:
            while True:
                with self._cond:
                    self._cond.wait_for(lambda: self._queue or self._text_done or self.cancelled)
                    if self.cancelled or not self._queue:
                        return
                    sentence = self._queue.pop(0)
                pcm, rate = self._make(sentence)
                self.add(resample(pcm, rate, self.rate))
        except Exception:  # the words are on screen
            pass
        finally:
            super().finish()


def play_stream(reply: ReplyAudio, write: Callable[[bytes], object], stop: threading.Event | None = None,
                echo=None, chunk_ms: int = CHUNK_MS) -> int:
    """Hand `reply` to `write` (a sound card's blocking write) in chunks of
    `chunk_ms` as it streams in. Stops before the next chunk once `stop` is
    set or the reply is cancelled. Returns the number of samples played."""
    size = max(1, reply.rate * chunk_ms // 1000) * 2
    played = 0
    held = b""

    def out(piece: bytes) -> bool:
        nonlocal played
        if reply.cancelled or (stop is not None and stop.is_set()):
            return False
        if echo is not None:
            echo.played(piece, reply.rate)
        write(piece)
        played += len(piece) // 2
        return True

    for chunk in reply.stream(stop):
        held += chunk
        while len(held) >= size:
            piece, held = held[:size], held[size:]
            if not out(piece):
                return played
    held = held[: len(held) // 2 * 2]
    if held:
        out(held)
    return played
