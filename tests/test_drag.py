"""Drag and drop, and press-and-hold, for the screen agent (#94). Offline:
a fake mouse that records every event, fake models and fake control lists."""

from __future__ import annotations

import asyncio
import json

import pytest
from test_screen import FakeReader, raw, shot

from flitli.config import ConfigError, load
from flitli.llm.fake import Fake
from flitli.screen import ScreenAgent
from flitli.screen.agent import ScreenHooks, action_from, format_planned_step, parse_action, spot
from flitli.screen.control import drag, path
from flitli.screen.elements import Snapshot, pick
from flitli.screen.guard import RiskGuard, check_rules


class Mouse:
    """A fake mouse: records glide, button, click and the rest, in order."""

    def __init__(self, fail_at: int | None = None):
        self.events: list[tuple] = []
        self.pos = (0, 0)
        self.fail_at = fail_at  # the glide number that raises, to test the button is still released

    def glide(self, x, y):
        glides = sum(1 for e in self.events if e[0] == "glide")
        if self.fail_at is not None and glides == self.fail_at:
            raise OSError("the pointer could not move")
        self.events.append(("glide", x, y))
        self.pos = (x, y)

    def button(self, down, which="left"):
        self.events.append(("down" if down else "up", which, *self.pos))

    def click(self, x, y, button="left", times=1):
        self.events.append(("click", x, y))

    def scroll(self, x, y, amount):
        self.events.append(("scroll", x, y))

    def type_text(self, text, on_progress=None, cps=45.0, stopped=None):
        self.events.append(("type", text))

    def press(self, keys):
        self.events.append(("key", keys))

    def cursor(self):
        return self.pos


def files():
    return Snapshot("Explorer", pick([raw("ListItem", "report.pdf", (100, 100, 80, 20)),
                                      raw("ListItem", "Invoices", (300, 100, 80, 20)),
                                      raw("ListItem", "Recycle Bin", (500, 100, 80, 20)),
                                      raw("Slider", "Volume", (100, 300, 200, 20))]))


def screen_agent(replies, mouse=None, confirm=lambda q: True, snap=None, **kw):
    asked = []
    shown = []
    model = Fake(replies=[json.dumps(r) for r in replies])
    hooks = ScreenHooks(confirm=lambda q: asked.append(q) or confirm(q), show=shown.append)
    a = ScreenAgent(model, shot, mouse or Mouse(), hooks, settle_s=0, drag_pause_s=0,
                    reader_factory=(lambda: FakeReader(snap or files())), **kw)
    return a, model, asked, shown


# ------------------------------------------------------------ the mouse events
def test_a_drag_is_button_down_at_the_start_moves_then_button_up_at_the_end():
    m = Mouse()
    slept = []
    drag(m, 10, 20, 110, 220, steps=4, pause=0.01, sleep=slept.append)
    assert m.events[0] == ("glide", 10, 20)
    assert m.events[1] == ("down", "left", 10, 20)
    assert m.events[2:6] == [("glide", 35, 70), ("glide", 60, 120), ("glide", 85, 170), ("glide", 110, 220)]
    assert m.events[-1] == ("up", "left", 110, 220)
    assert slept and all(s == 0.01 for s in slept)  # a short pause between moves, so apps see motion


def test_the_button_is_released_even_when_a_move_fails():
    m = Mouse(fail_at=2)
    with pytest.raises(OSError):
        drag(m, 0, 0, 100, 0, steps=5, pause=0, sleep=lambda s: None)
    assert m.events[-1][0] == "up" and [e[0] for e in m.events].count("down") == 1


def test_a_stopped_task_lets_go_midway():
    m = Mouse()
    moves = []
    drag(m, 0, 0, 100, 0, steps=10, pause=0, sleep=lambda s: None, stopped=lambda: len(moves.append(1) or moves) > 3)
    assert m.events[-1][0] == "up" and sum(1 for e in m.events if e[0] == "glide") < 10


def test_the_path_is_even_and_ends_at_the_drop():
    assert path(0, 0, 10, 0, steps=5) == [(2, 0), (4, 0), (6, 0), (8, 0), (10, 0)]
    assert path(5, 5, 5, 5, steps=0) == [(5, 5)]


# ------------------------------------------------------------ reading the step
@pytest.mark.parametrize("value, expected", [
    (12, (12, None, None)), ("#12", (12, None, None)), ([412, 230], (None, 412.0, 230.0)),
    ("412, 230", (None, 412.0, 230.0)), ({"x": 1, "y": 2}, (None, 1.0, 2.0)), ({"target": 3}, (3, None, None)),
])
def test_a_drag_end_is_a_list_number_or_x_y(value, expected):
    assert spot(value) == expected


