"""The doer's `draw` action: a drawing made in Paint, with the mouse, while the
user watches.

The model writes shapes on a page 150 wide and 100 high, one per line:

    color red
    line 10 10 40 30            path 10 10 20 30 40 5
    rect 10 10 30 20 fill blue  circle 50 50 12 fill yellow
    shape 10 40 30 10 50 40 fill brown      (closed)
    text 20 90 6 HELLO          chess 25 0 100

Outlines are drawn with Paint's pencil and filled with its Fill tool. It draws
on an empty canvas: when Paint holds a drawing already, a new window is opened.
"""

from __future__ import annotations

import math
import sys
import time
from dataclasses import dataclass
from typing import Callable

PAGE_W, PAGE_H = 150.0, 100.0
STEP_PX = 24  # the pointer moves at most this far between two inputs, so Paint draws the whole line
STROKE_S = 0.03  # between two lines, so the user sees it being drawn
CLICK_S = 0.04
MOVED_PX = 60  # the user moved the real mouse this far: they want it, so the drawing waits
STILL_S = 0.6
MAX_OPS = 1500
COLORS = {"grey": "gray", "pink": "rose", "maroon": "dark red", "cyan": "turquoise", "violet": "purple",
          "light grey": "light gray", "blue": "indigo", "sky blue": "light turquoise", "light blue": "light turquoise",
          "light green": "lime", "beige": "light yellow", "cream": "light yellow"}
KNOWN = {"black", "gray", "dark red", "red", "orange", "yellow", "green", "turquoise", "indigo", "purple", "white",
         "light gray", "brown", "rose", "gold", "light yellow", "lime", "light turquoise", "blue-gray", "lavender"}

Point = tuple[float, float]


@dataclass(frozen=True)
class Op:
    kind: str  # line (points are joined with the pencil) or fill (a click at the one point)
    points: tuple[Point, ...]
    color: str = "black"


# ------------------------------------------------------------ letters, as pencil lines on a 4 by 6 grid
_LETTERS = {
    "A": "06 20 46;13 33", "B": "00 06 36 45 44 33 03;33 42 41 30 00", "C": "41 30 10 01 05 16 36 45",
    "D": "00 06 26 44 42 20 00", "E": "40 00 06 46;03 33", "F": "40 00 06;03 33", "G": "41 30 10 01 05 16 36 45 43 23",
    "H": "00 06;40 46;03 43", "I": "10 30;20 26;16 36", "J": "40 45 36 16 05", "K": "00 06;40 03 46", "L": "00 06 46",
    "M": "06 00 23 40 46", "N": "06 00 46 40", "O": "10 30 41 45 36 16 05 01 10", "P": "06 00 30 41 42 33 03",
    "Q": "10 30 41 45 36 16 05 01 10;24 46", "R": "06 00 30 41 42 33 03;23 46", "S": "41 30 10 01 02 13 33 44 45 36 16 05",
    "T": "00 40;20 26", "U": "00 05 16 36 45 40", "V": "00 26 40", "W": "00 16 23 36 40", "X": "00 46;40 06",
    "Y": "00 23 40;23 26", "Z": "00 40 06 46", "0": "10 30 41 45 36 16 05 01 10", "1": "11 20 26;16 36",
    "2": "01 10 30 41 42 06 46", "3": "00 40 23 33 44 45 36 16 05", "4": "36 30 04 44", "5": "40 00 02 32 43 45 36 06",
    "6": "40 20 02 05 16 36 45 44 33 03", "7": "00 40 16", "8": "10 30 41 42 33 13 02 01 10;13 04 05 16 36 45 44 33",
    "9": "43 13 02 01 10 30 41 44 26", "-": "13 33", "+": "13 33;22 24", "!": "20 24;25 26", ".": "25 26",
    ":": "21 22;25 26", "?": "01 10 30 41 42 23 24;25 26", "/": "06 40", "=": "02 42;04 44", ",": "25 16",
}

