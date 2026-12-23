"""Drawing in Paint, offline: shapes to pencil lines and fills, and the mouse with a fake Paint."""

import pytest

from flitli.hands import draw
from flitli.hands.agent import DoAgent, Hooks, parse, system_prompt


def control(kind, name, box, enabled=True):
    return {"kind": kind, "name": name, "box": box, "enabled": enabled, "offscreen": False}


CONTROLS = [control("Button", "Pencil", (10, 10, 20, 20)), control("Button", "Fill", (40, 10, 20, 20)),
            control("ListItem", "Black", (100, 10, 20, 20)), control("ListItem", "Red", (130, 10, 20, 20)),
            control("Button", "Undo", (200, 10, 20, 20), enabled=False),
            control("Group", "Using Brush tool on Canvas", (0, 100, 1514, 1014))]


class Mouse:
    held, moved = False, 0.0


class Control:
    def __init__(self, mouse=None):
        self.strokes, self.mouse, self.held = [], mouse, []

    def stroke(self, points):
        self.strokes.append(list(points))
        self.held.append(self.mouse is not None and self.mouse.held)


def test_shapes_become_lines_and_fills():
    ops = draw.parse("color red\nline 0 0 10 10\nrect 10 10 30 20 fill blue\ncircle 50 50 10")
    assert [(o.kind, o.color) for o in ops] == [("line", "red"), ("line", "red"), ("fill", "indigo"), ("line", "red")]
    x, y = ops[2].points[0]
    assert 10 < x < 40 and 10 < y < 30
    assert ops[1].points[0] == ops[1].points[-1]  # closed, so the fill can't run out


@pytest.mark.parametrize("text,why", [("", "nothing"), ("star 1 2 3", "unknown shape"), ("line 1 2 3", "pairs"),
                                      ("rect 1 2 3", "wrong numbers"), ("line 0 0 400 10", "off the page"),
                                      ("color sparkle", "no colour"), ("text 1 1 5 ગુજરાતી", "A to Z")])
def test_a_wrong_line_is_named(text, why):
    with pytest.raises(draw.DrawError, match=why):
        draw.parse(text)


def test_the_chess_board_is_whole():
    ops = draw.parse("chess 25 0 100")
    fills = [o.color for o in ops if o.kind == "fill"]
    assert (fills.count("brown"), fills.count("white"), fills.count("black")) == (32, 16, 16)
    first = next(o for o in ops if o.color == "brown")
    assert first.points[0] == (25 + 18.75, 6.25)  # the top left square is light


def test_every_piece_has_room_for_its_fill():
    for unit in draw._PIECES.values():
        nums = [float(v) for v in unit.split()]
        poly = list(zip(nums[::2], nums[1::2]))
        assert draw._edge_distance(draw.middle(poly), poly) > 0.05


def test_paint_changes_tool_and_colour_only_when_needed():
    mouse = Mouse()
    c = Control(mouse)
    paint = draw.Paint(c, 7, CONTROLS, lambda: 7, sleep=lambda s: None, mouse=mouse)
    paint.draw(draw.parse("line 0 0 150 0\nline 0 100 150 100\nrect 10 10 20 20 fill red"))
    clicks = [s[0] for s in c.strokes if len(s) == 1]
    assert clicks[:2] == [(20, 20), (110, 20)]  # pencil, black, once for all the lines
    assert clicks[2:4] == [(50, 20), (140, 20)]  # fill, red
    assert all(c.held) and not mouse.held  # the user's mouse is left out during a line, and free after it


def test_drawing_waits_for_the_users_mouse_and_stops():
    mouse, slept = Mouse(), []
    mouse.moved = 500
    paint = draw.Paint(Control(mouse), 7, CONTROLS, lambda: 7, sleep=slept.append, mouse=mouse)
    paint.draw(draw.parse("line 0 0 10 10"))
    assert draw.STILL_S in slept
    with pytest.raises(RuntimeError, match="another window"):
        draw.Paint(Control(), 7, CONTROLS, lambda: 8, sleep=lambda s: None).draw(draw.parse("line 0 0 10 10"))
    with pytest.raises(InterruptedError):
        draw.Paint(Control(), 7, CONTROLS, lambda: 7, lambda: True, lambda s: None).draw(draw.parse("line 0 0 10 10"))


def test_a_drawing_already_there_is_seen():
    assert not draw.has_drawing(CONTROLS)
    assert draw.has_drawing([control("Button", "Undo", (0, 0, 9, 9))])


def test_the_doer_draws(tmp_path):
    got = []
    hooks = Hooks(confirm=lambda q: False, say=lambda t: None, draw=lambda shapes, here: got.append((shapes, here)) or "drawn")
    agent = DoAgent(None, hooks, str(tmp_path), cwd=str(tmp_path))
    for a in parse("draw <<EOF\nchess 25 0 100\nEOF\ndraw here <<EOF\nline 0 0 1 1\nEOF"):
        assert agent.execute(a) == "drawn"
    assert got == [("chess 25 0 100\n", False), ("line 0 0 1 1\n", True)]
    assert "draw <<EOF" in system_prompt("en", {}, False, "", ".", has_draw=True)
    assert "draw <<EOF" not in system_prompt("en", {}, False, "", ".")
