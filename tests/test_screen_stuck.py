"""Steps that keep changing nothing stop the screen agent early (idea from BUA Dive)."""

from __future__ import annotations

import json

from PIL import Image
from test_screen import FakeControl, agent

from flitli.screen import agent as agent_mod
from flitli.screen.watch import Watcher


def _still():
    return Image.new("RGB", (640, 400), (230, 230, 230)), 0, 0


def _clicks(n):
    return [{"action": "click", "x": 100, "y": 100, "why": f"try {i}"} for i in range(n)] + [
        {"action": "done", "summary": "ok"}]


def test_five_steps_that_change_nothing_stop_it(monkeypatch):
    monkeypatch.setattr(agent_mod, "STUCK_STEPS", 5)
    c = FakeControl()
    a, model, _, _ = agent(_clicks(8), c)
    a.watcher = Watcher(grab=_still, fps=40, quiet_s=0.01)
    result = a.run("press the thing")
    assert "changed nothing on screen" in result and "5" in result
    assert len([x for x in c.calls if x[0] == "click"]) == 5
    assert len(model.seen) == 5  # no more model turns after that


def test_a_change_starts_the_count_again(monkeypatch):
    monkeypatch.setattr(agent_mod, "STUCK_STEPS", 3)
    shade = {"v": 230}

    def grab():
        return Image.new("RGB", (640, 400), (shade["v"],) * 3), 0, 0

    w = Watcher(grab=grab, fps=40, quiet_s=0.01)

    class Control(FakeControl):
        def click(self, x, y, button="left", times=1):
            super().click(x, y, button, times)
            if len(self.calls) == 2:  # the second click changes the screen
                shade["v"] = 20
                w.capture()

    c = Control()
    a, _, _, _ = agent(_clicks(4), c)
    a.watcher = w
    assert a.run("press the thing") == "ok"
    assert len(c.calls) == 4


def test_it_can_be_turned_off(monkeypatch):
    monkeypatch.setattr(agent_mod, "STUCK_STEPS", 0)
    c = FakeControl()
    a, _, _, _ = agent(_clicks(6), c)
    a.watcher = Watcher(grab=_still, fps=40, quiet_s=0.01)
    assert a.run("press the thing") == "ok"
    assert len(c.calls) == 6


def test_the_doer_is_told_in_plain_words():
    assert "changed nothing" in agent_mod.STUCK.format(n=5)
    assert json.dumps(agent_mod.STUCK)  # a plain string