# ------------------------------------------------------------ chess pieces, closed outlines in a unit square
_PIECES = {
    "p": ".30 .85 .70 .85 .62 .70 .56 .50 .64 .38 .60 .25 .50 .20 .40 .25 .36 .38 .44 .50 .38 .70",
    "r": ".25 .85 .75 .85 .75 .75 .67 .70 .67 .40 .75 .35 .75 .18 .62 .18 .62 .27 .56 .27 .56 .18 .44 .18 .44 .27 "
         ".38 .27 .38 .18 .25 .18 .25 .35 .33 .40 .33 .70 .25 .75",
    "n": ".28 .85 .75 .85 .74 .55 .66 .32 .52 .20 .46 .10 .41 .22 .26 .40 .19 .53 .28 .61 .46 .51 .48 .56 .34 .70",
    "b": ".25 .85 .75 .85 .72 .76 .58 .72 .67 .50 .60 .33 .54 .21 .56 .13 .50 .07 .44 .13 .46 .21 .40 .33 .33 .50 "
         ".42 .72 .28 .76",
    "q": ".27 .85 .73 .85 .70 .68 .86 .25 .66 .48 .62 .14 .50 .45 .38 .14 .34 .48 .14 .25 .30 .68",
    "k": ".27 .85 .73 .85 .70 .65 .81 .42 .67 .32 .55 .38 .55 .25 .64 .25 .64 .16 .55 .16 .55 .06 .45 .06 .45 .16 "
         ".36 .16 .36 .25 .45 .25 .45 .38 .33 .32 .19 .42 .30 .65",
}


class DrawError(ValueError):
    """A line that is not a shape; the message goes back to the model."""


def _pairs(numbers: list[float]) -> list[Point]:
    if len(numbers) < 4 or len(numbers) % 2:
        raise DrawError("it needs pairs of x y")
    return list(zip(numbers[::2], numbers[1::2]))


def _edge_distance(p: Point, poly: list[Point]) -> float:
    best = math.inf
    for (ax, ay), (bx, by) in zip(poly, poly[1:] + poly[:1]):
        dx, dy = bx - ax, by - ay
        t = max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / ((dx * dx + dy * dy) or 1)))
        best = min(best, math.hypot(p[0] - ax - t * dx, p[1] - ay - t * dy))
    return best


def _inside(p: Point, poly: list[Point]) -> bool:
    hit = False
    for (ax, ay), (bx, by) in zip(poly, poly[1:] + poly[:1]):
        if (ay > p[1]) != (by > p[1]) and p[0] < (bx - ax) * (p[1] - ay) / (by - ay) + ax:
            hit = not hit
    return hit


def middle(poly: list[Point], n: int = 14) -> Point | None:
    """A place well inside a closed outline, where the Fill tool can click."""
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    spots = [(min(xs) + (max(xs) - min(xs)) * (i + 0.5) / n, min(ys) + (max(ys) - min(ys)) * (j + 0.5) / n)
             for i in range(n) for j in range(n)]
    return max((s for s in spots if _inside(s, poly)), key=lambda s: _edge_distance(s, poly), default=None)


def _closed(poly: list[Point], color: str, fill: str) -> list[Op]:
    ops = [Op("line", (*poly, poly[0]), color)]
    spot = middle(poly) if fill else None
    return ops + ([Op("fill", (spot,), fill)] if spot else [])


def chess(x: float, y: float, size: float) -> list[Op]:
    """A chess board with every piece in its first place, white at the bottom."""
    s = size / 8
    ops = [Op("line", ((x, y + i * s), (x + size, y + i * s))) for i in range(9)]
    ops += [Op("line", ((x + i * s, y), (x + i * s, y + size))) for i in range(9)]
    ops += [Op("fill", ((x + (c + 0.5) * s, y + (r + 0.5) * s),), "brown") for r in range(8) for c in range(8)
            if (r + c) % 2]
    lines, fills = [], {"white": [], "black": []}
    for row, kinds, color in ((0, "rnbqkbnr", "black"), (1, "p" * 8, "black"), (6, "p" * 8, "white"),
                              (7, "rnbqkbnr", "white")):
        for col, kind in enumerate(kinds):
            unit = [float(v) for v in _PIECES[kind].split()]
            poly = [(x + (col + px) * s, y + (row + py) * s) for px, py in zip(unit[::2], unit[1::2])]
            line, fill = _closed(poly, "black", color)
            lines.append(line)
            fills[color].append(fill)
    return ops + lines + fills["white"] + fills["black"]


def _text(x: float, y: float, size: float, words: str) -> list[Op]:
    ops, unit = [], size / 6
    for i, ch in enumerate(words.upper()):
        for stroke in _LETTERS.get(ch, "").split(";"):
            pts = tuple((x + (i * 5.5 + int(p[0])) * unit, y + int(p[1]) * unit) for p in stroke.split())
            if pts:
                ops.append(Op("line", pts))
    return ops


def _color(name: str) -> str:
    name = " ".join(name.lower().split())
    name = COLORS.get(name, name)
    if name not in KNOWN:
        raise DrawError(f"there is no colour {name}; use {', '.join(sorted(KNOWN))}")
    return name


