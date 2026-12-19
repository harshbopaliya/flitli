"""A local log of screen steps, with "undo what you can" (#56). Offline: the
screen agent with a fake mouse and keyboard and a fake control list."""

from __future__ import annotations

import json

from test_screen import FakeReader, raw, shot

from flitli import cli
from flitli.config import load
from flitli.llm.fake import Fake
from flitli.screen import ScreenAgent
from flitli.screen.agent import ScreenHooks, action_from, app_name
from flitli.screen.audit import AuditLog, describe, last_task, read, reversible, undo
from flitli.screen.elements import Snapshot, pick

SECRET = "my secret note for Ravi"


class Keys:
    def __init__(self):
        self.events = []
        self.pos = (0, 0)

    def click(self, x, y, button="left", times=1):
        self.events.append(("click", x, y))
        self.pos = (x, y)

    def scroll(self, x, y, amount):
        self.events.append(("scroll", x, y, amount))
        self.pos = (x, y)

    def type_text(self, text, on_progress=None, cps=45.0, stopped=None):
        self.events.append(("type", text))

    def press(self, keys):
        self.events.append(("key", keys))

    def cursor(self):
        return self.pos


def three_steps(tmp_path, enabled=True, keys=None):
    snap = Snapshot("notes.txt - Notepad", pick([raw("Edit", "Text editor", (100, 100, 400, 300)),
                                                 raw("MenuItem", "Format", (100, 40, 60, 20))]))
    replies = [{"action": "type", "target": 2, "text": SECRET, "why": "write the note"},
               {"action": "key", "keys": "ctrl+b", "why": "make it bold"},
               {"action": "scroll", "target": 2, "amount": -3, "why": "see the end"},
               {"action": "done", "summary": "written"}]
    log = AuditLog(tmp_path / "data", enabled=enabled)
    agent = ScreenAgent(Fake(replies=[json.dumps(r) for r in replies]), shot, keys or Keys(), ScreenHooks(),
                        settle_s=0, reader_factory=lambda: FakeReader(snap), audit=log)
    assert agent.run("write a note") == "written"
    return log


def test_a_three_step_task_leaves_three_lines_and_no_typed_text(tmp_path):
    log = three_steps(tmp_path)
    text = log.path.read_text(encoding="utf-8")
    assert SECRET not in text
    lines = read(tmp_path / "data")
    assert len(lines) == 3
    for line in lines:
        assert {"time", "task", "app", "action", "target", "result", "reversible"} <= set(line)
        assert line["app"] == "Notepad" and line["task"] == log.task and line["result"] == "done"
    assert [ln["action"] for ln in lines] == ["type", "key", "scroll"]
    assert lines[0]["typed_chars"] == len(SECRET) and lines[0]["target"] == "#2 Edit Text editor"
    assert all(ln["reversible"] for ln in lines)
    assert last_task(tmp_path / "data") == lines


def test_undo_runs_newest_first_and_says_why_a_step_stays(tmp_path):
    three_steps(tmp_path)
    clicked = action_from({"action": "click", "x": 5, "y": 5})
    clicked.sx, clicked.sy = 10, 10
    AuditLog(tmp_path / "data", task=last_task(tmp_path / "data")[0]["task"]).step(clicked, "Notepad", "done")
    keys = Keys()
    focused = []
    report = undo(last_task(tmp_path / "data"), keys, focus=lambda name: focused.append(name) or True)
    assert [(e["action"], what) for e, what, _ in report] == [
        ("click", "skipped"), ("scroll", "undone"), ("key", "undone"), ("type", "undone")]
    assert report[0][2] == "what a click changed cannot be known"
    assert keys.events == [("scroll", 300, 250, 3), ("key", "ctrl+b"), ("key", "ctrl+z")]  # reversed, newest first
    assert focused == ["Notepad", "Notepad"]


def test_an_opened_app_is_closed_only_after_a_yes(tmp_path):
    log = AuditLog(tmp_path / "data")
    act = action_from({"action": "open", "app": "notepad"})
    log.step(act, "", "done")
    keys = Keys()
    report = undo(last_task(tmp_path / "data"), keys, confirm=lambda q: False, focus=lambda n: True)
    assert report[0][1:] == ("skipped", "you said no") and keys.events == []
    report = undo(last_task(tmp_path / "data"), keys, confirm=lambda q: True, focus=lambda n: True)
    assert report[0][1] == "undone" and keys.events == [("key", "alt+f4")]


def test_what_cannot_be_reversed_says_why():
    send = action_from({"action": "click", "x": 1, "y": 1, "risky": True})
    assert reversible(send, "done", risky=True)[2].startswith("it sent, deleted or confirmed")
    assert reversible(action_from({"action": "key", "keys": "enter"}), "done") == (False, None, "enter has no known opposite")
    assert reversible(action_from({"action": "type", "text": "x"}), "the user said no")[2] == "it did not run"
    drag = action_from({"action": "drag", "from": 1, "to": 2})
    assert reversible(drag, "done")[2] == "a drop cannot be safely reversed yet"


def test_off_writes_no_file(tmp_path):
    three_steps(tmp_path, enabled=False)
    assert not (tmp_path / "data" / "audit.jsonl").exists()
    assert load().audit_log is True
    assert load(audit_log=False).audit_log is False


def test_window_titles_keep_only_the_app():
    assert app_name("Q3 salaries.xlsx - Excel") == "Excel"
    assert app_name("Inbox (3) - me@x.com - Gmail - Google Chrome") == "Google Chrome"
    assert app_name("") == ""


def test_flitli_audit_lists_the_last_task(tmp_path, capsys, monkeypatch):
    data = load().data_dir
    log = AuditLog(data)
    typed = action_from({"action": "type", "text": SECRET})
    log.step(typed, "Notepad", "done")
    assert cli.main(["audit"]) == 0
    out = capsys.readouterr().out
    assert f"1. type {len(SECRET)} characters in Notepad (can undo)" in out and SECRET not in out
    assert "flitli audit --undo" in out
    assert describe({"action": "click", "target": "#3 Button Send", "app": "Outlook", "result": "the user said no",
                     "reversible": False, "why_not": "it did not run"}) == \
        "click #3 Button Send in Outlook, the user said no (can't undo: it did not run)"
