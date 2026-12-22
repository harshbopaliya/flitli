"""Faster perception: stable #numbers, change-only prompts, the controls read
ahead on their own thread, and no picture encoded when none is sent. Fakes
only: nothing real is read, clicked or sent."""

from __future__ import annotations

import json
import threading
import time

from flitli.llm.fake import Fake
from flitli.screen import ScreenAgent
from flitli.screen import agent as agent_mod
from flitli.screen.agent import ScreenHooks
from flitli.screen.capture import Shot
from flitli.screen.elements import Numbering, Perception, Snapshot, changes, pick
from flitli.screen.watch import Watcher


def raw(kind, name, box, **kw):
    return {"kind": kind, "name": name, "box": box, **kw}


def buttons(names, title="App", y=40, extra=()):
    items = pick([raw("Button", n, (100 * i, y, 80, 30)) for i, n in enumerate(names, 1) if n] + list(extra))
    return Snapshot(title, items)


def shot():
    return Shot(b"\x89PNG fake", width=1000, height=500, scale=1.0, left=0, top=0)


class Control:
    def __init__(self):
        self.calls = []

    def click(self, x, y, button="left", times=1):
        self.calls.append(("click", x, y))


class Reader:
    """Hands out snapshots in order (the last one again and again); counts reads."""

    def __init__(self, *snaps):
        self.snaps, self.reads, self.threads = list(snaps), 0, set()

    def snapshot(self):
        self.reads += 1
        self.threads.add(threading.get_ident())
        return self.snaps.pop(0) if len(self.snaps) > 1 else self.snaps[0]


def run(replies, reader, **kw):
    model = Fake(replies=[json.dumps(r) for r in replies])
    c = Control()
    a = ScreenAgent(model, shot, c, ScreenHooks(), settle_s=0, reader_factory=lambda: reader, **kw)
    return a.run("x"), model, c


# ------------------------------------------------------------ stable numbers and changes
def test_numbers_stay_put_while_the_window_does():
    n = Numbering()
    first = buttons(["B1", "B2", "B3", "B4"])
    assert n.apply(first) is None and [e.id for e in first.items] == [1, 2, 3, 4]
    # B2 renamed in place, B3 moved down, B4 gone, a new button first in reading order
    second = Snapshot("App", pick([raw("Button", "New", (10, 40, 80, 30)), raw("Button", "B1", (100, 40, 80, 30)),
                                   raw("Button", "B2!", (200, 40, 80, 30)), raw("Button", "B3", (300, 140, 80, 30))]))
    before = n.apply(second)
    assert [(e.name, e.id) for e in second.items] == [("New", 5), ("B1", 1), ("B2!", 2), ("B3", 3)]
    text = changes(before, second)
    assert '+ #5 Button "New"' in text and '~ #2 Button "B2!"' in text and '~ #3 Button "B3" @(340,155)' in text
    assert "- gone: #4" in text and "#1 " not in text  # unchanged controls are left out
    assert changes(second.copy(), second) == "(no change)"


def test_numbers_start_again_in_a_new_window():
    n = Numbering()
    n.apply(buttons(["A", "B", "C"]))
    other = buttons(["X", "Y"], title="Other")
    assert n.apply(other) is None and [e.id for e in other.items] == [1, 2]


def test_numbers_are_not_reused():
    n = Numbering()
    n.apply(buttons(["A", "B"]))
    n.apply(buttons(["A"]))
    again = buttons(["A", "C"])
    n.apply(again)
    assert [e.id for e in again.items] == [1, 3]  # #2 was B; C gets a new number


# ------------------------------------------------------------ reading ahead
def wait_for(cond, s=2.0):
    end = time.monotonic() + s
    while not cond() and time.monotonic() < end:
        time.sleep(0.005)


def test_prefetched_controls_are_ready_and_reused():
    r = Reader(buttons(["A"]))
    p = Perception(lambda: r, window=lambda: 0)
    p.start()
    p.prefetch((1, b"sig"))
    wait_for(lambda: r.reads == 1 and p._busy is None)
    snap, how = p.get((1, b"sig"))
    assert how == "hit" and snap.items[0].name == "A"
    assert p.get((1, b"sig"))[1] == "hit" and r.reads == 1  # nothing changed: no second read
    assert p.get((2, b"sig"))[1] == "miss" and r.reads == 2  # a step was done: read again
    p.mark_dirty()
    assert p.get((2, b"sig"))[1] == "miss"
    assert threading.get_ident() not in r.threads  # read on its own thread, where the reader was made
    p.close()


def test_another_front_window_means_a_fresh_read():
    snap = buttons(["A"])
    snap.hwnd = 7
    front = {"hwnd": 7}
    r = Reader(snap)
    p = Perception(lambda: r, window=lambda: front["hwnd"])
    p.start()
    assert p.get((0, None))[1] == "miss" and p.get((0, None))[1] == "hit"
    front["hwnd"] = 8
    assert p.get((0, None))[1] == "miss"
    p.close()


