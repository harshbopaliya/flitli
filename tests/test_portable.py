"""Offline contract tests. No real desktop input, microphone or cloud calls."""

from types import SimpleNamespace

import pytest

from flitli.lanes import Call, Lanes
from flitli.llm.fake import Fake
from flitli.screen import portable
from flitli.screen.agent import ScreenAgent, ScreenHooks
from flitli.voice import mic


def test_controls_only_background_wait_does_not_read_pixels(monkeypatch):
    from flitli.config import Config
    from flitli.live import Live
    from flitli.screen import elements, watch

    items = iter(["before", "after"])
    for cls in (elements.Reader, portable.MacReader, portable.LinuxReader):
        monkeypatch.setattr(cls, "__init__", lambda self: None)
        monkeypatch.setattr(cls, "snapshot", lambda self: next(items))
    monkeypatch.setattr(watch, "wait_for_change", lambda *a, **kw: pytest.fail("pixel watcher"))
    live = Live(Config(provider="fake", controls_only=True), lambda e: None, screen=True)
    assert live._until_changed(2, lambda: False)


def test_diagram_is_bounded_and_clearable():
    events = []
    lanes = Lanes(lambda *a: None, lambda *a: None, post=events.append)
    assert "error" in lanes.run(Call("diagram", {"steps": ["a"] * 7}))
    lanes.run(Call("diagram", {"title": "TCP", "steps": ["SYN", "SYN ACK", "ACK"]}))
    lanes.run(Call("diagram", {"steps": []}))
    assert events == [("diagram", "TCP", ["SYN", "SYN ACK", "ACK"]), ("diagram", "Flitli", [])]


def test_accessibility_click_negative_origin_and_no_pixel_upload():
    snap = portable.snapshot("Editor", [("password text", "private", [1, 2, 3, 4]),
                                        ("button", "Find", [-200, 30, 80, 40])])
    calls = []
    control = SimpleNamespace(click=lambda x, y, **kw: calls.append((x, y)))
    model = Fake(replies=['{"action":"click","target":1}', '{"action":"done","summary":"ok"}'])
    agent = ScreenAgent(model, lambda: pytest.fail("pixel read"), control, ScreenHooks(),
                        reader_factory=lambda: SimpleNamespace(snapshot=lambda: snap),
                        controls_only=True, settle_s=0)
    assert agent.run("Find") == "ok"
    assert calls == [(-160, 50)]
    assert all(not msg.images and "private" not in msg.content for turn in model.seen for msg in turn)


@pytest.mark.parametrize("title", ["Password Manager", None])
def test_inaccessible_or_private_window_stops(title):
    model = Fake()
    snap = portable.snapshot(title, []) if title else None
    agent = ScreenAgent(model, lambda: pytest.fail("pixel read"), None, ScreenHooks(),
                        reader_factory=lambda: SimpleNamespace(snapshot=lambda: snap),
                        controls_only=True, private_apps=("Password Manager",))
    assert "stopped" in agent.run("find")
    assert not model.seen


def test_wayland_rejected_before_input_import(monkeypatch):
    monkeypatch.setattr(portable, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    with pytest.raises(RuntimeError, match="X11"):
        portable.desktop()


def test_muted_audio_never_reaches_task_detector():
    mic.muted.set()
    try:
        mic.EarStream._on_audio(None, b"speech", 3, None, None)
        mic.Recorder._on_audio(None, b"speech", 3, None, None)
    finally:
        mic.muted.clear()


def test_x11_layout_uses_the_front_window_and_visible_stack(monkeypatch):
    import sys
    from contextlib import nullcontext
    from flitli.screen import layout, instant

    display = SimpleNamespace(monitors=[{}, dict(left=0, top=0, width=1200, height=800),
                                        dict(left=-1200, top=0, width=1200, height=800)])
    monkeypatch.setitem(sys.modules, "mss", SimpleNamespace(MSS=lambda: nullcontext(display)))
    sent = []

    def output(*args):
        if args[1] == "-root":
            return {"_NET_ACTIVE_WINDOW": "window id # 0x2", "_NET_CURRENT_DESKTOP": "0",
                    "_NET_CLIENT_LIST_STACKING": "window id # 0x1, 0x3, 0x2"}[args[2]]
        if args[1] == "-lG":
            return "\n".join(f"0x{i} 0 50 50 300 400 host App {i}" for i in (1, 2, 3))
        if args[1] == "-id":
            return "_NET_WM_STATE_HIDDEN" if args[2] == "0x3" else "_NET_WM_WINDOW_TYPE_NORMAL"
        sent.append(args)
        return ""

    monkeypatch.setattr(layout, "output", output)
    desk = layout.X11()
    assert [w.hwnd for w in desk.windows()] == [2, 1]
    result = instant.do("move_to_screen", "left", desk)
    assert result.ok and result.steps[-1].rect[0] < 0
    assert sent[-1][2] == "0x2" and sent[-1][-1].startswith("0,-")


def test_macos_placement_uses_points_and_keeps_titles_out_of_code(monkeypatch):
    import sys
    import json
    from flitli.screen import layout, instant

    frame = SimpleNamespace(origin=(0, 0), size=(1440, 900))
    class Size(tuple):
        height = 900
    frame.size = Size(frame.size)
    screen = SimpleNamespace(frame=lambda: frame, visibleFrame=lambda: frame)
    monkeypatch.setitem(sys.modules, "AppKit", SimpleNamespace(NSScreen=SimpleNamespace(screens=lambda: [screen])))
    sent = []
    def output(*args):
        sent.append(args)
        return json.dumps([10, [[0, "My 'notes'", [20, 20, 500, 400]]]])
    monkeypatch.setattr(layout, "output", output)
    assert instant.do("snap_right", desk=layout.Mac()).ok
    assert "My 'notes'" not in sent[-1][-2]
    assert json.loads(sent[-1][-1]) == [10, 0, "My 'notes'", 720, 0, 720, 900]
