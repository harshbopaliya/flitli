"""Every monitor, watched (#128): pictures only of monitors that changed,
private apps kept out, a note when the front window moves to another
monitor, the screenshot following the front window, and control lists
patched in place from UI Automation property events. Offline: fake monitors
made with Pillow, fake readers, the fake model."""

from __future__ import annotations

import json

import pytest

from flitli.llm.fake import Fake
from flitli.screen.agent import ScreenAgent, ScreenHooks
from flitli.screen.capture import Shot, pick_monitor
from flitli.screen.elements import Element, Numbering, Perception, Snapshot, changes, patch, pick
from flitli.screen.stream import Stream, front_note

Image = pytest.importorskip("PIL.Image")


def screen(colour, size=(960, 540)):
    return Image.new("RGB", size, colour)


class Monitors:
    """Two fake monitors; the test paints them."""

    def __init__(self):
        self.images = {1: screen((10, 10, 10)), 2: screen((200, 200, 200), (1280, 720))}
        self.places = {1: (-1920, 0), 2: (0, 0)}

    def grab(self):
        return [(m, img, *self.places[m]) for m, img in sorted(self.images.items())]

    def paint(self, m, box, colour):
        img = self.images[m].copy()
        img.paste(colour, box)
        self.images[m] = img


def test_only_the_monitor_that_changed_is_sent_again():
    mons = Monitors()
    s = Stream(grab=mons.grab)
    s.capture()
    assert s.changed() == [1, 2]  # never seen: both
    sent = s.pictures([1, 2])
    assert [m for m, _ in sent] == [1, 2] and s.changed() == []
    assert sent[1][1].width == 640 and sent[1][1].left == 0 and sent[0][1].left == -1920  # small, and placed
    before = s.bytes_sent
    mons.paint(2, (0, 0, 640, 360), (255, 0, 0))  # a window opened on monitor 2
    s.capture()
    assert s.changed() == [2]
    again = s.pictures(s.changed())
    assert [m for m, _ in again] == [2] and s.bytes_sent > before and s.pictures_sent == 3
    s.capture()
    assert s.changed() == []  # no change, no picture


def test_a_tiny_flicker_is_not_a_change():
    mons = Monitors()
    s = Stream(grab=mons.grab)
    s.capture()
    s.pictures([1, 2])
    mons.paint(1, (0, 0, 2, 2), (255, 255, 255))  # a blinking caret
    s.capture()
    assert s.changed() == []


def test_front_note():
    assert front_note(1, 2, 2) == "The front window is now on monitor 2 of 2 (it was on monitor 1)."
    assert front_note(None, 2, 2) == "" and front_note(2, 2, 2) == "" and front_note(1, 2, 1) == ""


def test_the_screenshot_follows_the_front_window_to_its_monitor():
    mss_like = [{"left": -1920, "top": 0, "width": 4480, "height": 1440},  # the whole desktop
                {"left": 0, "top": 0, "width": 2560, "height": 1440},
                {"left": -1920, "top": 0, "width": 1920, "height": 1080}]
    assert pick_monitor(mss_like, (-1500, 100, 800, 600))["left"] == -1920
    assert pick_monitor(mss_like, (100, 100, 800, 600))["left"] == 0
    assert pick_monitor(mss_like, None)["left"] == 0  # unknown: the main monitor, as before
    assert pick_monitor(mss_like, (9000, 9000, 10, 10))["left"] == 0


# ------------------------------------------------------------ in the screen agent
def shot():
    return Shot(b"\xff\xd8\xff main", width=960, height=540, scale=2.0, left=-1920, top=0)


def laid_out(replies, mons, front, titles):
    model = Fake(replies=[json.dumps(r) for r in replies])
    logged = []
    a = ScreenAgent(model, shot, object(), ScreenHooks(log=logged.append), settle_s=0,
                    stream=Stream(grab=mons.grab), front_monitor=front, monitor_windows=lambda: titles)
    return a, model, logged


