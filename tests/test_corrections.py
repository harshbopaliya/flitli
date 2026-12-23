"""What the person says while a task runs changes that task. Offline: fake
talkers, a fake model, no microphone and no speakers."""

from __future__ import annotations

import asyncio
import threading

import pytest
from test_lanes import FakeTalker, call, eventually
from test_live_session import BLOCK, talk

from flitli.config import load
from flitli.hands.agent import DoAgent, Hooks, compact, said_note
from flitli.lanes import Lanes
from flitli.live import Live
from flitli.llm.base import Message
from flitli.llm.fake import Fake
from flitli.voice.session import Heard, Link, OnsetLock

LINE = "Theek hai, main notes file bana raha hoon."


class Alive:
    """Stands for the worker thread of a task that is running."""

    def is_alive(self):
        return True


@pytest.fixture
def made(tmp_path, monkeypatch):
    lives = []

    def make(*script, task=True):
        talker = FakeTalker(list(script))
        events: list[tuple] = []
        live = Live(load(None, provider="fake"), events.append, speak=False, cwd=str(tmp_path), screen=False,
                    lanes=True, talker=lambda lane=None: talker)
        lanes = live._lanes_for("hi")
        if task:
            assert lanes.run(call("do_task", brief="Create notes.txt")) == "started"
            live._thread, live._fg_id = Alive(), "1"
            live._link_for_task()
        lives.append(live)
        return live, lanes, talker, events

    yield make
    for live in lives:
        live._end_link()


# ------------------------------------------------------------ A: a correction survives shortening
def test_an_old_result_keeps_what_the_user_said():
    note = said_note('Documents mein "rakho"')
    old = Message("user", "Results:\n\n" + "x" * 900 + "\n\n[2] did not run. " + note)
    out = compact([old, Message("user", "Results:\n\nnew")], full_turns=1, keep_chars=400)
    assert note in out[0].content and "[older output shortened]" in out[0].content
    assert len(out[0].content) < 800


# ------------------------------------------------------------ B: speech over the opening line
def over_line(live, monkeypatch, heard):
    monkeypatch.setattr(live, "_recognise", lambda pcm: heard)
    queued = []
    monkeypatch.setattr(live, "_next_turn", queued.append)
    again = live._false_alarm(b"\1\0" * 100, LINE, threading.Event())
    return again, queued


def test_speech_over_the_opening_line_corrects_the_running_task(made, monkeypatch):
    live, _, _, _ = made()
    heard = Heard("nahi, Documents mein", "hi", calls=[call("correct_task", text="Put it in Documents")])
    again, queued = over_line(live, monkeypatch, heard)
    assert again is False and queued == [] and not live._stopped.is_set()
    assert live._lock.take() == "Put it in Documents" and not live._lock.held


def test_stop_over_the_opening_line_still_stops_at_once(made, monkeypatch):
    live, lanes, _, _ = made()
    _, queued = over_line(live, monkeypatch, Heard("ruko", "hi"))
    assert queued == [] and live._stopped.is_set() and lanes.stopped("1") and not live._lock.held


def test_an_echo_over_the_opening_line_changes_nothing(made, monkeypatch):
    live, lanes, talker, _ = made()
    again, queued = over_line(live, monkeypatch, Heard("main notes file bana raha", "hi"))
    assert again is True and queued == [] and live._lock.take() == "" and not live._lock.held
    assert not lanes.has_correction("1") and talker.turns == []


def test_speech_over_a_line_with_no_task_is_the_next_turn(made, monkeypatch):
    live, _, _, _ = made(task=False)
    _, queued = over_line(live, monkeypatch, Heard("Chrome kholo", "hi"))
    assert len(queued) == 1


# ------------------------------------------------------------ C: the talker only talked
def test_words_the_talker_only_answered_reach_the_doer(made):
    live, _, _, _ = made()
    assert live._heard_mid_task(Heard("Documents mein rakho", "hi", reply="Theek hai.")) == "Documents mein rakho"


