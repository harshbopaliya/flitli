"""The screen as one JSON, kept up to date in the background (screen_json.py),
and used in place of a screenshot. Fakes only: no Windows, no model."""

from __future__ import annotations

import json
import threading
import time

from flitli.llm import Fake
from flitli.screen import screen_json
from flitli.screen.agent import ScreenAgent, ScreenHooks
from flitli.screen.capture import Shot
from flitli.screen.elements import Numbering, Snapshot, pick
from flitli.screen.screen_json import LiveScreen, encode, encode_changes


def raw(kind, name, box=(10, 10, 80, 30), **more):
    return {"kind": kind, "name": name, "box": box, **more}


def window(names, title="App", hwnd=7, page=False, **more):
    items = [raw("Button", n, (100 * i, 40, 80, 30)) for i, n in enumerate(names, 1)]
    if page:
        items.append(raw("Document", "", (0, 100, 900, 600)))
    return Snapshot(title, pick(items), hwnd=hwnd, **more)


class Reader:
    """Gives `snap`; `at` answers from it too, and every call is counted."""

    def __init__(self, snap, cost=0.0):
        self.snap, self.cost, self.reads, self.looks = snap, cost, 0, 0

    def snapshot(self):
        self.reads += 1
        time.sleep(self.cost)
        return self.snap() if callable(self.snap) else self.snap.copy()

    def at(self, x, y):
        self.looks += 1
        return [e for e in self.snap.items if e.box[0] <= x < e.box[0] + e.box[2] and e.box[1] <= y < e.box[1] + e.box[3]]


def quiet(changed):
    """Events that work, on a screen where nothing happens."""
    return lambda: None


def until(check, seconds=3.0):
    end = time.monotonic() + seconds
    while not check() and time.monotonic() < end:
        time.sleep(0.005)
    return check()


# ------------------------------------------------------------ the JSON
def test_json_is_compact_and_holds_names_values_and_focus():
    snap = Snapshot("Mail", pick([
        raw("Button", "Send", (10, 10, 50, 20)), raw("Edit", "To", (10, 40, 200, 20), focused=True, value="asha"),
        raw("Edit", "PIN", (10, 70, 200, 20), password=True, value="1234"),
        raw("Button", "Undo", (10, 100, 50, 20), enabled=False), raw("Text", "Draft", (10, 130, 50, 20)),
    ]), windows=["Excel"])
    text = encode(snap)
    assert json.loads(text) == {"window": "Mail", "open": ["Excel"], "focus": 2, "button": {"1": "Send", "4": "Undo"},
                                "edit": {"2": ["To", "asha"], "3": "PIN"}, "text": {"5": "Draft"}, "disabled": [4]}
    assert ": " not in text and "1234" not in text and len(text) < len(snap.to_text())


def test_indian_names_stay_readable_and_quotes_cannot_break_out():
    snap = Snapshot('a","button":{"1":"x', pick([raw("Button", "ખોલો")]))
    assert "ખોલો" in encode(snap)
    assert json.loads(encode(snap))["button"] == {"1": "ખોલો"}


def test_repeated_labels_and_nameless_buttons_are_left_out():
    snap = Snapshot("Files", pick([
        raw("ListItem", "Bills", (10, 10, 200, 30)), raw("Text", "Bills", (20, 15, 50, 20)),
        raw("Text", "Bills", (400, 300, 50, 20)), raw("Button", "", (300, 10, 20, 20)), raw("Edit", "", (10, 60, 200, 20)),
    ]))
    data = json.loads(encode(snap))
    assert len(data["text"]) == 1  # the one that is not inside the list item
    assert "button" not in data and list(data["edit"].values()) == [""]
    assert "button" in json.loads(encode(snap, unnamed=True))