def test_drag_press_and_release_steps_are_checked():
    act = parse_action('{"action": "drag", "from": 1, "to": [640, 200], "why": "move it"}')
    assert (act.target, act.to_target, act.tx, act.ty) == (1, None, 640.0, 200.0)
    assert action_from({"action": "press", "target": 4}).target == 4
    assert action_from({"action": "release"}).target is None  # where the pointer is
    for bad in ({"action": "drag", "from": 1}, {"action": "drag", "to": 2}, {"action": "drag", "from": "here", "to": 2},
                {"action": "press"}):
        with pytest.raises(ValueError):
            action_from(bad)


# ------------------------------------------------------------ in the screen agent
def test_a_drag_by_list_numbers_resolves_to_the_controls_centres():
    m = Mouse()
    a, model, asked, shown = screen_agent([{"action": "drag", "from": 1, "to": 2, "why": "move the report"},
                                           {"action": "done", "summary": "moved"}], m)
    assert a.run("put report.pdf in Invoices") == "moved"
    downs = [e for e in m.events if e[0] in ("down", "up")]
    assert downs == [("down", "left", 140, 110), ("up", "left", 340, 110)]  # the centres of #1 and #2
    assert asked == []  # into a named folder: no question
    assert any(e.get("kind") == "drag" and (e["x"], e["y"], e["x2"], e["y2"]) == (140, 110, 340, 110) for e in shown)
    assert "drag from #1 to #2" in model.seen[1][-1].content  # the model sees what it did


def test_a_drag_by_screenshot_pixels_is_scaled_to_the_screen():
    m = Mouse()
    a, *_ = screen_agent([{"action": "drag", "from": [10, 20], "to": [110, 20], "why": "move the slider"},
                          {"action": "done", "summary": "ok"}], m, snap=Snapshot("App", []))
    a.run("x")
    downs = [e for e in m.events if e[0] in ("down", "up")]
    assert downs == [("down", "left", 30, 40), ("up", "left", 230, 40)]  # shot(): scale 2, left 10


def test_a_drop_into_the_recycle_bin_or_an_unnamed_place_asks_first():
    m = Mouse()
    a, _, asked, _ = screen_agent([{"action": "drag", "from": 1, "to": 3, "why": "tidy up"},
                                   {"action": "done", "summary": "ok"}], m, confirm=lambda q: False)
    a.run("x")
    assert asked and not any(e[0] == "down" for e in m.events)
    assert check_rules(action_from({"action": "drag", "from": 1, "to": [5, 5]}),
                       "ListItem report.pdf -> a place with no name").decision == "ask"
    assert check_rules(action_from({"action": "drag", "from": 4, "to": [5, 5]}),
                       "Slider Volume -> a place with no name").decision == "allow"
    verdict = asyncio.run(RiskGuard().check(action_from({"action": "drag", "from": 1, "to": 2}),
                                            "ListItem report.pdf -> ListItem Invoices"))
    assert verdict.decision == "allow"


def test_press_and_release_hold_the_button_between_steps():
    m = Mouse()
    a, *_ = screen_agent([{"action": "press", "target": 4, "why": "hold"},
                          {"action": "release", "x": 150, "y": 160, "why": "let go"},
                          {"action": "done", "summary": "ok"}], m)
    a.run("x")
    kinds = [e[0] for e in m.events]
    assert kinds == ["glide", "down", "glide", "up"] and m.events[1][2:] == (200, 310)


def test_a_button_still_held_when_the_goal_ends_is_released():
    m = Mouse()
    a, *_ = screen_agent([{"action": "press", "target": 4, "why": "hold"}, {"action": "done", "summary": "ok"}], m)
    a.run("x")
    assert [e[0] for e in m.events][-1] == "up"


def test_dry_run_shows_the_drag_and_does_not_move_the_mouse():
    class Strict(Mouse):
        def glide(self, x, y):
            raise AssertionError("no mouse in dry-run")

        def button(self, down, which="left"):
            raise AssertionError("no mouse in dry-run")

    printed = []
    a, _, _, shown = screen_agent([{"action": "drag", "from": 1, "to": 2, "why": "move the report"},
                                   {"action": "done", "summary": "planned"}], Strict(), dry_run=True,
                                  printer=printed.append)
    out = a.run("x")
    assert "1. drag from #1 ListItem report.pdf to #2 ListItem Invoices" in out
    plans = [e for e in shown if e.get("kind") == "plan"]
    assert plans and plans[0]["action"] == "drag"


def test_the_planned_line_for_pixels():
    act = action_from({"action": "drag", "from": [1, 2], "to": [30, 40], "why": "slide"})
    assert format_planned_step(1, act) == "1. drag from (1, 2) to (30, 40) — slide"


def test_the_drag_pause_is_a_setting(monkeypatch):
    assert load().drag_pause_ms == 20
    assert load(drag_pause_ms=80).drag_pause_ms == 80
    monkeypatch.setenv("FLITLI_DRAG_PAUSE_MS", "9000")
    with pytest.raises(ConfigError, match="between 0 and 500"):
        load()
