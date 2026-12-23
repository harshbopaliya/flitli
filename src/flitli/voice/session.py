"""One voice session kept open for a whole task, so the person can talk to
flitli while it works (#48). No microphone or network needed here.

Normally the voice layer connects only while the person speaks a task. With
stay_connected, one Gemini Live or OpenAI Realtime session stays open from
the first word of a task to its final reply:

    the task itself      heard through the session (Link.hear_now)
    each step            sent to the session as a short note (Link.note), so
                         the model can answer "what are you doing now?"
    speech mid-task      the onset lock (OnsetLock) holds the next step the
                         moment the person starts talking, until their words
                         are known. Then:
                           only "ruko", "bas" or "stop"   the task stops
                           a question about the work      the session's model
                                                          answers it aloud and
                                                          the task goes on
                           anything else                  a correction, handed
                                                          to the running task

Audio goes to the session only while the person speaks (vad.SpeechGate finds
the speech on this computer), because both providers bill by audio time. The
session also closes after IDLE_S with nobody speaking, and is renewed before
the provider's own limit on its length (MAX_SESSION_S); the step notes are
sent again when a new one opens. Esc, or the end of the task, closes it.

Provider limits checked on 2026-12-19:
  Gemini Live   a connection lasts about 10 minutes (a goAway message comes
                first); an audio-only session is limited to 15 minutes without
                context compression. Concurrent sessions depend on the
                project's usage tier.
  OpenAI        a Realtime session lasts at most 60 minutes.
"""

from __future__ import annotations

import asyncio
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable

from .. import languages
from . import usage
from .audio import RATE
from .vad import SpeechGate

IDLE_S = 120.0  # nobody spoke for this long: close the session (stay_connected's session_idle_s)
# Renew a session before the provider ends it (see the limits above).
MAX_SESSION_S = {"gemini-live": 9 * 60.0, "openai-live": 55 * 60.0}
MAX_SPEECH_S = 29.5  # longest one thing said mid-task
HOLD_MAX_S = 60.0  # a step is never held longer than this, even if the session hangs
NOTES_KEPT = 12  # step notes sent again when a session is renewed
KEEP_S = 2.0  # audio kept before anyone speaks (the gate's preroll needs far less)
WAIT_S = 30.0  # longest wait for the session to understand one thing said

# A whole sentence of only these words means stop (#48: ruko, bas or stop).
STOP_WORDS = frozenset({
    "ruko", "ruk", "ruko ruko", "bas", "stop", "रुको", "रुक", "बस", "स्टॉप",
    "રુકો", "રોકો", "બસ", "સ્ટોપ", "थांबा", "থামো", "ஸ்டாப்",
    "થોભો", "બંધ", "थांब", "रोकिए", "रोक्नुहोस्", "थांबय", "रुक्को",
    "থামুন", "ৰওক", "ਰੁਕੋ", "ਰੋਕੋ", "ରୁହ", "ଅଟକ",
    "నిలిపివేయి", "ఆపు", "ఆగు", "ನಿಲ್ಲಿಸಿ", "ನಿಲ್ಲು", "നിർത്തൂ", "നിർത്തുക",
    "நிறுத்து", "நிறுத்துங்கள்", "رکو", "روکو", "بس", "اسٹاپ", "اسٽاپ",
    "স্টপ", "സ്റ്റോപ്പ്", "ಸ್ಟಾಪ್", "స్టాప్", "ଷ୍ଟପ୍", "ਸਟਾਪ", "ꯁ꯭ꯇꯣꯞ", "ᱥᱴᱚᱯ",
})


def _words(text: str) -> list[str]:
    # split on spaces and punctuation only: Indian scripts' vowel signs are not word characters
    return [w for w in re.split(r"[\s.,!?;:।॥،۔؟\"'“”‘’()…-]+", (text or "").lower()) if w]


def is_stop(text: str) -> bool:
    """True when the sentence is nothing but ruko, bas or stop (any number of times)."""
    words = _words(text)
    return bool(words) and all(w in STOP_WORDS for w in words)


@dataclass
class Heard:
    """One thing the person said, as the session understood it."""

    text: str
    language: str = ""
    reply: str = ""  # the session model's answer; "OK" when it was not a question
    calls: list = field(default_factory=list)  # a talker's tool calls (lanes.Call), #125
    audio: object = None  # the talker's own spoken reply (reply_audio.ReplyAudio), #168; None: none came
    transcript_at: float = field(default=0.0, compare=False)
    first_token_at: float = field(default=0.0, compare=False)
    deferred: bool = False  # try an exact local action before asking for a reply


