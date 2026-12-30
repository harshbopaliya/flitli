"""A video or spinner moving on its own no longer holds every screen step for
the whole settle timeout (the screen watcher in tiles; idea from BUA Dive)."""

from __future__ import annotations

import time

from PIL import Image, ImageDraw

from flitli.screen import watch
from flitli.screen.watch import Watcher, changed_tiles, fingerprint


CORNER = {0, 1, 8, 9}
NEAR = {0, 1, 2, 8, 9, 10, 16, 17, 18}  # the corner and the tiles its edge can blur into


class Screen:
    """A 640x400 screen whose top-left corner plays a "video"."""

    def __init__(self):
        self.n = 0
        self.playing = True
        self.popup = False

    def grab(self):
        img = Image.new("RGB", (640, 400), (230, 230, 230))
        d = ImageDraw.Draw(img)
        if self.playing:
            self.n += 1
            d.rectangle((0, 0, 159, 159), fill=(255, 255, 255) if self.n % 2 else (0, 0, 0))
        if self.popup:
            d.rectangle((400, 240, 639, 399), fill=(20, 60, 200))
        return img, 0, 0


def _watcher(screen, fps=40):
    return Watcher(grab=screen.grab, fps=fps, quiet_s=0.15)


def _played(w, limit=5.0):
    """Wait until the watcher has seen enough frames to tell what moves."""
    end = time.monotonic() + limit
    while len(w._recent) < watch.BUSY_FRAMES and time.monotonic() < end:
        time.sleep(0.02)


def test_changed_tiles_finds_the_corner():
    a = fingerprint(Image.new("RGB", (640, 400), (230, 230, 230)))
    img = Image.new("RGB", (640, 400), (230, 230, 230))
    ImageDraw.Draw(img).rectangle((0, 0, 159, 159), fill=(0, 0, 0))
    tiles = changed_tiles(a, fingerprint(img))
    assert CORNER <= tiles <= NEAR  # 8 tiles across: the top-left 2x2, maybe a blurred edge
    assert changed_tiles(a, a) == frozenset()


def test_a_playing_video_is_found_busy_and_ignored():
    screen = Screen()
    with _watcher(screen) as w:
        _played(w)
        moving = w.busy()
        assert CORNER <= moving <= NEAR
        started = time.monotonic()
        assert w.settle(timeout=2.0, ignore=moving)
        assert time.monotonic() - started < 1.5
        assert not w.settle(timeout=0.5)  # without ignoring it, it never settles


def test_a_change_elsewhere_still_counts():
    screen = Screen()
    with _watcher(screen) as w:
        _played(w)
        moving = w.busy()
        before = time.monotonic()
        screen.popup = True  # the step's own result, outside the video
        popup = 39  # the bottom-right tile, where the popup is
        end = before + 2.0
        while w._tile_at[popup] < before and time.monotonic() < end:  # the watcher has seen it
            time.sleep(0.005)
        seen = w._tile_at[popup]
        assert seen >= before
        assert w.settle(timeout=2.0, ignore=moving)
        assert time.monotonic() - seen >= w.quiet_s - 0.01  # it waited for the popup to rest


def test_nothing_is_busy_on_a_still_screen_or_when_most_of_it_moves(monkeypatch):
    screen = Screen()
    screen.playing = False
    with _watcher(screen) as w:
        _played(w)
        assert w.busy() == frozenset()
    monkeypatch.setattr(watch, "BUSY_MAX", 0.05)  # 4 of 40 tiles is more than 5%
    screen = Screen()
    with _watcher(screen) as w:
        _played(w)
        assert w.busy() == frozenset()


def test_it_can_be_turned_off(monkeypatch):
    monkeypatch.setattr(watch, "IGNORE_MOVING", False)
    screen = Screen()
    with _watcher(screen) as w:
        _played(w)
        assert w.busy() == frozenset()


def test_the_screen_agent_ignores_what_moved_before_the_step():
    import json

    from test_screen import FakeControl, shot

    from flitli.llm.fake import Fake
    from flitli.screen import ScreenAgent
    from flitli.screen.agent import ScreenHooks

    screen = Screen()
    w = _watcher(screen)
    model = Fake(replies=[json.dumps({"action": "key", "keys": "ctrl+s", "why": "save"}),
                          json.dumps({"action": "done", "summary": "saved"})])
    a = ScreenAgent(model, shot, FakeControl(), ScreenHooks(), watcher=w)
    w.start()
    _played(w)  # the video has been playing a while
    started = time.monotonic()
    assert a.run("save") == "saved"
    assert time.monotonic() - started < 2.8  # the settle after the step did not run out its 3 s
