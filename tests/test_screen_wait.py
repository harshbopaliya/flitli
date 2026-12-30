"""A screen wait for words to show or go, checked on the controls with no
model call (idea from BUA Dive's semantic waits)."""

from __future__ import annotations

import time

import pytest
from test_screen import FakeControl, agent, raw

from flitli.screen import agent as agent_mod
from flitli.screen import parse_action
from flitli.screen.elements import Snapshot, pick


@pytest.fixture(autouse=True)
def fast_poll(monkeypatch):
    monkeypatch.setattr(agent_mod, "WAIT_POLL_S", 0.01)


class CountingReader:
    """Shows `before` for the first `reads` reads, then `after`."""

    def __init__(self, before, after, reads):
        self.before, self.after, self.left, self.count = before, after, reads, 0

    def snapshot(self):
        self.count += 1
        if self.left > 0:
            self.left -= 1
            return self.before
        return self.after


def _snap(*names, focused_value=""):
    items = [raw("Text", n, (10, 40 + 40 * i, 300, 30)) for i, n in enumerate(names)]
    if focused_value:
        items.append(raw("Edit", "Search", (10, 10, 300, 28), focused=True, value=focused_value))
    return Snapshot("Uploader - Chrome", pick(items))


def test_wait_reads_until_gone_and_seconds():
    act = parse_action('{"action": "wait", "gone": "Uploading", "seconds": 30, "why": "upload"}')
    assert (act.gone, act.until, act.seconds) == ("Uploading", "", 30)
    act = parse_action('{"action": "wait", "until": "Save|Retry"}')
    assert act.until == "Save|Retry" and act.seconds == agent_mod.WAIT_DEFAULT_S
    assert parse_action('{"action": "wait", "for": "Done", "seconds": 999}').seconds == agent_mod.WAIT_MAX_S
    assert parse_action('{"action": "wait"}').until == ""


def test_the_next_step_runs_as_soon_as_the_busy_words_go():
    reader = CountingReader(_snap("Uploading 40%"), _snap("Upload complete", "Share"), reads=5)
    c = FakeControl()
    a, model, _, _ = agent([
        {"actions": [{"action": "wait", "gone": "Uploading", "seconds": 20, "why": "let it upload"},
                     {"action": "key", "keys": "ctrl+w", "why": "close the tab"}]},
        {"action": "done", "summary": "uploaded"},
    ], c)
    a.reader_factory = lambda: reader
    started = time.monotonic()
    assert a.run("upload it") == "uploaded"
    assert time.monotonic() - started < 5  # not the 20 s limit
    assert c.calls == [("key", "ctrl+w")]  # the step after the wait ran from the same answer
    assert len(model.seen) == 2  # no model call while waiting
    assert 'waited' in model.seen[1][-1].content and '"Uploading" to go' in model.seen[1][-1].content


def test_a_wait_until_words_show():
    reader = CountingReader(_snap("Loading"), _snap("Results for rust"), reads=3)
    a, model, _, _ = agent([
        {"action": "wait", "until": "Results|No results", "why": "search"},
        {"action": "done", "summary": "found"},
    ])
    a.reader_factory = lambda: reader
    assert a.run("search") == "found"
    assert '"Results|No results" to show' in model.seen[1][-1].content


def test_what_was_typed_in_the_focused_box_does_not_count():
    """After typing "rust" in a search box, a wait for "rust" waits for results."""
    reader = CountingReader(_snap("Searching", focused_value="rust"), _snap("rust tutorial", focused_value="rust"), reads=4)
    a, _, _, _ = agent([
        {"action": "wait", "until": "rust", "why": "results"},
        {"action": "done", "summary": "ok"},
    ])
    a.reader_factory = lambda: reader
    assert a.run("search rust") == "ok"
    assert reader.count >= 5  # it kept reading until the results showed


def test_a_wait_that_never_comes_true_stops_the_batch_and_shows_the_screen():
    reader = CountingReader(_snap("Uploading"), _snap("Uploading"), reads=0)
    c = FakeControl()
    a, model, _, _ = agent([
        {"actions": [{"action": "wait", "gone": "Uploading", "seconds": 0.5, "why": "upload"},
                     {"action": "key", "keys": "ctrl+w", "why": "close"}]},
        {"action": "fail", "summary": "still uploading"},
    ], c)
    a.reader_factory = lambda: reader
    assert "still uploading" in a.run("upload it")
    assert c.calls == []  # the close never ran
    assert "did not happen" in model.seen[1][-1].content


def test_without_a_control_list_it_waits_one_second_as_before():
    a, model, _, _ = agent([
        {"action": "wait", "gone": "Uploading", "why": "upload"},
        {"action": "done", "summary": "ok"},
    ])
    started = time.monotonic()
    assert a.run("upload it") == "ok"
    assert 0.9 < time.monotonic() - started < 5
    assert "could not check" in model.seen[1][-1].content


def test_stop_ends_a_wait_at_once():
    stop = {"now": False}

    class Reader(CountingReader):
        def snapshot(self):
            if self.count > 3:
                stop["now"] = True
            return super().snapshot()

    reader = Reader(_snap("Uploading"), _snap("Uploading"), reads=0)
    a, _, _, _ = agent([
        {"action": "wait", "gone": "Uploading", "seconds": 30, "why": "upload"},
        {"action": "done", "summary": "ok"},
    ], stopped=lambda: stop["now"])
    a.reader_factory = lambda: reader
    started = time.monotonic()
    a.run("upload it")
    assert time.monotonic() - started < 5


def test_the_prompt_tells_the_model_how_to_wait():
    assert '"gone"' in agent_mod.PROMPT and '"until"' in agent_mod.PROMPT
