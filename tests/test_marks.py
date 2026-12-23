"""Guide-mode marks: by control number, drawn on the click-through stage."""

from __future__ import annotations

import json
from types import SimpleNamespace

from flitli.llm.fake import Fake
from flitli.screen import ScreenAgent, parse_action
from flitli.screen.agent import ScreenHooks
from flitli.screen.elements import Element, Snapshot
from flitli.ui.stage import MARK_MS, Marks


def guide(marks, **kw):
    snap = Snapshot("Editor", [Element(1, "Button", "Save", (20, 30, 100, 40)),
                               Element(2, "Button", "Open", (200, 30, 100, 40))])
    model = Fake(replies=[json.dumps({"action": "guide", "target": 1, "why": "here", "marks": marks})])
    shown = []
    agent = ScreenAgent(model, lambda: None, None, ScreenHooks(show=shown.append), controls_only=True,
                        reader_factory=lambda: SimpleNamespace(snapshot=lambda: snap), **kw)
    return agent.run("where"), shown, model


def test_marks_are_sent_by_control_number():
    result, shown, model = guide([{"target": 2, "shape": "arrow", "label": "then this"},
                                  {"target": 99, "shape": "circle"}, {"target": 1, "shape": "star"}],
                                 guide_only=True)
    assert result == "Shown: here"
    assert shown[-1]["marks"] == [{"box": (200, 30, 100, 40), "shape": "arrow", "label": "then this"}]
    assert '"marks"' in model.seen[0][0].content


def test_at_most_five_and_bad_ones_are_left_out():
    act = parse_action(json.dumps({"action": "guide", "target": 1,
                                   "marks": ["x", {"shape": "arrow"}] + [{"target": "#3", "label": "a" * 80}] * 9}))
    assert len(act.marks) == 5 and act.marks[0] == {"target": 3, "shape": "circle", "label": "a" * 30}
    assert parse_action('{"action": "guide", "target": 1, "marks": 7}').marks == []


def test_the_ordinary_prompt_does_not_mention_marks():
    _, shown, model = guide([{"target": 2}])
    assert "marks" not in model.seen[0][0].content and not shown


class Canvas:
    def __init__(self):
        self.items, self.timers, self.n = {}, {}, 0

    def _add(self, kind, coords, options):
        self.n += 1
        self.items[self.n] = (kind, coords, options)
        return self.n

    def create_oval(self, *c, **o):
        return self._add("oval", c, o)

    def create_line(self, *c, **o):
        return self._add("line", c, o)

    def create_text(self, *c, **o):
        return self._add("text", c, o)

    def create_rectangle(self, *c, **o):
        return self._add("rectangle", c, o)

    def bbox(self, item):
        x, y = self.items[item][1]
        return x - 10, y - 10, x + 10, y

    def tag_raise(self, *_):
        pass

    def delete(self, item):
        del self.items[item]

    def after(self, ms, fn):
        self.timers["t"] = (ms, fn)
        return "t"

    def after_cancel(self, name):
        self.timers.pop(name)


def stage():
    return SimpleNamespace(canvas=Canvas(), height=600, to_canvas=lambda x, y: (x + 100, y))


def test_shapes_replace_each_other_and_time_out():
    s = stage()
    marks = Marks(s)
    marks.show([{"box": (0, 10, 40, 20), "shape": shape, "label": ""} for shape in ("circle", "underline", "arrow")])
    kinds = [k for k, _, _ in s.canvas.items.values()]
    assert kinds == ["oval", "line", "line"]
    assert s.canvas.items[1][1] == (92, 2, 148, 38)  # screen box moved onto the canvas
    marks.show([{"box": (0, 10, 40, 20), "shape": "circle", "label": "Save"}])
    assert sorted(k for k, _, _ in s.canvas.items.values()) == ["oval", "rectangle", "text"]
    ms, fire = s.canvas.timers["t"]
    assert ms == MARK_MS == 12000
    fire()
    assert not s.canvas.items and marks.timer is None


def test_clear_cancels_the_timer_and_an_arrow_stays_on_screen():
    s = stage()
    marks = Marks(s)
    marks.show([{"box": (-100, 560, 40, 30), "shape": "arrow", "label": ""}])  # bottom-left corner
    x1, y1, x2, y2 = s.canvas.items[1][1]
    assert x1 > x2 >= 0 and y1 < y2 <= 600
    marks.clear()
    assert not s.canvas.items and not s.canvas.timers
    marks.show([])
    assert not s.canvas.timers