def test_the_doer_gets_the_front_screen_and_only_other_monitors_that_changed():
    mons = Monitors()
    where = {"front": (1, 2)}
    a, model, logged = laid_out([{"action": "wait", "seconds": 0, "why": "x"}, {"action": "wait", "seconds": 0, "why": "y"},
                                 {"action": "done", "summary": "ok"}],
                                mons, lambda: where["front"], {1: ["Notepad"], 2: ["Chrome"]})
    painted = {"n": 0}
    original = model.stream

    async def stream(messages, max_tokens=1500):  # between turns, monitor 2 changes once
        painted["n"] += 1
        if painted["n"] == 2:
            mons.paint(2, (0, 0, 640, 360), (255, 0, 0))
        async for chunk in original(messages, max_tokens):
            yield chunk

    model.stream = stream
    assert a.run("x") == "ok"
    first, second, third = (turn[-1] for turn in model.seen)
    assert len(first.images) == 2 and "monitor 2, changed since you last saw them" in first.content  # never seen yet
    assert "The front window is on monitor 1 of 2" in first.content
    assert len(second.images) == 1 and "Also attached" not in second.content  # nothing else changed
    assert len(third.images) == 2  # monitor 2 changed
    assert a.image_bytes > 0 and not any("now on monitor" in line for line in logged)


def test_a_private_app_on_another_monitor_is_never_sent():
    mons = Monitors()
    a, model, _ = laid_out([{"action": "done", "summary": "ok"}], mons, lambda: (1, 2),
                           {1: ["Notepad"], 2: ["Bitwarden - vault"]})
    a.run("x")
    first = model.seen[0][-1]
    assert len(first.images) == 1 and "Not shown: monitor 2 (a private app is open there)" in first.content


def test_without_window_titles_no_other_monitor_is_sent():
    mons = Monitors()
    model = Fake(replies=[json.dumps({"action": "done", "summary": "ok"})])
    a = ScreenAgent(model, shot, object(), ScreenHooks(), settle_s=0, stream=Stream(grab=mons.grab),
                    front_monitor=lambda: (1, 2))
    a.run("x")
    assert len(model.seen[0][-1].images) == 1


def test_the_talker_hears_when_the_window_is_on_another_monitor():
    mons = Monitors()
    where = iter([(1, 2), (2, 2), (2, 2)])
    a, model, logged = laid_out([{"action": "wait", "seconds": 0, "why": "open it"}, {"action": "done", "summary": "ok"}],
                                mons, lambda: next(where), {1: [], 2: []})
    a.run("x")
    assert "note: The front window is now on monitor 2 of 2 (it was on monitor 1)." in logged
    assert "The front window is on monitor 2 of 2" in model.seen[1][-1].content


# ------------------------------------------------------------ control lists from UI Automation events
def tree(*names):
    return Snapshot("App", pick([{"kind": "Button", "name": n, "box": (100 * i, 40, 80, 30)} for i, n in enumerate(names, 1)]),
                    hwnd=7)


def test_one_changed_button_updates_only_its_entry_and_keeps_every_number():
    numbering = Numbering()
    first = tree("Play", "Next", "Shuffle", "Repeat", "Queue", "Share")
    numbering.apply(first)
    ids = {e.name: e.id for e in first.items}
    event = Element(0, "Button", "Pause", (100, 40, 80, 30), focused=True)  # Play became Pause
    after = patch(first, [event])
    assert after is not None and first.find(ids["Play"]).name == "Play"  # the original is not touched
    assert after.find(ids["Play"]).name == "Pause" and {e.name: e.id for e in after.items if e.name != "Pause"} == \
        {k: v for k, v in ids.items() if k != "Play"}
    assert changes(first, after) == f'~ #{ids["Play"]} Button "Pause" @(140,55) focused'
    numbering.apply(after)  # the next turn's renumbering keeps it too
    assert after.find(ids["Play"]).name == "Pause"


def test_a_control_that_moved_or_is_new_means_a_full_read():
    snap = tree("Play", "Next")
    assert patch(snap, [Element(0, "Button", "Play", (999, 40, 80, 30))]) is None
    assert patch(snap, [Element(0, "Edit", "Search", (5, 5, 50, 20))]) is None


def test_perception_patches_its_cached_list_or_reads_again():
    class Reader:
        reads = 0

        def snapshot(self):
            Reader.reads += 1
            return tree("Play", "Next", "Shuffle", "Repeat", "Queue", "Share")

    p = Perception(Reader, window=lambda: 7)
    p.start()
    try:
        snap, how = p.get((0, b"a"))
        assert how == "miss" and Reader.reads == 1
        assert p.patch([Element(0, "Button", "Pause", (100, 40, 80, 30))])
        snap, how = p.get((0, b"a"))
        assert how == "hit" and snap.items[0].name == "Pause" and Reader.reads == 1  # no re-read
        assert not p.patch([Element(0, "Button", "Gone", (5000, 0, 10, 10))])  # can't match: read again
        snap, how = p.get((0, b"a"))
        assert how == "miss" and Reader.reads == 2 and snap.items[0].name == "Play"
    finally:
        p.close()
