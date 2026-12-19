"""One task's run state for the status pill (#42): running, paused or stopping.

The pill's Pause and Stop buttons, Esc twice and the voice "ruko" all end up
here. The agent loop (hands/agent.py) and the screen agent call `gate()`
before each step: it returns at once while running, waits while paused, and
returns False once stopping, so no new step starts. A step already running
always finishes: Pause ends the current step and waits; Stop ends the task
after it.
"""

from __future__ import annotations

import threading
from typing import Callable

RUNNING, PAUSED, STOPPING = "running", "paused", "stopping"
POLL_S = 0.1


class RunState:
    def __init__(self, on_change: Callable[[str], None] = lambda state: None) -> None:
        self._cond = threading.Condition()
        self.state = RUNNING
        self.step = 0  # the step about to run, from 1
        self.total = 0  # steps known so far (done plus planned this turn)
        self.on_change = on_change

    def _set(self, state: str) -> bool:
        with self._cond:
            if self.state == state or (self.state == STOPPING and state != RUNNING):
                return False
            self.state = state
            self._cond.notify_all()
        self.on_change(state)
        return True

    def reset(self) -> None:
        """A new task: running, no steps yet."""
        with self._cond:
            self.step = self.total = 0
        self._set(RUNNING)

    def pause(self) -> bool:
        return self.state == RUNNING and self._set(PAUSED)

    def resume(self) -> bool:
        return self.state == PAUSED and self._set(RUNNING)

    def toggle(self) -> str:
        """Pause when running, resume when paused; the state after."""
        if not self.pause():
            self.resume()
        return self.state

    def stop(self) -> None:
        self._set(STOPPING)

    @property
    def paused(self) -> bool:
        return self.state == PAUSED

    @property
    def stopping(self) -> bool:
        return self.state == STOPPING

    def gate(self, stopped: Callable[[], bool] = lambda: False) -> bool:
        """Before a step: wait while paused. True to go on, False when the task
        is stopping (or `stopped()` says so) and no step may start."""
        with self._cond:
            while self.state == PAUSED and not stopped():
                self._cond.wait(POLL_S)
            return self.state == RUNNING and not stopped()

    def progress(self, step: int, total: int) -> None:
        with self._cond:
            self.step, self.total = step, max(step, total)


def pill_text(state: str, step: int = 0, total: int = 0) -> str:
    """What the status pill says: "Working · Step 3 of 6", "Paused · Step 3 of 6"."""
    word = {RUNNING: "Working", PAUSED: "Paused", STOPPING: "Stopping"}.get(state, "Working")
    if step <= 0:
        return word
    return f"{word} · Step {step} of {max(step, total)}"
