"""Flitli Live: one spoken or typed task at a time, with every step
reported as an event, so a window (the floating icon in overlay.py) can show
it. Questions are asked aloud and answered by voice. No window code here.

Events posted (tuples):
    ("state", kind, title, detail)   kind: idle, listening, hearing, thinking,
                                     acting, asking, speaking, done, error
    ("heard", text)                  what the user said

Work starts before the person stops talking: when speech starts the model is
warmed up and the screen's control list read (prepare), and at a short pause
the audio so far is sent to speech-to-text (early_hear). If the person says
nothing more, that transcript is the final one and the wait for
speech-to-text after they stop is gone. If they say more, it is dropped.
FLITLI_TIMING=1 prints how long each spoken task took to show its first step.
"""

from __future__ import annotations

import asyncio
import inspect
import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from . import languages
from .config import Config
from .voice import mic
from .voice.audio import RATE

Post = Callable[[tuple], None]
Listen = Callable[[], bytes]  # records one spoken answer; b"" when nobody spoke
ANSWER_WAIT_S = 90  # a question nobody answers counts as no
EARLY_WAIT_S = 20.0  # longest wait for an early transcript already on its way
ACTIONS = ("acting", "speaking", "asking", "done")  # states that show a step to the person


@dataclass
class Early:
    """Speech-to-text of the audio up to a short pause, started while recording."""

    pcm: bytes
    done: threading.Event = field(default_factory=threading.Event)
    heard: object = None  # a voice.stt.Transcript once it arrives


@dataclass
class Turn:
    """When each part of one task happened (time.perf_counter seconds)."""

    start: float  # the task reached Live
    speech_end: float = 0.0  # the person stopped talking (spoken tasks)
    text: float = 0.0  # the transcript was ready
    first: float = 0.0  # the first visible step
    end: float = 0.0
    early: bool = False  # the transcript came from early_hear
    what: str = ""  # "reflex" or "agent"

    def line(self) -> str:
        zero = self.speech_end or self.start

        def ms(t: float) -> str:
            return f"{(t - zero) * 1000:.0f} ms" if t else "-"

        parts = []
        if self.speech_end:
            parts.append(f"waited for silence {(self.start - self.speech_end) * 1000:.0f} ms")
            parts.append(f"transcript {ms(self.text)}" + (" (early)" if self.early else ""))
        parts.append(f"first step {ms(self.first)}" + (f" ({self.what})" if self.what else ""))
        parts.append(f"total {ms(self.end)}")
        prefix = "flitli timing: from end of speech: " if self.speech_end else "flitli timing: "
        return prefix + ", ".join(parts)


def _timing_on() -> bool:
    return os.environ.get("FLITLI_TIMING", "") == "1"


def pretty_step(raw: str) -> str:
    """A short, plain label for an action line, for people who don't read commands."""
    from .hands.agent import parse, split_args

    acts = parse(re.sub(r"\s+\(\d+ lines\)$", "", raw))  # the log adds a line count to blocks
    if not acts:
        return raw[:70]
    a = acts[0]
    target = a.arg.strip().replace("\\", "/")
    if a.verb == "write":
        return f"Writing {target.rsplit('/', 1)[-1] or target}"
    if a.verb == "run":
        first = target.splitlines()[0] if target else ""
        return "Running: " + (first[:55] + "…" if len(first) > 56 else first)
    if a.verb == "app":
        parts = split_args(a.arg)
        return f"Using {parts[0]}" if parts else "Using an app"
    if a.verb == "browser":
        parts = split_args(a.arg)
        if len(parts) > 1 and parts[0] == "open":
            return f"Opening {parts[1]}"
        return "Using the browser"
    if a.verb == "find":
        return f"Looking for {target}"
    if a.verb == "tree":
        return f"Looking in {target.rsplit('/', 1)[-1] or target}"
    if a.verb == "gui":
        return f"On screen: {target[:60]}"
    return target[:70]


