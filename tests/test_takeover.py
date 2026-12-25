"""Moving the mouse pauses a screen task; it goes on with a fresh look once the
mouse rests. Fake screen, mouse and model."""

from __future__ import annotations

from flitli.llm.fake import Fake
from flitli.screen import ScreenAgent
from flitli.screen.agent import TAKEN_OVER, ScreenHooks
from flitli.screen.capture import Shot

CLICK = '{"action": "click", "x": 5, "y": 5, "why": "one"}'
CLICK2 = '{"action": "click", "x": 50, "y": 5, "why": "two"}'
DONE = '{"action": "done", "summary": "ok"}'


class Mouse:
    """After the first click the person moves it `moves` times, then rests."""

    def __init__(self, moves=1):
        self.calls, self.pos, self.moves, self.reads = [], (0, 0), moves, 0

    def click(self, x, y, button="left", times=1):
        self.calls.append((x, y))
        self.pos = (x, y)

    def cursor(self):
        if self.calls and self.reads < self.moves:
            self.reads += 1
            self.pos = (500 + 20 * self.reads, 500)
        return self.pos


def make(replies, mouse, still_s=0.05, wait_s=2.0, **hooks):
    model = Fake(replies=list(replies))
    agent = ScreenAgent(model, lambda: Shot(b"png", 1000, 500, 1.0), mouse, ScreenHooks(**hooks), settle_s=0,
                        still_s=still_s, takeover_wait_s=wait_s)
    return agent, model


def test_pauses_then_goes_on_with_a_fresh_look():
    mouse = Mouse(moves=4)
    agent, model = make([CLICK, CLICK2, DONE], mouse)
    assert agent.run("x") == "ok"
    assert mouse.calls == [(5, 5), (50, 5)]
    assert mouse.reads == 4  # it waited for the hand to stop
    again = model.seen[1]
    assert len(again) == 2 and "used the mouse" in again[-1].content  # a fresh prompt


def test_the_rest_of_an_answer_is_dropped():
    batch = '{"actions": [' + CLICK + ", " + CLICK2 + "]}"
    mouse = Mouse()
    agent, model = make([batch, DONE], mouse)
    assert agent.run("x") == "ok"
    assert mouse.calls == [(5, 5)]
    assert len(model.seen) == 2


def test_a_mouse_that_never_rests_ends_the_task():
    mouse = Mouse(moves=10 ** 9)
    agent, _ = make([CLICK, CLICK2], mouse, wait_s=0.2)
    assert agent.run("x") == TAKEN_OVER
    assert mouse.calls == [(5, 5)]


def test_stop_during_the_pause_is_immediate():
    mouse = Mouse(moves=10 ** 9)
    agent, _ = make([CLICK, CLICK2], mouse, wait_s=30, stopped=lambda: mouse.reads > 3)
    assert agent.run("x") == "stopped by the user"
    assert mouse.calls == [(5, 5)] and mouse.reads < 10


def test_the_pill_stop_ends_the_pause():
    mouse = Mouse(moves=10 ** 9)
    agent, _ = make([CLICK, CLICK2], mouse, wait_s=30, gate=lambda: mouse.reads < 3)
    assert agent.run("x") == "stopped by the user"
    assert mouse.calls == [(5, 5)]


def test_a_spoken_correction_during_the_pause_ends_the_goal():
    mouse = Mouse()
    agent, _ = make([CLICK, CLICK2], mouse, hold=lambda: mouse.reads > 0)
    assert "change" in agent.run("x")
    assert mouse.calls == [(5, 5)]


class QuickHand(Mouse):
    """The hand moves right after the agent's own click: Windows can't tell whose input it was yet."""

    def __init__(self, person):
        super().__init__(moves=4)
        self.person, self.asked = person, 0

    def human_input(self):
        self.asked += 1
        return self.person and self.asked > 1


def test_a_hand_right_after_a_click_is_seen_a_moment_later():
    mouse, logs = QuickHand(person=True), []
    agent, _ = make([CLICK, CLICK2, DONE], mouse, log=logs.append)
    assert agent.run("x") == "ok"
    assert any("you have the mouse" in line for line in logs)


def test_a_window_that_moves_the_pointer_is_not_a_hand():
    mouse, logs = QuickHand(person=False), []
    agent, _ = make([CLICK, CLICK2, DONE], mouse, log=logs.append)
    assert agent.run("x") == "ok"
    assert not any("you have the mouse" in line for line in logs)


def test_the_place_goes_with_each_click():
    from flitli.screen.control import Windows

    sent = []

    class Control(Windows):
        def __init__(self):
            pass

        move = lambda self, x, y: None  # noqa: E731
        _to = lambda self, x, y: ("to", x, y)  # noqa: E731
        _mouse = lambda self, flags, data=0: flags  # noqa: E731
        _send = lambda self, *inputs: sent.append(inputs)  # noqa: E731

    Control().click(5, 6, times=2)
    Control().scroll(7, 8, 1)
    assert [batch[0] for batch in sent] == [("to", 5, 6), ("to", 5, 6), ("to", 7, 8)]