def parse(text: str) -> list[Op]:
    """The shapes of a `draw` block. Raises DrawError with the line that is wrong."""
    ops: list[Op] = []
    pen = "black"
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        word, _, rest = line.partition(" ")
        word = word.lower()
        try:
            if word in ("color", "colour"):
                pen = _color(rest)
                continue
            if word == "text":
                x, y, size, words = rest.split(None, 3)
                if not any(ch in _LETTERS for ch in words.upper()):
                    raise DrawError("text can only be A to Z and 0 to 9")
                ops += [Op(o.kind, o.points, pen) for o in _text(float(x), float(y), float(size), words.strip('"'))]
                continue
            rest, _, fill = rest.lower().partition("fill")
            fill = _color(fill) if fill.strip() else ""
            nums = [float(v) for v in rest.replace(",", " ").split()]
            if word in ("line", "path"):
                ops.append(Op("line", tuple(_pairs(nums)), pen))
            elif word in ("shape", "polygon"):
                ops += _closed(_pairs(nums), pen, fill)
            elif word == "rect":
                x, y, w, h = nums
                ops += _closed([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], pen, fill)
            elif word == "circle":
                x, y, r = nums
                n = max(16, min(48, int(r * 2)))
                ops += _closed([(x + r * math.cos(2 * math.pi * i / n), y + r * math.sin(2 * math.pi * i / n))
                                for i in range(n)], pen, fill)
            elif word == "chess":
                ops += chess(*nums)
            else:
                raise DrawError("unknown shape")
        except DrawError as exc:
            raise DrawError(f"{line[:60]}: {exc}") from None
        except (TypeError, ValueError):
            raise DrawError(f"{line[:60]}: wrong numbers for {word}") from None
    if not ops:
        raise DrawError("nothing to draw")
    if len(ops) > MAX_OPS:
        raise DrawError(f"too much to draw at once ({len(ops)} lines)")
    if any(not (-0.5 <= x <= PAGE_W + 0.5 and -0.5 <= y <= PAGE_H + 0.5) for o in ops for x, y in o.points):
        raise DrawError(f"a shape goes off the page: x is 0 to {PAGE_W:.0f}, y is 0 to {PAGE_H:.0f}")
    return ops


def to_screen(box: tuple[float, float, float, float], margin: float = 24) -> Callable[[Point], tuple[int, int]]:
    """Page places to screen pixels, the whole page centred in the canvas."""
    left, top, w, h = box
    scale = min((w - 2 * margin) / PAGE_W, (h - 2 * margin) / PAGE_H)
    x0, y0 = left + (w - PAGE_W * scale) / 2, top + (h - PAGE_H * scale) / 2
    return lambda p: (round(x0 + p[0] * scale), round(y0 + p[1] * scale))


def between(a: tuple[int, int], b: tuple[int, int], step: int = STEP_PX) -> list[tuple[int, int]]:
    n = max(1, math.ceil(math.dist(a, b) / step))
    return [(round(a[0] + (b[0] - a[0]) * i / n), round(a[1] + (b[1] - a[1]) * i / n)) for i in range(1, n + 1)]


# ------------------------------------------------------------ Paint
class Paint:
    """One Paint window and the places of its tools. `read(hwnd)` gives a window's controls."""

    def __init__(self, control, hwnd: int, controls: list[dict], front: Callable[[], int],
                 stopped: Callable[[], bool] = lambda: False, sleep: Callable[[float], None] = time.sleep,
                 mouse=None) -> None:
        self.control, self.hwnd, self.front, self.stopped, self.sleep = control, hwnd, front, stopped, sleep
        self.mouse = mouse  # control.RealMouse: the user's own mouse, or None
        self.canvas = canvas_of(controls)
        self.tools = {r["name"].lower(): r["box"] for r in controls
                      if r["kind"] in ("Button", "RadioButton", "ListItem") and not r["offscreen"] and r["box"][2] > 0}
        self.tool = self.color = ""

    def _ours(self) -> None:
        """Wait while the user moves the mouse; stop when Paint is not in front."""
        if self.mouse is not None and self.mouse.moved > MOVED_PX:
            for _ in range(100):
                self.mouse.moved = 0.0
                self.sleep(STILL_S)
                if self.mouse.moved < 5 or self.stopped():
                    break
            self.mouse.moved = 0.0
        if self.stopped():
            raise InterruptedError("stopped")
        if self.front() != self.hwnd:
            raise RuntimeError("another window came in front of Paint")

    def _click(self, x: float, y: float) -> None:
        self._stroke([(int(x), int(y))], CLICK_S)

    def _stroke(self, points: list[tuple[int, int]], rest_s: float) -> None:
        """One line or click, with the user's own mouse left out until Paint has it."""
        if self.mouse is not None:
            self.mouse.held = True
        try:
            self.control.stroke(points)
            self.sleep(rest_s)
        finally:
            if self.mouse is not None:
                self.mouse.held = False

    def _use(self, name: str) -> None:
        box = self.tools.get(name)
        if box is None:
            raise RuntimeError(f"Paint has no {name} here")
        self._click(box[0] + box[2] / 2, box[1] + box[3] / 2)
        self.sleep(0.08)

    def draw(self, ops: list[Op]) -> None:
        place = to_screen(self.canvas)
        for op in ops:
            self._ours()
            tool = "pencil" if op.kind == "line" else "fill"
            if tool != self.tool:
                self._use(tool)
                self.tool = tool
            if op.color != self.color:
                self._use(op.color)
                self.color = op.color
            points = [place(p) for p in op.points]
            if op.kind == "fill":
                self._click(*points[0])
                continue
            self._stroke([points[0], *(s for a, b in zip(points, points[1:]) for s in between(a, b))], STROKE_S)