def test_changes_name_only_what_is_different():
    numbers = Numbering()
    one = Snapshot("App", pick([raw("Button", "Play", (10, 10, 50, 20)), raw("Edit", "Search", (10, 40, 200, 20)),
                                raw("Button", "Old", (10, 70, 50, 20))]), hwnd=7)
    two = Snapshot("App", pick([raw("Button", "Pause", (10, 10, 50, 20), enabled=False),
                                raw("Edit", "Search", (10, 40, 200, 20), focused=True, value="song"),
                                raw("Link", "New", (10, 100, 50, 20))]), hwnd=7)
    numbers.apply(one)
    first = one.copy()
    numbers.apply(two)
    assert json.loads(encode_changes(first, two)) == {
        "focus": 2, "new": {"link": {"4": "New"}}, "gone": [3], "disabled": [1],
        "changed": {"button": {"1": "Pause"}, "edit": {"2": ["Search", "song"]}}}
    assert encode_changes(two, two.copy()) == "{}"


def test_a_small_dialog_is_enough_but_an_empty_page_or_a_bare_frame_is_not():
    assert window(["Save", "Cancel"]).usable
    assert not window(["Back"], page=True).usable and window(list("abcde"), page=True).usable
    frame = Snapshot("Game", pick([raw("Button", n, (900 + 40 * i, 0, 40, 30), frame=True)
                                   for i, n in enumerate(["Minimize", "Maximize", "Close"])]
                                  + [raw("MenuItem", "System", (0, 0, 20, 20))]))
    assert not frame.usable


# ------------------------------------------------------------ kept up to date
def test_the_json_is_ready_before_anyone_asks_and_follows_changes():
    r, seen = Reader(window(["A"])), []
    fire = []
    live = LiveScreen(lambda: r, window=lambda: 7, events=lambda c: fire.append(c) or (lambda: None),
                      on_change=lambda s, ms: seen.append(s.items[0].name))
    live.start()
    try:
        assert until(lambda: '"1":"A"' in live.json())
        assert live.read()[1] == "hit" and r.reads == 1  # nothing changed: nothing is read again
        r.snap = window(["B"])
        fire[0]()  # Windows says something changed
        assert until(lambda: '"1":"B"' in live.json()) and seen == ["A", "B"]
    finally:
        live.close()


def test_another_front_window_is_read_without_any_event():
    front = {"hwnd": 7}
    r = Reader(lambda: window([f"in {front['hwnd']}"], hwnd=front["hwnd"]))
    live = LiveScreen(lambda: r, window=lambda: front["hwnd"], events=quiet).start()
    try:
        assert until(lambda: "in 7" in live.json())
        front["hwnd"] = 8
        assert "in 8" in encode(live.read()[0])  # never the old window's list
    finally:
        live.close()


def test_a_busy_screen_does_not_keep_the_reader_running():
    r = Reader(window(["A"]), cost=0.01)
    live = LiveScreen(lambda: r, window=lambda: 7, events=quiet).start()
    try:
        end = time.monotonic() + 0.8
        while time.monotonic() < end:
            live.mark_dirty()
            time.sleep(0.002)
        assert r.reads <= 5  # hundreds of changes, a few reads
    finally:
        live.close()


def test_after_a_step_only_a_new_read_will_do():
    r = Reader(window(["A"]))
    live = LiveScreen(lambda: r, window=lambda: 7, events=quiet).start()
    try:
        assert until(lambda: r.reads == 1)
        view = live.view()
        assert view.get((0, b""))[1] == "hit" and r.reads == 1
        r.snap = window(["B"])
        snap, _ = view.get((1, b""))  # one step later, with no event from the app
        assert snap.items[0].name == "B" and r.reads == 2
        assert view.get((1, b""))[1] == "hit" and r.reads == 2
    finally:
        live.close()


def test_a_page_that_fills_late_is_waited_for(monkeypatch):
    monkeypatch.setattr(screen_json, "THIN_RETRY_S", 0.02)
    snaps = [window(["Back"], page=True), window(["Back"], page=True), window(list("abcdef"), page=True)]
    r = Reader(lambda: snaps.pop(0).copy() if len(snaps) > 1 else snaps[0].copy())
    live = LiveScreen(lambda: r, window=lambda: 7, events=quiet).start()
    try:
        assert live.read()[0].usable  # not the first, nearly empty, list
    finally:
        live.close()