def kind(heard: Heard) -> str:
    """'stop', 'question' (the session answered it), 'correction', or '' (nothing heard)."""
    if not heard.text.strip():
        return ""
    if is_stop(heard.text):
        return "stop"
    reply = heard.reply.strip().strip(".!").strip()
    if reply and reply.upper() != "OK":
        return "question"
    return "correction"


def instruction(language: str = "") -> str:
    """What the session's model is told once, when it opens."""
    lang = languages.name(language) if language else "the language the user speaks"
    return (
        "You are the voice of Flitli, an agent that is doing a task on the user's computer. You never do the "
        "task yourself and never take actions. Notes that start with [step] tell you what Flitli is doing; "
        "do not reply to them. When the user asks a question about the task (what is happening, how far it is, "
        f"what you just did), answer it in one or two short sentences in {lang}, using only the notes; "
        "say a file or folder by its name and the folder it is in, never a full path. "
        "For anything else the user says (a change, a correction, an instruction or a stop), reply with exactly: OK"
    )


def note_text(step: str) -> str:
    return f"[step] {step}"


REFUSED_CODES = (1007, 1008)  # the server closed because it won't take what was sent (settings, model)
REFUSED_WORDS = ("not supported by the model", "invalid frame payload", "is not found for api version",
                 "did not start")


def refused(exc: BaseException) -> bool:
    """True when a live voice server refused flitli's session itself (its
    settings or its model), as opposed to a network drop or a busy server:
    trying the same talker again would fail the same way (#157)."""
    seen = 0
    while exc is not None and seen < 5:
        for attr in ("rcvd", "sent"):  # websockets' ConnectionClosed: the close frame
            frame = getattr(exc, attr, None)
            if getattr(frame, "code", None) in REFUSED_CODES:
                return True
        text = str(exc).lower()
        if any(word in text for word in REFUSED_WORDS) or any(f"received {c}" in text for c in REFUSED_CODES):
            return True
        exc = exc.__cause__ or exc.__context__
        seen += 1
    return False


DROPPED_CODES = (1001, 1006, 1011, 1012, 1013, 1014)  # going away, no close frame, server error, restart, try later
DROPPED_WORDS = ("keepalive ping timeout", "no close frame", "connection reset", "connection closed",
                 "connection aborted", "broken pipe", "the voice session has ended")


def dropped(exc: BaseException) -> bool:
    """True when a live session's connection was lost (a weak network, a
    server restart), so a new session may work where this one failed (#163).
    A session the server refused (see refused) is not a drop."""
    if refused(exc):
        return False
    seen = 0
    while exc is not None and seen < 5:
        for attr in ("rcvd", "sent"):
            frame = getattr(exc, attr, None)
            if getattr(frame, "code", None) in DROPPED_CODES:
                return True
        if type(exc).__name__ in ("ConnectionClosed", "ConnectionClosedError", "ConnectionResetError",
                                  "ConnectionAbortedError", "BrokenPipeError"):
            return True
        text = str(exc).lower()
        if any(word in text for word in DROPPED_WORDS) or any(f"{c} (" in text for c in DROPPED_CODES):
            return True
        exc = exc.__cause__ or exc.__context__
        seen += 1
    return False


def status_text(open_: bool, seconds: float = 0.0) -> str:
    """The small status shown in the caption while a session is open ('' when closed)."""
    if not open_:
        return ""
    return f"Live voice · {seconds:.0f} s" if seconds >= 1 else "Live voice"


def make_session(cfg, language: str = ""):
    """A new (unopened) session with the configured live voice layer."""
    layer = cfg.session_layer()
    if layer == "gemini-live":
        from .gemini_live import GeminiLiveSession

        return GeminiLiveSession(cfg.api_key("gemini"), language=language or cfg.language)
    from .openai_realtime import OpenAIRealtimeSession

    return OpenAIRealtimeSession(cfg.api_key("openai"), language=language or cfg.language)