def canvas_of(controls: list[dict]) -> tuple[float, float, float, float]:
    """Where the canvas is seen: the group named after it, less the scroll bars."""
    found = [r["box"] for r in controls if r["kind"] == "Group" and "canvas" in r["name"].lower()]
    if not found:
        raise RuntimeError("could not find the canvas in Paint")
    left, top, w, h = max(found, key=lambda b: b[2] * b[3])
    return left, top, w - 14, h - 14


def has_drawing(controls: list[dict]) -> bool:
    """Something was done in this Paint window: its Undo button is on."""
    return any(r["kind"] == "Button" and r["name"].lower() == "undo" and r["enabled"] for r in controls)


def _paints() -> list[int]:  # pragma: no cover - needs Windows
    from ..screen.elements import open_windows
    from ..screen.open_app import process_of

    return [h for h, _ in open_windows() if process_of(h).lower() == "mspaint"]


def _wait_ready(read, hwnd: int, wait_s: float = 8.0) -> list[dict]:  # pragma: no cover - needs Windows
    end = time.monotonic() + wait_s
    while True:
        controls = read(hwnd) or []
        names = {r["name"].lower() for r in controls if r["box"][2] > 0}
        if {"pencil", "fill"} <= names and any("canvas" in n for n in names):
            return controls
        if time.monotonic() > end:
            raise RuntimeError("Paint did not get ready")
        time.sleep(0.2)


def run(body: str, here: bool = False, read: Callable[[int], list[dict] | None] | None = None,
        stopped: Callable[[], bool] = lambda: False) -> str:  # pragma: no cover - draws on the real screen
    """Draw the shapes in Paint. `here`: add to the drawing that is open."""
    try:
        ops = parse(body)
    except DrawError as exc:
        return f"could not draw: {exc}"
    if sys.platform != "win32":
        return "could not draw: this works in Paint on Windows only"
    from ..screen import open_app
    from ..screen.control import RealMouse, Windows
    from ..screen.elements import Reader, foreground, front_window

    if read is None:
        reader = Reader()
        read = reader._controls
    try:
        open_now = _paints()
        hwnd = open_now[0] if open_now else 0
        if hwnd and not here:
            front_window(hwnd)
            time.sleep(0.3)
            if has_drawing(_wait_ready(read, hwnd)):
                hwnd = 0  # their drawing stays as it is
        if not hwnd:
            app = open_app.resolve("paint")
            if app is None:
                return "could not draw: Paint is not installed"
            open_app.new_window(app)
            end = time.monotonic() + 10
            while not hwnd and time.monotonic() < end:
                time.sleep(0.1)
                hwnd = next((h for h in _paints() if h not in open_now), 0)
            if not hwnd:
                return "could not draw: Paint did not open"
        import ctypes

        front_window(hwnd)
        ctypes.windll.user32.ShowWindow(hwnd, 3)  # as big as the screen, so the drawing is easy to see
        time.sleep(0.5)
        with RealMouse() as mouse:
            Paint(Windows(), hwnd, _wait_ready(read, hwnd), foreground, stopped, mouse=mouse).draw(ops)
        time.sleep(0.2)
        if not has_drawing(read(hwnd) or []):
            return "could not draw: nothing showed on the canvas"
    except InterruptedError:
        return "stopped by the user; part of it is drawn"
    except Exception as exc:
        return f"could not finish the drawing: {exc}"
    return "it is drawn in Paint, in front of the user (not saved to a file)"
