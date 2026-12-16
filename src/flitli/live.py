"""Flitli Live: one spoken or typed task at a time, with every step
reported as an event, so a window (the floating icon in overlay.py) can show
it. Questions are asked aloud and answered by voice. No window code here.

Events posted (tuples):
    ("state", kind, title, detail)   kind: idle, listening, hearing, thinking,
                                     acting, asking, speaking, done, error
    ("heard", text)                  what the user said
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
import threading
from typing import Callable

from . import languages
from .config import Config

Post = Callable[[tuple], None]
Listen = Callable[[], bytes]  # records one spoken answer; b"" when nobody spoke
ANSWER_WAIT_S = 90  # a question nobody answers counts as no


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
                 listen: Listen | None = None, screen: bool = True):
        self.cfg = cfg
        self.post = post
        self.speak_enabled = speak
        self.listen = listen
        self.screen = screen  # let the agent use the screen agent for gui steps
        self.cwd = cwd or os.path.expanduser("~")
        self._thread: threading.Thread | None = None
        self._answer = threading.Event()
        self._yes = False
        self._stopped = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task | None = None
        self.language = languages.normalize(cfg.language)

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

    # ------------------------------------------------------------ the work
    def work(self, pcm: bytes | None = None, rate: int = 16000, text: str | None = None) -> None:
        """Hear (if audio), then do the task. Runs on the worker thread; tests call it directly."""
        from .cli import friendly

        try:
            language = self.language
            if pcm is not None:
                self.post(("state", "hearing", "Understanding…", ""))
                from .voice.stt import make_stt

                heard = asyncio.run(make_stt(self.cfg.stt_spec(), self.cfg).transcribe(pcm, rate))
                text, language = heard.text, heard.language or language
            text = (text or "").strip()
            if not text:
                self.post(("state", "error", "I didn't catch that", "Click the mic and try again"))
                return
            self.post(("heard", text))
            language = language or languages.guess(text)
            self._do(text, language)
        except Exception as exc:  # the bar shows a plain line, never a traceback
            self.post(("state", "error", "Something went wrong", friendly(exc)))

    def _reflex(self, task: str) -> bool:
        """Do a plain command ("scroll down", "ctrl s dabao") at once, with no
        model call. False when the task needs the agent."""
        if not self.screen or sys.platform != "win32":
            return False
        from .screen.reflex import match

        r = match(task)
        if r is None:
            return False
        from .screen.control import Windows

        c = Windows()
        if r.kind == "scroll":
            x, y = c.cursor()
            c.scroll(x, y, r.amount)
            self.post(("show", {"kind": "scroll", "x": x, "y": y, "amount": r.amount}))
        else:
            self.post(("show", {"kind": "key", "keys": r.keys}))
            c.press(r.keys)
        self.post(("state", "done", r.why, "instant"))
        return True

    def _do(self, task: str, language: str) -> None:
        if self._reflex(task):
            return
        from .hands.agent import DoAgent, Hooks
        from .llm import get_model

        model = get_model(self.cfg.model_spec(), self.cfg)

        def log(step: str) -> None:
            if step.split(" ", 1)[0].lower().rstrip(":") in ("say", "ask", "done"):
                return  # these show as the reply, the question or the summary
            self.post(("state", "acting", pretty_step(step), task))

        def say(text: str) -> None:
            self.post(("state", "speaking", text, ""))
            self._speak(text, language)

        def confirm(question: str) -> bool:
            if self._stopped.is_set():
                return False
            self._answer.clear()
            self._yes = False
            self.post(("state", "asking", question.splitlines()[0], question))
            self._speak(question.splitlines()[0], language)
            if self.listen is not None and not self._answer.is_set():
                threading.Thread(target=self._hear_answer, daemon=True).start()
            self._answer.wait(ANSWER_WAIT_S)
            return self._yes and not self._stopped.is_set()

        gui = None
        if self.screen:
            from .screen.setup import make_gui

            def screen_log(step: str) -> None:
                self.post(("state", "acting", step.split(": ", 1)[-1], task))

            gui = make_gui(self.cfg, language, confirm, log=screen_log, point=self._point,
                           stopped=self._stopped.is_set, show=lambda e: self.post(("show", e)))
        agent = DoAgent(model, Hooks(confirm=confirm, say=say, log=log, gui=gui), self.cfg.data_dir,
                        language=language, cwd=self.cwd, max_turns=self.cfg.max_turns)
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
        if self._stopped.is_set():
            self.post(("state", "idle", "Stopped", "Nothing more will run"))
        elif outcome.done:
            self.post(("state", "done", outcome.summary, f"{len(outcome.steps)} steps"))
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