class OnsetLock:
    """Holds the next step while the person is talking mid-task.

    hold() is called the moment speech starts; release() once the words are
    known, with the correction when there is one. wait() blocks a step until
    then. Safe to use from several threads; no sleeps."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._held = 0
        self._said: list[str] = []

    @property
    def held(self) -> bool:
        with self._cond:
            return self._held > 0

    def hold(self) -> None:
        with self._cond:
            self._held += 1

    def release(self, correction: str = "") -> None:
        with self._cond:
            self._held = max(0, self._held - 1)
            if correction.strip():
                self._said.append(correction.strip())
            self._cond.notify_all()

    def wait(self, stopped: Callable[[], bool] = lambda: False, limit: float = HOLD_MAX_S,
             clock: Callable[[], float] = time.monotonic) -> bool:
        """Block while held (until released, stopped, or `limit` seconds). True if it had to wait."""
        end = clock() + limit
        waited = False
        with self._cond:
            while self._held > 0 and not stopped():
                left = end - clock()
                if left <= 0:
                    break
                waited = True
                self._cond.wait(min(0.1, left))
        return waited

    def pending(self) -> bool:
        """True when a correction is waiting for the task."""
        with self._cond:
            return bool(self._said)

    def take(self) -> str:
        """The corrections said so far (joined), and forget them."""
        with self._cond:
            said, self._said = self._said, []
        return " ".join(said)


class Link:
    """Keeps one voice session open for a task and follows the microphone.

    feed() takes microphone audio in blocks of any size. When speech starts
    the onset lock is held and the session is opened if needed; when the
    person pauses, what they said goes to the session, and `on_heard(heard)`
    decides what it means. It returns the correction for the task ('' for
    none); the lock is released after it returns. Time comes from `clock`,
    and speech is counted in audio samples, so tests need no sleeps.
    """

    def __init__(self, make: Callable[[], object], lock: OnsetLock | None = None,
                 on_heard: Callable[[Heard | None], str] = lambda heard: "",
                 idle_s: float = IDLE_S, max_s: float | None = None, rate: int = RATE,
                 silence_s: float = 1.0, floor_db: float | None = None,
                 busy: Callable[[], bool] = lambda: False, on_status: Callable[[str], None] = lambda s: None,
                 clock: Callable[[], float] = time.monotonic, max_speech_s: float = MAX_SPEECH_S,
                 before_hear: Callable[[], None] = lambda: None,
                 on_error: Callable[[Exception], None] = lambda exc: None) -> None:
        self.make, self.lock, self.on_heard = make, lock or OnsetLock(), on_heard
        # before_hear: just before mid-task speech is sent; on_error: it could not be understood
        self.before_hear, self.on_error = before_hear, on_error
        self.idle_s, self.max_s, self.rate = idle_s, max_s, rate
        self.silence_s, self.busy, self.on_status, self.clock = silence_s, busy, on_status, clock
        self.max_speech_s = max_speech_s
        self.session = None
        self.opened = 0  # sessions opened so far
        self.closed = 0
        self._id = 0
        self._opened_at = self._last = 0.0
        self._notes: deque[str] = deque(maxlen=NOTES_KEPT)
        self._gate = SpeechGate(rate, floor_db=floor_db)
        self._buf: list[bytes] = []
        self._bytes = 0
        self._speaking = False
        self._hearing = 0
        self._jobs: list = []
        self._hears: list = []  # what is being heard: dropped at the end, unlike the step notes
        self._end_done = threading.Event()
        self._threads: list[threading.Thread] = []
        self._state = threading.Lock()
        self._loop = asyncio.new_event_loop()
        self._serial: asyncio.Lock | None = None
        self._runner = threading.Thread(target=self._run_loop, daemon=True)
        self._runner.start()
        self._ended = False

    def _run_loop(self):
        from ..llm.base import close_shared_client

        loop = self._loop
        try:
            loop.run_forever()
        finally:
            try:
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                loop.run_until_complete(loop.shutdown_asyncgens())
                loop.run_until_complete(close_shared_client())
            finally:
                loop.close()

    # ------------------------------------------------------------ the session
    @property
    def is_open(self) -> bool:
        return self.session is not None

    def _submit(self, fn: Callable, session, hearing: bool = False):
        """Run `fn(session)` on the session's own loop, after everything sent
        before it (one websocket: one call at a time, in order)."""
        if self._ended:
            raise RuntimeError("the voice session has ended")

        async def job():
            if self._serial is None:
                self._serial = asyncio.Lock()
            async with self._serial:  # one websocket: one call at a time
                return await fn(session)

        future = asyncio.run_coroutine_threadsafe(job(), self._loop)
        # Completed futures can hold entire audio replies. Keep only pending work.
        self._jobs[:] = [job for job in self._jobs if not job.done()]
        self._hears[:] = [job for job in self._hears if not job.done()]
        self._jobs.append(future)
        if hearing:
            self._hears.append(future)
        return future

    def ensure_open(self) -> None:
        """Open a session (in the background) unless one is open."""
        with self._state:
            if self._ended or self.session is not None:
                return
            session = self.session = self.make()
            self.opened += 1
            self._id += 1
            self._opened_at = self._last = self.clock()
            notes = list(self._notes)
        async def open_(s):
            try:
                await s.open(notes)
            except Exception as exc:  # kept, so what is heard next says why
                s.open_error = exc
                raise

        self._submit(open_, session)
        self.on_status(status_text(True))

    def _close_session(self) -> None:
        with self._state:
            session, self.session = self.session, None
        if session is None:
            return
        self.closed += 1
        try:
            future = self._submit(lambda s: s.close(), session)  # after the notes sent before it
            future.result(WAIT_S)
        except Exception:  # a session that won't close cleanly is dropped all the same
            pass
        self.on_status(status_text(False))

    @property
    def ended(self) -> bool:
        return self._ended

    def end(self, wait: float = 5.0) -> None:
        """Close the session for good (Esc, or the task ended).

        Step notes already sent are delivered first, in order, then the
        session closes; whatever is still being heard is dropped, so this
        never waits on the provider for long. It returns only once the
        session is closed, whichever thread called it first: a second call
        waits for the first one to finish."""
        with self._state:
            first = not self._ended
            self._ended = True
            session, self.session = self.session, None
        if not first:
            self._end_done.wait(wait + 2)
            return
        try:
            for job in list(self._hears):
                job.cancel()

            async def finish():
                if session is None:
                    return
                if self._serial is None:
                    self._serial = asyncio.Lock()
                try:  # after the notes queued before it, so none is lost
                    await asyncio.wait_for(self._serial.acquire(), wait)
                except Exception:  # stuck: close it anyway
                    await asyncio.wait_for(session.close(), wait)
                    return
                try:
                    await asyncio.wait_for(session.close(), wait)
                finally:
                    self._serial.release()

            done = asyncio.run_coroutine_threadsafe(finish(), self._loop)
            try:
                done.result(2 * wait + 1)
            except Exception:  # a session that won't close cleanly is dropped all the same
                pass
            self._loop.call_soon_threadsafe(self._loop.stop)
            if session is not None:
                self.closed += 1
                self.on_status(status_text(False))
        finally:
            self.lock.release()  # nothing is held after the end
            self._end_done.set()

    def note(self, step: str) -> None:
        """Tell the session what the task is doing now (kept for a renewed session too)."""
        step = " ".join((step or "").split())
        if not step:
            return
        self._notes.append(step)
        session = self.session
        if session is not None and not self._ended:
            self._submit(lambda s: s.note(step), session)

    def _count(self, session, before: float, sid: int) -> None:
        vendor = getattr(session, "vendor", "")
        usage.add_session_seconds(sid, getattr(session, "seconds", 0.0) - before, vendor)
        self.on_status(status_text(True, usage.read().sessions.get(sid, 0.0)))

    def hear_now(self, pcm: bytes, rate: int = RATE) -> Heard:
        """What `pcm` says, through the session (opened if needed). Waits for it."""
        self.ensure_open()
        session, sid = self.session, self._id

        async def hear(s):
            if getattr(s, "open_error", None) is not None:
                raise s.open_error
            before = s.seconds
            try:
                if hasattr(pcm, "__aiter__"):
                    try:
                        return await s.hear_stream(pcm)
                    except BaseException:
                        # Never append a new turn to an abandoned input buffer.
                        with self._state:
                            if self.session is s:
                                self.session = None
                        await s.close()
                        raise
                foreground = getattr(s, "hear_foreground", None)
                return await (foreground or s.hear)(pcm, rate)
            finally:
                self._count(s, before, sid)

        heard = self._submit(hear, session, hearing=True).result(WAIT_S + (65 if hasattr(pcm, "__aiter__") else 30))
        self._last = self.clock()
        return heard

    def seed(self, notes) -> None:
        """Notes a newly opened session is told first (the conversation so far)."""
        for n in notes:
            n = " ".join(str(n).split())
            if n:
                self._notes.append(n)

    def ask(self, method: str, *args, wait: float = WAIT_S + 30):
        """Run `session.<method>(*args)` (a talker's say, results or note,
        lanes.py) after everything sent before it, opening a session if needed.
        Waits for and returns its answer; a note is sent without waiting."""
        self.ensure_open()
        session = self.session

        async def call(s):
            if getattr(s, "open_error", None) is not None:
                raise s.open_error
            if method == "acknowledge" and not hasattr(s, method):
                return await s.results(args[0])
            return await getattr(s, method)(*args)

        if method == "note":
            if args and isinstance(args[0], str):
                self._notes.append(" ".join(args[0].split()))
            self._submit(call, session)
            return None
        answer = self._submit(call, session, hearing=True).result(wait)
        self._last = self.clock()
        return answer

    # ------------------------------------------------------------ the microphone
    def feed(self, pcm: bytes) -> None:
        """Microphone audio while the task runs."""
        if self._ended:
            return
        from .mic import muted

        if muted.is_set():
            if self._speaking:
                self._speaking = False
                self.lock.release()
            if self._buf:
                self._reset()
            self._tidy()
            return
        if self.busy() and not self._speaking:  # flitli is talking or asking: not a correction
            self._reset()
            self._tidy()
            return
        self._buf.append(pcm)
        self._bytes += len(pcm)
        was = self._gate.started
        self._gate.feed(pcm)
        if self._gate.started and not was:
            self._speaking = True
            self.lock.hold()  # the next step waits for their words
            self.ensure_open()
        if self._speaking:
            self._last = self.clock()
            spoken = (self._bytes - self._gate.start_byte) / 2 / self.rate
            if self._gate.quiet_s > self.silence_s or spoken > self.max_speech_s:
                self._finish()
        elif self._bytes > KEEP_S * self.rate * 2:
            self._reset()
        self._tidy()

    def _reset(self) -> None:
        self._gate = SpeechGate(self.rate, floor_db=self._gate.floor_db)
        self._buf, self._bytes = [], 0

    def _finish(self) -> None:
        audio = b"".join(self._buf)[self._gate.start_byte:]
        self._reset()
        self._speaking = False
        with self._state:
            self._hearing += 1
        session, sid = self.session, self._id

        async def hear(s):
            if getattr(s, "open_error", None) is not None:
                raise s.open_error
            before = s.seconds
            try:
                return await s.hear(audio, self.rate)
            finally:
                self._count(s, before, sid)

        try:
            self.before_hear()
        except Exception:  # a note that can't be sent never loses what they said
            pass
        future = self._submit(hear, session, hearing=True)
        thread = threading.Thread(target=self._understood, args=(future,), daemon=True)
        self._threads[:] = [t for t in self._threads if t.is_alive()]
        self._threads.append(thread)
        thread.start()

    def _understood(self, future) -> None:
        correction = ""
        try:
            try:
                heard = future.result(WAIT_S)
            except Exception as exc:  # not understood: the task goes on as it was, and they are told
                heard = None
                if not self._ended:
                    self.on_error(exc)
            correction = self.on_heard(heard) or ""
        except Exception:
            correction = ""
        finally:
            self._last = self.clock()
            with self._state:
                self._hearing -= 1
            self.lock.release(correction)

    def _tidy(self) -> None:
        """Close an idle session, and renew one near the provider's limit."""
        session = self.session
        if session is None or self._speaking or self._hearing:
            return
        now = self.clock()
        if now - self._last >= self.idle_s:
            self._close_session()
        elif getattr(session, "expired", False) or getattr(session, "open_error", None) is not None or (self.max_s and now - self._opened_at >= self.max_s):
            self._close_session()  # the next thing said opens a new one, with the notes

    def drain(self, timeout: float = 10.0) -> None:
        """Wait for everything sent to the session, and for what was heard to be handled (tests)."""
        for thread in list(self._threads):
            thread.join(timeout)
        for job in list(self._jobs):
            try:
                job.result(timeout)
            except Exception:
                pass
