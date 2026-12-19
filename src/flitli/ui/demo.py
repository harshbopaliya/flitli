"""A safe demo of the "see what Flitli does" overlay: `flitli live --demo`.

It feeds a timed script of the same events the screen agent posts into the
overlay queue, so you see the pointer glide, click, type and scroll, with the
caption and glow, without a model, keys, or any real click or keystroke.
"""

from __future__ import annotations

import threading

TASK = "Notepad kholo aur likho namaste"
TEXT = "Namaste, main Flitli hoon"


def script(width: int, height: int) -> list[tuple[float, tuple]]:
    """(delay_s, event) pairs; the delay is the wait before posting the event.
    Every coordinate lies inside a width x height screen."""

    def at(fx: float, fy: float) -> tuple[int, int]:
        return round((width - 1) * fx), round((height - 1) * fy)

    def step(n: int, why: str, fx: float, fy: float, delay: float = 0.8) -> list[tuple[float, tuple]]:
        x, y = at(fx, fy)
        return [
            (delay, ("show", {"kind": "step", "n": n, "action": "click", "why": why})),
            (0.1, ("point", x, y, why, threading.Event())),
            (1.2, ("show", {"kind": "click", "x": x, "y": y, "button": "left", "times": 1})),
        ]

    sx, sy = at(0.5, 0.55)
    events: list[tuple[float, tuple]] = [
        (0.5, ("heard", TASK)),
        (1.0, ("state", "thinking", "Thinking…", TASK)),
        (2.5, ("state", "acting", "Opening Notepad", TASK)),
    ]
    events += step(1, "Open the Start menu", 0.03, 0.97)
    events += step(2, "Pick Notepad", 0.12, 0.45)
    events += step(3, "Click into the text area", 0.5, 0.4)
    events += [
        (0.8, ("show", {"kind": "step", "n": 4, "action": "type", "why": "Write the greeting"})),
        (0.3, ("show", {"kind": "type", "text": TEXT, "shown": TEXT})),
        (2.5, ("show", {"kind": "key", "keys": "ctrl+s"})),
        (1.5, ("show", {"kind": "scroll", "x": sx, "y": sy, "amount": -3})),
        (1.5, ("show", {"kind": "wait"})),
        (1.5, ("state", "done", "Done", "4 steps")),
    ]
    return events


class DemoLive:
    """Stands in for Live: replays the script into the overlay. Nothing is
    clicked or typed, and no model or key is needed."""

    def __init__(self, post, listen=None, size: tuple[int, int] = (1920, 1080), speed: float = 1.0) -> None:
        self.post = post
        self.size = size
        self.speed = speed
        self._halt = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start_audio(self, pcm: bytes, rate: int, by_ear: bool = False) -> None:
        self._start()

    def start_text(self, text: str) -> None:
        self._start()

    def answer(self, yes: bool) -> None:
        pass

    def stop(self) -> None:
        self._halt.set()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout=2)
        self.post(("state", "idle", "Stopped", "Nothing more will run"))

    def _start(self) -> None:
        if self.busy:
            return
        self._halt = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(self._halt,), daemon=True)
        self._thread.start()

    def _run(self, halt: threading.Event) -> None:
        for delay, event in script(*self.size):
            if halt.wait(delay / self.speed):
                return
            self.post(event)
            if event[0] == "point":
                if halt.wait(0.6 / self.speed):
                    return
                event[4].set()