@pytest.mark.parametrize("heard", [
    Heard("haan theek hai", "hi", reply="Ji."),
    Heard("thank you", "en", reply="Welcome."),
    Heard("wahan rakho", "hi", reply="Kahan rakhun?"),
])
def test_small_talk_and_a_question_back_are_not_corrections(made, heard):
    live, _, _, _ = made()
    assert live._heard_mid_task(heard) == ""


def test_flitlis_own_words_are_not_a_correction(made):
    live, lanes, _, _ = made()
    lanes.said_lines.append(f"flitli: {LINE}")
    assert live._heard_mid_task(Heard("main notes file bana raha", "hi", reply="Ji.")) == ""


# ------------------------------------------------------------ D: the talker is reminded once
def test_the_talker_is_told_once_that_a_change_is_correct_task(made):
    live, _, talker, _ = made()
    live._remind_talker()
    live._remind_talker()
    live._link.ask("say", "x")  # everything sent before it has arrived
    assert [n for n in talker.notes if "correct_task" in n] == [
        "[task] task 1 (Create notes.txt) is running: a change to it is correct_task for that task, not do_task"]


def test_the_reminder_goes_before_the_mid_task_hearing():
    order = []

    class Session(FakeTalker):
        async def hear(self, pcm_, rate=16000):
            order.append("hear")
            return Heard("x")

    link = Link(lambda: Session([]), OnsetLock(), before_hear=lambda: order.append("before"))
    speech = talk(seed=5)
    for i in range(0, len(speech), BLOCK):
        link.feed(speech[i:i + BLOCK])
    link.drain()
    link.end()
    assert order[:2] == ["before", "hear"]


# ------------------------------------------------------------ E, F: which task, and a task that is ending
def test_a_correction_with_no_number_goes_to_the_foreground_task():
    lanes = Lanes(lambda *a: None, speak=lambda *a: None)
    lanes.run(call("do_task", brief="A"))
    lanes.run(call("do_task", brief="B"))
    assert lanes.run(call("correct_task", text="blue")) == "passed to the task"
    assert lanes.has_correction("1") and not lanes.has_correction("2")


def test_a_correction_for_a_finishing_task_starts_a_follow_up():
    lanes = Lanes(lambda *a: None, speak=lambda *a: None)
    lanes.run(call("do_task", brief="A"))
    lanes.closing("1")
    answer = lanes.run(call("correct_task", text="blue"))
    assert "call do_task" in answer and not lanes.has_correction("1") and not lanes.open_foreground()


def test_the_agent_says_it_is_closing_before_its_last_line(tmp_path):
    order = []
    hooks = Hooks(confirm=lambda q: True, say=lambda t: order.append("say"), closing=lambda: order.append("closing"))
    asyncio.run(DoAgent(Fake(replies=['done "ho gaya"']), hooks, str(tmp_path), cwd=str(tmp_path)).run("x"))
    assert order == ["closing", "say"]


# ------------------------------------------------------------ G: a wait ends for a correction
@pytest.mark.parametrize("held", [False, True])
def test_a_wait_ends_when_a_correction_is_pending(held):
    lanes = Lanes(lambda *a: None, speak=lambda *a: None)
    lanes.run(call("do_task", brief="A"))
    pending = []

    def until_changed(limit_s, stopped):
        assert not stopped()
        pending.append(True) if held else lanes.run(call("correct_task", text="blue"))
        assert stopped()
        return False

    out = lanes.wait("a download", until_changed, "1", pending=lambda: bool(pending))
    assert out.startswith("the user said something")


# ------------------------------------------------------------ H: speech that could not be understood
def test_a_mid_task_hearing_error_is_told():
    errors = []

    class Broken(FakeTalker):
        async def hear(self, pcm_, rate=16000):
            raise RuntimeError("speech to text failed")

    lock = OnsetLock()
    link = Link(lambda: Broken([]), lock, on_error=errors.append)
    speech = talk(seed=7)
    for i in range(0, len(speech), BLOCK):
        link.feed(speech[i:i + BLOCK])
    link.drain()
    assert eventually(lambda: bool(errors)) and not lock.held
    link.end()


