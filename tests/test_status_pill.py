"""The status pill (#42): Pause, Stop and "Step 3 of 6". Offline: the run
state, the agent loop with scripted models, and, when a display is there,
the pill window itself."""

from __future__ import annotations

import asyncio
import json
import threading

import pytest
from test_lanes import eventually

from flitli import llm
from flitli.config import ConfigError, load
from flitli.hands.agent import DoAgent, Hooks
from flitli.hands.filetree import FileTree
from flitli.live import Live
from flitli.llm.fake import Fake
from flitli.runstate import PAUSED, RUNNING, STOPPING, RunState, pill_text
from flitli.screen import ScreenAgent
from flitli.screen.agent import ScreenHooks
from flitli.screen.capture import Shot


def test_running_to_paused_to_running():
    seen = []
    rs = RunState(on_change=seen.append)
    assert rs.pause() and rs.paused and rs.state == PAUSED
    assert not rs.pause()  # already paused
    assert rs.resume() and rs.state == RUNNING
    assert rs.toggle() == PAUSED and rs.toggle() == RUNNING
    assert seen == [PAUSED, RUNNING, PAUSED, RUNNING]


def test_running_to_stopping_and_a_new_task_runs_again():
    rs = RunState()
    rs.stop()
    assert rs.stopping and not rs.pause() and not rs.resume() and rs.toggle() == STOPPING
    assert rs.gate() is False
    rs.progress(3, 6)
    rs.reset()
    assert rs.state == RUNNING and (rs.step, rs.total) == (0, 0) and rs.gate() is True


def test_the_gate_waits_while_paused_and_lets_go_on_resume_or_stop():
    rs = RunState()
    rs.pause()
    out = []
    t = threading.Thread(target=lambda: out.append(rs.gate()))
    t.start()
    t.join(0.3)
    assert t.is_alive() and out == []  # waiting
    rs.resume()
    t.join(5)
    assert out == [True]

    rs.pause()
    t = threading.Thread(target=lambda: out.append(rs.gate()))
    t.start()
    rs.stop()
    t.join(5)
    assert out == [True, False]  # Stop while paused: no step starts


def test_the_pill_text():
    assert pill_text(RUNNING) == "Working"
    assert pill_text(RUNNING, 3, 6) == "Working · Step 3 of 6"
    assert pill_text(PAUSED, 3, 2) == "Paused · Step 3 of 3"
    assert pill_text(STOPPING, 1, 1) == "Stopping · Step 1 of 1"


def test_the_setting_hides_the_pill(monkeypatch):
    assert load().status_pill is True
    monkeypatch.setenv("FLITLI_STATUS_PILL", "off")
    assert load().status_pill is False
    monkeypatch.setenv("FLITLI_STATUS_PILL", "sometimes")
    with pytest.raises(ConfigError):
        load()


def write(name):
    return f'write "{name}" <<EOF\nx\nEOF'


def doer(tmp_path, replies, rs, progress=None):
    hooks = Hooks(confirm=lambda q: True, say=lambda s: None, gate=rs.gate,
                  progress=progress or (lambda step, total: rs.progress(step, total)))
    return DoAgent(Fake(replies=replies), hooks, str(tmp_path / "data"), cwd=str(tmp_path),
                   tree=FileTree(tmp_path / "data", roots=[tmp_path]))


def test_pause_ends_the_current_step_and_blocks_new_ones_until_resumed(tmp_path):
    rs = RunState()
    counts = []

    def progress(step, total):
        rs.progress(step, total)
        counts.append((step, total))
        if step == 2:
            rs.pause()  # pressed while step 2 runs

    agent = doer(tmp_path, ["\n".join([write("a.txt"), write("b.txt"), write("c.txt")]), 'done "ok"'], rs, progress)
    result = []
    t = threading.Thread(target=lambda: result.append(asyncio.run(agent.run("make three files"))))
    t.start()
    assert eventually(lambda: (tmp_path / "b.txt").exists())
    t.join(0.3)
    assert t.is_alive() and not (tmp_path / "c.txt").exists()  # step 2 finished, step 3 waits
    rs.resume()
    t.join(10)
    assert result[0].done and (tmp_path / "c.txt").exists()
    assert counts[:3] == [(1, 3), (2, 3), (3, 3)]  # the live step count


def test_stop_ends_the_task_without_starting_another_step(tmp_path):
    rs = RunState()

    def progress(step, total):
        if step == 1:
            rs.stop()  # pressed while step 1 runs

    agent = doer(tmp_path, ["\n".join([write("a.txt"), write("b.txt")]), 'done "ok"'], rs, progress)
    out = asyncio.run(agent.run("make two files"))
    assert out.summary == "Stopped by the user."
    assert (tmp_path / "a.txt").exists() and not (tmp_path / "b.txt").exists()


def test_the_screen_agent_checks_the_gate_before_each_step():
    clicks = []

    class Mouse:
        def click(self, x, y, button="left", times=1):
            clicks.append((x, y))

        def cursor(self):
            return (0, 0)

    rs = RunState()
    rs.stop()
    model = Fake(replies=[json.dumps({"action": "click", "x": 5, "y": 5, "why": "open"})])
    screen = ScreenAgent(model, lambda: Shot(b"\x89PNG", 100, 100, 1.0), Mouse(), ScreenHooks(gate=rs.gate), settle_s=0)
    assert "stopped by the user" in screen.run("open it") and clicks == []


def test_live_counts_steps_and_its_pause_and_stop_reach_the_agent(tmp_path, monkeypatch):
    model = Fake(replies=["\n".join([write("a.txt"), write("b.txt")]), 'done "ok"', 'done "again"'])
    monkeypatch.setattr(llm, "get_task_model", lambda *a, **k: model)
    events: list[tuple] = []
    live = Live(load(None, provider="fake"), events.append, speak=False, cwd=str(tmp_path), screen=False,
                barge_in=False, lanes=False)
    live.work(text="make two files")
    assert ("progress", 1, 2) in events and ("progress", 2, 2) in events
    assert live.toggle_pause() == PAUSED and ("run", PAUSED) in events
    assert live.resume() and ("run", RUNNING) in events
    live.stop()
    assert live.run_state.stopping and ("run", STOPPING) in events
    live.start_text("again")  # a new task runs again
    live._thread.join(10)
    assert live.run_state.state == RUNNING and any(e[:3] == ("state", "done", "again") for e in events)


def test_the_pill_window_shows_the_step_and_its_buttons_work():
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    from flitli.ui.status import StatusPill

    clicked = []
    try:
        root.withdraw()
        pill = StatusPill(root, on_pause=lambda: clicked.append("pause"), on_stop=lambda: clicked.append("stop"))
        pill.show(RUNNING, 3, 6, (500, 500, 64))
        assert pill.shown and pill.label.cget("text") == "Working · Step 3 of 6"
        assert pill.pause.cget("text") == "Pause"
        pill.pause.invoke()
        pill.show(PAUSED, 3, 6, (500, 500, 64))
        assert pill.pause.cget("text") == "Resume" and pill.label.cget("text") == "Paused · Step 3 of 6"
        pill.stop.invoke()
        pill.show(STOPPING, 3, 6, (500, 500, 64))
        assert str(pill.pause.cget("state")) == "disabled" and str(pill.stop.cget("state")) == "disabled"
        assert clicked == ["pause", "stop"]
        pill.hide()
        assert not pill.shown
    finally:
        root.destroy()
