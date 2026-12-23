from flitli.ui.caption import format_step_list, pill_box, truncate
from flitli.ui.glow import blend, pulse_level
from flitli.ui.pointer import target_rect


def test_pill_normal_placement():
    assert pill_box(100, 100, 200, 40, 1920, 1080) == (122, 126)


def test_pill_flips_left_at_right_edge():
    left, top = pill_box(1900, 100, 200, 40, 1920, 1080)
    assert left == 1900 - 22 - 200 and top == 126


def test_pill_flips_up_at_bottom_edge():
    left, top = pill_box(100, 1070, 200, 40, 1920, 1080)
    assert left == 122 and top == 1070 - 26 - 40


def test_pill_flips_both_and_clamps():
    left, top = pill_box(5, 1075, 4000, 40, 1920, 1080)
    assert left == 0  # too wide: clamped
    left, top = pill_box(1915, 1075, 200, 40, 1920, 1080)
    assert (left, top) == (1915 - 22 - 200, 1075 - 26 - 40)


def test_truncate():
    assert truncate("short", 60) == "short"
    out = truncate("x" * 100, 60)
    assert len(out) == 60 and out.endswith("…")
    assert truncate("a  b\n c", 60) == "a b c"
    assert truncate("", 5) == ""


def test_blend():
    assert blend("#000000", "#ffffff", 0) == "#000000"
    assert blend("#000000", "#ffffff", 1) == "#ffffff"
    assert blend("#000000", "#ffffff", 0.5) == "#808080"
    assert blend("#ffb62b", "#1a0610", 2) == "#1a0610"  # clamped
    assert blend("#ffb62b", "#1a0610", -1) == "#ffb62b"


def test_pulse_level_range():
    for i in range(20):
        assert 0.0 <= pulse_level(i * 0.1, 1.6) <= 1.0


def test_dry_run_layout_helpers():
    assert target_rect((10, 20, 80, 30)) == (10.0, 20.0, 90.0, 50.0)
    steps = [f"{i}. click #1 Button B{i}" for i in range(1, 6)]
    text = format_step_list(steps, max_lines=3)
    assert text.splitlines()[0] == "… (2 earlier)"
    assert "5. click #1 Button B5" in text


def test_caption_shows_on_a_real_canvas():
    import tkinter as tk
    from types import SimpleNamespace

    import pytest

    from flitli.ui.caption import Caption

    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    try:
        root.withdraw()
        canvas = tk.Canvas(root, width=800, height=600)
        stage = SimpleNamespace(canvas=canvas, root=root, KEY="#010203", left=0, top=0, width=800, height=600,
                                to_canvas=lambda x, y: (x, y))
        cap = Caption(stage)
        for _ in range(2):  # the first time, and again after hiding
            cap.say("Opening VS Code")  # a hidden title has no bbox: this used to raise
            assert cap.shown and cap.size[0] > 50
            assert canvas.itemcget(cap.title, "state") == "normal"
            cap.hide()

        def shown(item):
            return canvas.itemcget(item, "state") == "normal"

        cap.docked = True
        line = "હું આ શીટમાં 1 થી 10 લખી દઉં છું."
        cap.reply(line)
        started = cap.reply_at
        cap.say("Working")  # a step comes and goes under the reply
        top = canvas.bbox(cap.subtitle[-1])[3]
        assert shown(cap.subtitle[-1]) and canvas.itemcget(cap.subtitle[-1], "text") == line
        assert cap.pos[1] >= top
        cap.hide()
        assert shown(cap.subtitle[-1])  # still whole
        cap.reply(line)
        assert cap.reply_at == started  # the same words again: no flicker
        cap.show_cost("2.1 s · ₹0.05")
        assert canvas.itemcget(cap.subtitle[-1], "text") == line and shown(cap.cost)
        cap.tick(started + 1)
        assert canvas.itemcget(cap.subtitle[-1], "fill") == "#ffffff"
        cap.hide_reply()
        cap.show_cost("")
        assert not shown(cap.subtitle[-1]) and not shown(cap.cost)
    finally:
        root.destroy()
