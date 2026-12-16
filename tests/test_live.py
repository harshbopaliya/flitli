"""opendive live: the flow behind the floating bar (no window, no network)."""

from __future__ import annotations

import threading

from opendive.config import load
from opendive.live import Live, pretty_step


def _live(tmp_path, monkeypatch, replies, stt="fake:Desktop par notes.txt banao"):
    monkeypatch.setenv("OPENDIVE_FAKE_REPLIES", "\n---\n".join(replies))
    cfg = load(None, provider="fake", stt=stt)
    events: list[tuple] = []
    return Live(cfg, events.append, speak=False, cwd=str(tmp_path)), events


def kinds(events):
    return [e[1] for e in events if e[0] == "state"]


def test_spoken_task_runs_and_reports_each_step(tmp_path, monkeypatch):
    live, events = _live(tmp_path, monkeypatch, ['write "notes.txt" <<EOF\nnamaste\nEOF', 'done "notes.txt bana di"'])
    live.work(pcm=b"\0\0" * 1600)
    assert ("heard", "Desktop par notes.txt banao") in events
    assert kinds(events) == ["hearing", "thinking", "acting", "speaking", "done"]
    assert ("state", "acting", "Writing notes.txt", "Desktop par notes.txt banao") in events
    assert events[-1][2] == "notes.txt bana di"
    assert (tmp_path / "notes.txt").read_text(encoding="utf-8") == "namaste\n"


def test_question_waits_for_the_answer(tmp_path, monkeypatch):
    (tmp_path / "a.txt").write_text("old", encoding="utf-8")
    live, events = _live(tmp_path, monkeypatch, ['write "a.txt" <<EOF\nnew\nEOF', 'done "ok"'])
    posted = live.post

    def post(event):  # answer yes as soon as the bar would show the question
        posted(event)
        if event[:2] == ("state", "asking"):
            threading.Timer(0.05, live.answer, args=(True,)).start()

    live.post = post
    live.work(text="a.txt badlo")
    assert "asking" in kinds(events)
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "new\n"


def test_stop_during_a_question_runs_nothing_more(tmp_path, monkeypatch):
    (tmp_path / "a.txt").write_text("old", encoding="utf-8")
    live, events = _live(tmp_path, monkeypatch, ['write "a.txt" <<EOF\nnew\nEOF', 'done "ok"'])
    posted = live.post

    def post(event):
        posted(event)
        if event[:2] == ("state", "asking"):
            threading.Timer(0.05, live.stop).start()

    live.post = post
    live.work(text="a.txt badlo")
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "old"
    assert events[-1][1:3] == ("idle", "Stopped")


def test_nothing_heard_is_a_plain_message(tmp_path, monkeypatch):
    live, events = _live(tmp_path, monkeypatch, ['done "x"'], stt="fake:")
    live.work(pcm=b"\0\0")
    assert events[-1][1:3] == ("error", "I didn't catch that")


def test_pretty_steps_are_plain():
    assert pretty_step('write "C:/x/game/snake.py" <<EOF') == "Writing snake.py"
    assert pretty_step('write "a/b.py" <<EOF  (12 lines)') == "Writing b.py"
    assert pretty_step('browser open https://irctc.co.in') == "Opening https://irctc.co.in"
    assert pretty_step('app libreoffice --headless') == "Using libreoffice"
    assert pretty_step('run "New-Item x"').startswith("Running: New-Item")
