"""One mouse and one keyboard (#131): only one task acts on the screen at a time.

Several tasks can run at once (lanes.py): one waits for a slow app while
another works. Shell and file steps run side by side, but a screen step
(the screen agent's look, point, click and type) holds this lock, so steps
from two tasks never interleave. A task holds it for one screen step at a
time, so a task that waits for its window to change has already given it up.
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from typing import Callable

POLL_S = 0.1  # how often a task waiting for the screen checks whether it was stopped


class Stopped(Exception):
    """The task was stopped while it waited for the screen."""


class ScreenLock:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._cond = threading.Condition()
        self.owner: str | None = None
        self._depth = 0
        self.clock = clock
        self.log: list[tuple[str, str]] = []  # ("take" or "give", task id), for tests and the trace

    @contextmanager
    def hold(self, task_id: str, stopped: Callable[[], bool] = lambda: False):
        """Wait for the screen, hold it for the block, then give it back. A
        task that already holds it may take it again (a step inside a step).
        Raises Stopped when the task is stopped while it waits."""
        with self._cond:
            while self.owner is not None and self.owner != task_id:
                if stopped():
                    raise Stopped(task_id)
                self._cond.wait(POLL_S)
            if stopped():
                raise Stopped(task_id)
            self.owner = task_id
            self._depth += 1
            if self._depth == 1:
                self.log.append(("take", task_id))
        try:
            yield
        finally:
            with self._cond:
                self._depth -= 1
                if self._depth == 0:
                    self.owner = None
                    self.log.append(("give", task_id))
                    self._cond.notify_all()

    def wrap(self, task_id: str, gui: Callable[[str], str], stopped: Callable[[], bool] = lambda: False):
        """`gui` (one screen step: goal -> result) run under the lock for `task_id`."""
        return HeldStep(self, task_id, gui, stopped)


class HeldStep:
    """A screen step that takes the lock first. Keeps the screen agent's
    __self__, so the doer still counts the screen model's tokens."""

    def __init__(self, lock: ScreenLock, task_id: str, gui: Callable[[str], str], stopped: Callable[[], bool]):
        self.lock, self.task_id, self.gui, self.stopped = lock, task_id, gui, stopped

    @property
    def __self__(self):
        return getattr(self.gui, "__self__", None)

    def __call__(self, goal: str) -> str:
        try:
            with self.lock.hold(self.task_id, self.stopped):
                return self.gui(goal)
        except Stopped:
            return "stopped before this screen step"