# ------------------------------------------------------------ I: speech over the doer's own line
def barged(live, monkeypatch, heard):
    stops = []
    monkeypatch.setattr(live, "_recognise", lambda pcm: heard)
    monkeypatch.setattr(live, "stop", lambda: stops.append(True))
    live._unsaid = ("", "hi", LINE)
    live._barged(b"\1\0" * 100, finished=False)
    return stops


def test_words_over_the_doers_line_are_a_correction(made, monkeypatch):
    live, _, _, _ = made()
    assert barged(live, monkeypatch, Heard("Documents mein rakho", "hi", reply="Theek hai.")) == []
    assert live._lock.take() == "Documents mein rakho" and live._pending == b""


@pytest.mark.parametrize("said", ["ruko", "stop it", "bas karo"])
def test_a_stop_word_over_the_doers_line_still_stops(made, monkeypatch, said):
    live, _, _, _ = made()
    assert barged(live, monkeypatch, Heard(said, "hi")) == [True]


def test_an_echo_over_the_doers_line_does_nothing(made, monkeypatch):
    live, _, _, _ = made()
    assert barged(live, monkeypatch, Heard("main notes file bana raha", "hi")) == []
    assert live._lock.take() == "" and live._pending == b""


# ------------------------------------------------------------ J: a screen run ends for a correction
def test_a_correction_the_talker_passed_ends_the_screen_run(made):
    from test_screen import FakeControl, agent

    from flitli.screen.agent import CORRECTED

    live, lanes, _, _ = made()
    assert live._hold() is False
    lanes.run(call("correct_task", text="the other button"))
    control = FakeControl()
    screen, _, _, _ = agent([{"action": "click", "x": 1, "y": 1, "why": "OK"}], control, hold=live._hold)
    assert screen.run("click OK") == CORRECTED and control.calls == []
    assert live._interject() == "the other button" and live._hold() is False  # the doer takes it, once


@pytest.mark.parametrize("background", [False, True])
def test_the_doer_gives_each_task_its_own_hold(made, monkeypatch, background):
    from flitli import llm
    from flitli.screen import setup

    live, lanes, _, _ = made()
    live.screen = True
    got = {}
    monkeypatch.setattr(llm, "get_task_model", lambda *a, **k: Fake(replies=['done "ok"']))
    monkeypatch.setattr(setup, "make_gui", lambda *a, **k: got.update(k) or (lambda goal: "ok"))
    monkeypatch.setattr(live, "_front", lambda: "")
    live.follow = None
    live._run_doer("x", "hi", lanes, "1", background=background)
    lanes.run(call("do_task", brief="B"))
    live._fg_id = "2"
    assert got["hold"]() is False
    lanes.tasks["2"].corrections.append("blue")
    assert got["hold"]() is (not background)


# ------------------------------------------------------------ K: a line spoken while the task already runs
def test_the_microphone_is_open_over_a_line_while_a_task_runs(made):
    live, _, _, _ = made()
    live.barge_in, live.overhear, live._task = True, lambda cut, until: None, object()
    assert live._can_overhear()
    live._task = None


def test_no_step_runs_while_they_talk_over_a_line(made, monkeypatch):
    live, _, _, _ = made()
    seen = []

    class Cut:
        cut_in = True

        def __init__(self, **kw):
            pass

        def audio(self):
            seen.append(live._lock.held)  # still held while the recording ends
            return b"\1\0" * 100

    monkeypatch.setattr("flitli.voice.barge.BargeIn", Cut)
    live.overhear = lambda cut, until: None
    pcm = live._overheard(lambda echo: None, threading.Event())
    assert seen == [True] and live._lock.held
    monkeypatch.setattr(live, "_recognise", lambda pcm: Heard("nahi, Documents mein", "hi", calls=[
        call("correct_task", text="Put it in Documents")]))
    live._false_alarm(pcm, LINE, threading.Event())
    assert not live._lock.held and live._lock.take() == "Put it in Documents"