class Live:
    """Runs one task at a time on a worker thread and posts what happens."""

    def __init__(self, cfg: Config, post: Post, speak: bool = True, cwd: str | None = None,
                 listen: Listen | None = None, screen: bool = True,
                 prefetch: Callable[[], None] | None = None, dry_run: bool = False):
        self.cfg = cfg
        self.post = post
        self.speak_enabled = speak
        self.listen = listen
        self.screen = screen  # let the agent use the screen agent for gui steps
        self.dry_run = dry_run
        self.cwd = cwd or os.path.expanduser("~")
        self._thread: threading.Thread | None = None
        self._answer = threading.Event()
        self._yes = False
        self._stopped = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task | None = None
        self.language = languages.normalize(cfg.language)
        # read while the person talks, to have it ready: by default the front window's controls
        self.prefetch = prefetch or (self._read_screen if screen else None)
        self._early: Early | None = None
        self._model = None  # warmed up while the person talked
        self._warming: threading.Thread | None = None
        self.turn: Turn | None = None
        mic.hooks.speech, mic.hooks.pause = self.prepare, self.early_hear

    @property
    def busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    # ------------------------------------------------------------ controls
    def start_audio(self, pcm: bytes, rate: int) -> None:
        self._start(lambda: self.work(pcm=pcm, rate=rate))

    def start_text(self, text: str) -> None:
        self._start(lambda: self.work(text=text))

    def _start(self, fn: Callable[[], None]) -> None:
        if self.busy:
            return
        self._stopped.clear()
        self._thread = threading.Thread(target=fn, daemon=True)
        self._thread.start()

    def answer(self, yes: bool) -> None:
        self._yes = yes
        self._answer.set()

    def stop(self) -> None:
        """Stop the task at its next step (a command already running finishes first)."""
        self._stopped.set()
        self.answer(False)
        loop, task = self._loop, self._task
        if loop is not None and task is not None and not task.done():
            loop.call_soon_threadsafe(task.cancel)

    # ------------------------------------------------------------ while they talk
    def prepare(self) -> None:
        """Someone started talking: warm up the model and read the screen
        meanwhile. Nothing is done to the screen or sent as a task."""
        if self.busy:
            return  # a spoken yes/no during a task
        self._early = None
        self._warming = threading.Thread(target=self._warm, daemon=True)
        self._warming.start()
        if self.prefetch is not None:
            threading.Thread(target=self._quietly, args=(self.prefetch,), daemon=True).start()

    def _warm(self) -> None:
        from .llm import get_model

        try:
            model = get_model(self.cfg.model_spec(), self.cfg)
            warm = getattr(model, "warm", None)
            if inspect.iscoroutinefunction(warm):  # best-effort DNS/TLS warm-up in a loop of its own
                asyncio.run(warm())
                if getattr(model, "client", None) is not None:
                    model.client = None  # a connection belongs to the event loop that made it
            elif callable(warm):
                warm()
            self._model = model
        except Exception:  # without a warm model the task makes its own
            self._model = None

    @staticmethod
    def _quietly(fn: Callable[[], None]) -> None:
        try:
            fn()
        except Exception:
            pass

    def _read_screen(self) -> None:  # pragma: no cover - needs a desktop
        """Read the front window's controls once, so the libraries are loaded
        and the system has them cached when the screen agent asks."""
        from .screen import control, reflex  # noqa: F401  (loaded now, not after the person stops)
        from .screen.elements import make_reader

        make_reader().snapshot()

    def _take_model(self):
        """The warmed-up model, unless it is still warming (one model, one user)."""
        if self._warming is not None and self._warming.is_alive():
            return None
        model, self._model = self._model, None
        return model

    def early_hear(self, pcm: bytes) -> None:
        """A short pause: transcribe the audio so far. It is only used if the
        person says nothing more (see _early_text); FLITLI_EARLY_STT=0 turns it off."""
        if self.busy or os.environ.get("FLITLI_EARLY_STT", "1") == "0" or not pcm:
            return
        from .voice.stt import make_stt

        early = Early(pcm)
        self._early = early
        try:
            early.heard = asyncio.run(make_stt(self.cfg.stt_spec(), self.cfg).transcribe(pcm, RATE))
        except Exception:  # the full recording is transcribed instead
            early.heard = None
        finally:
            early.done.set()

    def _early_text(self, pcm: bytes, rate: int):
        """The early transcript when `pcm` is the same speech plus only quiet,
        else None. Anything said after the early look means it is dropped."""
        early, self._early = self._early, None
        if early is None or rate != RATE or not pcm.startswith(early.pcm):
            return None
        if mic.has_speech(pcm[len(early.pcm):], rate):
            return None
        early.done.wait(EARLY_WAIT_S)
        return early.heard

    # ------------------------------------------------------------ the work
    def work(self, pcm: bytes | None = None, rate: int = 16000, text: str | None = None) -> None:
        """Hear (if audio), then do the task. Runs on the worker thread; tests call it directly."""
        from .cli import friendly
        from .voice import usage as voice_usage

        voice_usage.reset()  # start the per-task listening/speaking/translating tally
        turn = self.turn = Turn(time.perf_counter())
        if pcm:
            turn.speech_end = turn.start - mic.trailing_silence(pcm, rate)
        post = self.post

        def timed(event: tuple) -> None:
            if not turn.first and (event[0] in ("show", "point") or event[0] == "state" and event[1] in ACTIONS):
                turn.first = time.perf_counter()
            post(event)

        self.post = timed
        try:
            language = self.language
            if pcm is not None:
                self.post(("state", "hearing", "Understanding…", ""))
                from .voice.stt import make_stt

                heard = self._early_text(pcm, rate)
                turn.early = heard is not None
                if heard is None:
                    heard = asyncio.run(make_stt(self.cfg.stt_spec(), self.cfg).transcribe(pcm, rate))
                text, language = heard.text, heard.language or language
            turn.text = time.perf_counter()
            text = (text or "").strip()
            if not text:
                self.post(("state", "error", "I didn't catch that", "Click the mic and try again"))
                return
            self.post(("heard", text))
            language = language or languages.guess(text)
            self._do(text, language)
        except Exception as exc:  # the bar shows a plain line, never a traceback
            self.post(("state", "error", "Something went wrong", friendly(exc)))
        finally:
            self.post = post
            turn.end = time.perf_counter()
            if _timing_on():
                print(turn.line(), file=sys.stderr, flush=True)

    def _reflex(self, task: str) -> bool:
        """Do a plain command ("scroll down", "ctrl s dabao") at once, with no
        model call. False when the task needs the agent."""
        if not self.screen:
            return False
        from .screen.reflex import format_plan, match

        r = match(task)
        if r is None:
            return False
        if self.dry_run:
            plan_line = format_plan(r, 1)
            print(f"Dry-run plan (no clicks or keys ran):\n{plan_line}", flush=True)
            self.post(("show", {"kind": "plan", "steps": [plan_line]}))
            self.post(("state", "done", f"Dry run: {r.why}", "dry-run"))
            return True
        from .screen.control import make_control

        try:
            c = make_control()
        except RuntimeError as exc:  # no permission yet, or a Wayland session
            self.post(("state", "error", "I can't use the keyboard and mouse here", str(exc)))
            return True
        if r.kind == "scroll":
            x, y = c.cursor()
            c.scroll(x, y, r.amount)
            self.post(("show", {"kind": "scroll", "x": x, "y": y, "amount": r.amount}))
        else:
            keys = c.shortcut(r.keys)
            self.post(("show", {"kind": "key", "keys": keys}))
            c.press(keys)
        self.post(("state", "done", r.why, "instant"))
        return True

    def _do(self, task: str, language: str) -> None:
        if self._reflex(task):
            if self.turn is not None:
                self.turn.what = "reflex"
            return
        if self.turn is not None:
            self.turn.what = "agent"
        from .hands.agent import DoAgent, Hooks
        from .llm import get_task_model

        from .voice.translate import Replies

        warmed = self._take_model()
        model = get_task_model(
            self.cfg,
            task,
            warmed=warmed,
            on_fallback=lambda old, new: self.post(("state", "acting", f"{old} failed; switched to {new}", task)),
        )
        replies = Replies(language, self.cfg)

        def log(step: str) -> None:
            if step.split(" ", 1)[0].lower().rstrip(":") in ("say", "ask", "done"):
                return  # these show as the reply, the question or the summary
            self.post(("state", "acting", pretty_step(step), task))

        def say(text: str) -> None:
            text = replies.text(text)
            self.post(("state", "speaking", text, ""))
            self._speak(text, language)

        def confirm(question: str) -> bool:
            if self._stopped.is_set():
                return False
            self._answer.clear()
            self._yes = False
            # only the first line is translated; the detail keeps the exact command or path
            title = replies.text(question.splitlines()[0])
            if self._stopped.is_set():
                return False
            self.post(("state", "asking", title, question))
            self._speak(title, language)
            if self.listen is not None and not self._answer.is_set():
                threading.Thread(target=self._hear_answer, daemon=True).start()
            self._answer.wait(ANSWER_WAIT_S)
            return self._yes and not self._stopped.is_set()

        gui = None
        if self.screen:
            from .screen.setup import make_gui

            def screen_log(step: str) -> None:
                self.post(("state", "acting", step.split(": ", 1)[-1], task))

            gui = make_gui(self.cfg, replies.model_language, confirm, log=screen_log, point=self._point,
                           stopped=self._stopped.is_set, show=lambda e: self.post(("show", e)),
                           dry_run=self.dry_run)
        agent = DoAgent(model, Hooks(confirm=confirm, say=say, log=log, gui=gui), self.cfg.data_dir,
                        language=replies.model_language, cwd=self.cwd, max_turns=self.cfg.max_turns)
        self.post(("state", "thinking", "Thinking…", task))
        loop = asyncio.new_event_loop()
        self._loop = loop
        try:
            self._task = loop.create_task(agent.run(task))
            outcome = loop.run_until_complete(self._task)
        except asyncio.CancelledError:
            self.post(("state", "idle", "Stopped", "Nothing more will run"))
            return
        finally:
            self._loop = self._task = None
            loop.close()
        from .voice import usage as voice_usage

        outcome.add_voice_usage(voice_usage.read())
        if self._stopped.is_set():
            self.post(("state", "idle", "Stopped", "Nothing more will run"))
        elif outcome.done:
            from .llm.pricing import format_inr

            detail = f"{len(outcome.steps)} steps"
            if outcome.cost_inr is not None and outcome.cost_inr > 0:
                detail += f" · {format_inr(outcome.cost_inr)} (est.)"
            if outcome.cost_missing:
                detail += f" · {', '.join(outcome.cost_missing)} price unknown"
            self.post(("state", "done", replies.text(outcome.summary), detail))
        else:
            self.post(("state", "error", "Couldn't finish", outcome.summary))

    def _point(self, x: int, y: int, why: str) -> None:
        """Show the next spot on screen (the window flies the butterfly there)
        and wait until it has landed, so the person sees it before the click."""
        landed = threading.Event()
        self.post(("point", x, y, why, landed))
        landed.wait(1.5)

    def _hear_answer(self) -> None:
        """Listen for a spoken yes or no. Clicking (answer()) still works meanwhile."""
        try:
            self.post(("state", "listening", "", ""))
            pcm = self.listen() if self.listen else b""
            if not pcm or self._answer.is_set():
                self.post(("state", "asking", "", ""))
                return
            from .voice.stt import make_stt

            heard = asyncio.run(make_stt(self.cfg.stt_spec(), self.cfg).transcribe(pcm, 16000))
            if not self._answer.is_set():
                self.answer(languages.is_yes(heard.text))
        except Exception:  # an answer that can't be heard leaves the question open
            self.post(("state", "asking", "", ""))

    def _speak(self, text: str, language: str) -> None:
        if not self.speak_enabled or not text.strip() or self._stopped.is_set():
            return
        from .voice import tts

        try:
            if not tts.can_say(language, self.cfg):
                return
            tts.say(text, language, self.cfg)
        except Exception:  # the words are on screen even if they can't be spoken
            pass
