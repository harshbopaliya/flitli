"""show_in_recordings: the overlay can appear in screen recordings, while
staying out of the model's own screenshots. No real window or Windows needed:
a fake user32 records the display-affinity call, and a fake hook stands in for
the overlay hide."""

from __future__ import annotations

import pytest

from flitli.screen.capture import Shot


class FakeUser32:
    """Records the Win32 calls that ghost()/_ghost() make."""

    def __init__(self) -> None:
        self.affinity: list[tuple[int, int]] = []
        self.longs: dict[tuple[int, int], int] = {}

    def GetAncestor(self, win_id, flag):
        return 4242

    def GetWindowLongW(self, hwnd, index):
        return 0

    def SetWindowLongW(self, hwnd, index, value):
        self.longs[(hwnd, index)] = value

    def SetWindowDisplayAffinity(self, hwnd, value):
        self.affinity.append((hwnd, value))


class FakeWin:
    def update_idletasks(self):
        pass

    def winfo_id(self):
        return 1


# ----------------------------------------------- the capture-exclusion toggle
def test_ghost_toggles_capture_affinity():
    pytest.importorskip("tkinter")  # overlay.py imports tkinter at module load
    from flitli.overlay import WDA_EXCLUDEFROMCAPTURE, WDA_NONE, ghost

    off = FakeUser32()
    ghost(FakeWin(), click_through=False, exclude_from_capture=True, user32=off)
    assert off.affinity[-1][1] == WDA_EXCLUDEFROMCAPTURE == 0x11  # hidden from recorders

    on = FakeUser32()
    ghost(FakeWin(), click_through=False, exclude_from_capture=False, user32=on)
    assert on.affinity[-1][1] == WDA_NONE == 0x00  # visible to recorders


def test_stage_ghost_toggles_capture_affinity():
    pytest.importorskip("tkinter")  # stage.py imports tkinter at module load
    from flitli.ui.stage import WDA_EXCLUDEFROMCAPTURE, WDA_NONE, _ghost

    off = FakeUser32()
    _ghost(FakeWin(), exclude_from_capture=True, user32=off)
    assert off.affinity[-1][1] == WDA_EXCLUDEFROMCAPTURE

    on = FakeUser32()
    _ghost(FakeWin(), exclude_from_capture=False, user32=on)
    assert on.affinity[-1][1] == WDA_NONE
    assert on.longs  # the stage is always click-through, so window styles are set either way


# ----------------------------------------------------------------- config
def test_show_in_recordings_config(monkeypatch):
    from flitli.config import load

    assert load().show_in_recordings is False  # off by default
    assert load(show_in_recordings=True).show_in_recordings is True
    monkeypatch.setenv("FLITLI_SHOW_IN_RECORDINGS", "true")
    assert load().show_in_recordings is True
    monkeypatch.setenv("FLITLI_SHOW_IN_RECORDINGS", "0")
    assert load().show_in_recordings is False


# ------------------------------------------------- overlay hidden for the shot
def test_look_hides_overlay_around_screenshot():
    from flitli.screen.agent import ScreenAgent

    calls: list = []

    def take():
        calls.append("shot")
        return Shot(b"png", 10, 10, 1.0)

    agent = ScreenAgent(model=object(), take_shot=take, control=object(),
                        hide_overlay=lambda hidden: calls.append(("hide", hidden)))
    shot = agent._look(picture=True)
    assert shot.image == b"png"
    # the overlay is hidden before the grab and restored after, so it never appears in it
    assert calls == [("hide", True), "shot", ("hide", False)]


def test_look_does_not_hide_when_off_or_no_picture():
    from flitli.screen.agent import ScreenAgent

    # no hook (show_in_recordings off): nothing to hide, the screenshot still happens
    took: list = []
    a = ScreenAgent(model=object(), take_shot=lambda: took.append("shot") or Shot(b"x", 1, 1, 1.0),
                    control=object())
    a._look(picture=True)
    assert took == ["shot"]

    # hook set but no picture is sent that turn: no hide/show churn
    hides: list = []
    b = ScreenAgent(model=object(), take_shot=lambda: Shot(b"", 0, 0, 1.0), control=object(),
                    hide_overlay=lambda hidden: hides.append(hidden))
    b._look(picture=False)
    assert hides == []


def test_look_uses_a_fresh_frame_taken_while_overlay_hidden():
    # The watcher grabs frames on a background thread; its latest frame was taken
    # before the overlay was hidden, so it still has the overlay in it. _look must
    # ask for a fresh frame (captured after the hide), not the stale background one.
    from flitli.screen.agent import ScreenAgent

    state = {"hidden": False}

    class FakeWatcher:
        def look(self, encode=True, redact_boxes=None, fresh=False):
            if fresh:  # a frame grabbed now: clean only while the overlay is actually hidden
                return Shot(b"clean" if state["hidden"] else b"overlay-in-fresh", 10, 10, 1.0)
            return Shot(b"stale-background-frame", 10, 10, 1.0)  # captured before any hide

    def hide(hidden):
        state["hidden"] = hidden

    agent = ScreenAgent(model=object(), take_shot=lambda: Shot(b"", 0, 0, 1.0), control=object(),
                        watcher=FakeWatcher(), hide_overlay=hide)
    shot = agent._look(picture=True)
    assert shot.image == b"clean"  # a fresh frame, taken while the overlay was hidden
    assert state["hidden"] is False  # restored afterwards