def test_no_reader_or_a_hung_app_never_blocks_for_long():
    def broken():
        raise RuntimeError("no UI Automation")

    live = LiveScreen(broken, window=lambda: 7).start()
    assert live.read() == (None, "none") and not live.alive and live.at(1, 1) == []
    hold = threading.Event()
    hung = Reader(lambda: hold.wait(5) and None)
    live = LiveScreen(lambda: hung, window=lambda: 7, wait_s=0.05).start()
    try:
        assert live.read() == (None, "slow")
    finally:
        live.close()
        hold.set()


# ------------------------------------------------------------ in place of a screenshot
class Hands:
    def __init__(self):
        self.calls = []

    def click(self, x, y, button="left", times=1):
        self.calls.append((x, y))


class Still:
    """A watcher on a screen where no step ever changes anything."""

    def start(self): pass
    def close(self): pass
    def settle(self): pass
    def signature(self): return b"same"

    def look(self, encode=True, redact_boxes=None, fresh=False):
        return Shot(b"\xff\xd8\xff" if encode else b"", 100, 100, 1.0)


def run(live, steps, **more):
    model = Fake(replies=[json.dumps(s) for s in steps])
    hands = Hands()
    more.setdefault("take_shot", lambda: Shot(b"\x89PNG", 100, 100, 1.0))
    a = ScreenAgent(model, more.pop("take_shot"), hands, ScreenHooks(), settle_s=0, live_screen=live, **more)
    return a.run("press it"), model, hands


def test_a_task_starts_from_the_json_and_checks_only_the_control_it_clicks():
    r = Reader(window(["Save", "Cancel"]))
    live = LiveScreen(lambda: r, window=lambda: 7, events=quiet).start()
    try:
        assert until(lambda: r.reads == 1)
        result, model, hands = run(live, [{"action": "click", "target": 1}, {"action": "done", "summary": "ok"}])
        assert result == "ok" and hands.calls == [(140, 55)]
        assert model.seen[0][1].images == [] and '"button":{"1":"Save","2":"Cancel"}' in model.seen[0][1].content
        assert r.looks == 1 and r.reads == 2  # the start, and once after the click
        assert live.alive  # and it goes on for the next task
    finally:
        live.close()


def test_a_control_that_changed_is_not_clicked():
    r = Reader(window(["Save"]))
    live = LiveScreen(lambda: r, window=lambda: 7, events=quiet).start()
    try:
        assert until(lambda: r.reads == 1)
        reply = Fake.stream

        class Swap(Fake):
            async def stream(self, messages, **kw):
                r.snap = window(["Delete"])  # while the model was thinking
                async for chunk in reply(self, messages, **kw):
                    yield chunk

        hands = Hands()
        model = Swap(replies=[json.dumps({"action": "click", "target": 1}), json.dumps({"action": "fail", "summary": "gone"})])
        a = ScreenAgent(model, lambda: Shot(b"", 0, 0, 1.0), hands, ScreenHooks(), settle_s=0, live_screen=live)
        assert "gone" in a.run("save") and hands.calls == []
        assert '"1":"Delete"' in model.seen[1][1].content
    finally:
        live.close()


def test_one_missed_click_sends_no_picture_and_two_in_a_row_do():
    r = Reader(window(list("abcdef")))
    live = LiveScreen(lambda: r, window=lambda: 7, events=quiet).start()
    try:
        _, model, _ = run(live, [{"action": "click", "target": 1}, {"action": "click", "target": 2},
                                 {"action": "done", "summary": "ok"}], watcher=Still())
        pictures = [sum(len(m.images) for m in seen) for seen in model.seen]
        assert pictures == [0, 0, 1]
    finally:
        live.close()
