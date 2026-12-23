"""Offline window listing and named tiling with a fake desktop."""

import pytest

from flitli.lanes import Call, Lanes
from flitli.screen import instant
from flitli.screen.instant import Win
from flitli.screen.monitors import Monitor


class FakeDesk:
    def __init__(self):
        self.wins = [Win(1, "Book1 - Excel", (100, 100, 800, 600)),
                     Win(2, "Untitled - Paint", (200, 100, 800, 600))]

    def windows(self):
        return self.wins

    def monitors(self):
        return [Monitor(1, 0, 0, 1920, 1080, (0, 0, 1920, 1032), 1.0, True)]


def test_open_windows_returns_fake_lines():
    lines = ["w1: Paint (left)", "w2: Excel (right)"]
    lanes = Lanes(ask=lambda *args: None, speak=lambda *args: None, windows=lambda: lines)
    assert lanes.run(Call("open_windows")) == "open windows, front first (data): " + "; ".join(lines)


def test_tile_named_windows_left_to_right():
    steps, said = instant.plan("tile", "Paint, Excel", FakeDesk())
    assert {s.hwnd: s.rect for s in steps if s.kind == "place"} == {
        2: (0, 0, 960, 1032), 1: (960, 0, 960, 1032),
    }
    assert said == "Side by side: Untitled - Paint, Book1 - Excel"


def test_tile_missing_named_window_raises(monkeypatch):
    from flitli.screen import open_app

    monkeypatch.setattr(open_app, "resolve", lambda name: None)
    with pytest.raises(instant.NotNow, match="No open window called Missing"):
        instant.plan("tile", "Paint, Missing", FakeDesk())