def test_a_failed_or_hung_reader_never_blocks():
    def broken():
        raise OSError("no UI Automation")

    p = Perception(broken)
    p.start()
    assert p.get((0, None)) == (None, "none")

    class Hung:
        def snapshot(self):
            time.sleep(1)

    p = Perception(Hung, wait_s=0.05)
    p.start()
    assert p.get((0, None)) == (None, "slow")
    p.close()


# ------------------------------------------------------------ the agent sends only what changed
def test_second_turn_sends_only_the_changes_and_numbers_still_work():
    first = buttons(["B1", "B2", "B3", "B4", "B5", "B6"])
    second = Snapshot("App", pick([raw("Button", "New", (10, 40, 60, 30))] +
                                  [raw("Button", n, (100 * i, 40, 80, 30)) for i, n in
                                   enumerate(["B1", "B2", "B3", "B4", "B5x"], 1)]))
    result, model, c = run([
        {"action": "click", "target": 3, "why": "press"},
        {"actions": [{"action": "click", "target": 7, "why": "new"}, {"action": "click", "target": 3, "why": "again"}]},
        {"action": "done", "summary": "ok"},
    ], Reader(first, first.copy(), second))
    assert result == "ok"
    assert c.calls == [("click", 340, 55), ("click", 40, 55), ("click", 340, 55)]  # #3 is still B3; #7 is New
    turn2 = model.seen[1]
    assert [m.role for m in turn2] == ["system", "user", "assistant", "user"]
    assert json.loads(turn2[2].content)["target"] == 3
    delta = turn2[3].content
    assert '"new":{"button":{"7":"New"}}' in delta and '"changed":{"button":{"5":"B5x"}}' in delta and '"gone":[6]' in delta
    assert '"B1"' not in delta and "click #3" in delta and turn2[3].images == []
    assert len(model.seen[2]) == 6  # still the same running prompt on turn 3


def test_new_window_or_big_change_sends_the_full_list():
    first = buttons(["B1", "B2", "B3", "B4", "B5", "B6"])
    for second in (buttons(["B1", "B2", "B3", "B4", "B5", "B6"], title="Other"),
                   buttons(["C1", "C2", "C3", "C4", "C5", "C6"], y=300)):
        _, model, _ = run([{"action": "click", "target": 1}, {"action": "done", "summary": "ok"}],
                          Reader(first, second))
        assert len(model.seen[1]) == 2 and "Screen:\n" in model.seen[1][1].content


def test_delta_can_be_turned_off():
    first = buttons(["B1", "B2", "B3", "B4", "B5", "B6"])
    _, model, _ = run([{"action": "click", "target": 1}, {"action": "done", "summary": "ok"}],
                      Reader(first), delta=False)
    assert len(model.seen[1]) == 2


def test_timing_shows_cache_and_prompt_size(monkeypatch, capsys):
    monkeypatch.setattr(agent_mod, "TIMING", True)
    r = Reader(buttons(["B1", "B2", "B3", "B4", "B5", "B6"]))
    run([{"action": "look"}, {"action": "click", "target": 1}, {"action": "click", "target": 2},
         {"action": "done", "summary": "ok"}], r)
    turns = [line for line in capsys.readouterr().err.splitlines() if "controls" in line]
    assert "(miss)" in turns[0] and "prompt full" in turns[0] and "chars" in turns[0]
    assert "(hit)" in turns[1]  # a look changes nothing: the same controls are reused
    assert "(hit)" in turns[2] or "(early)" in turns[2]  # read ahead after the click settled
    assert "prompt full" in turns[2]  # the turn before sent a picture: pictures are not carried along
    assert r.reads == 5  # one per screen state, and a fresh check before each numbered click


# ------------------------------------------------------------ no picture, no PNG
class FakeWatcher:
    def __init__(self):
        self.encoded = []

    def start(self):
        pass

    def close(self):
        pass

    def settle(self):
        return True

    def signature(self):
        return b"same"

    def look(self, encode=True, redact_boxes=None, fresh=False):
        self.encoded.append(encode)
        return Shot(b"\x89PNG" if encode else b"", 1000, 500, 1.0)


def test_text_only_turns_skip_the_png():
    w = FakeWatcher()
    model = Fake(replies=[json.dumps({"action": "look"}), json.dumps({"action": "done", "summary": "ok"})])
    a = ScreenAgent(model, shot, Control(), ScreenHooks(), watcher=w,
                    reader_factory=lambda: Reader(buttons(["B1", "B2", "B3", "B4", "B5", "B6"])))
    assert a.run("x") == "ok"
    assert w.encoded == [False, True] and model.seen[1][1].images == [b"\x89PNG"]


def test_watcher_look_without_encoding_keeps_the_size():
    from PIL import Image

    w = Watcher(lambda: (Image.new("RGB", (3000, 1000), "white"), 5, 0), max_width=1500)
    full, bare = w.look(), w.look(encode=False)
    assert bare.image == b"" and (bare.width, bare.height, bare.scale, bare.left) == (full.width, full.height, full.scale, 5)
