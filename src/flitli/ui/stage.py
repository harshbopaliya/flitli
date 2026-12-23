"""The Stage: one click-through, capture-excluded window covering the whole
virtual screen, every monitor included (also those left of or above the main
one). Everything the agent shows (glow, caption, pointer) is drawn on its
canvas."""

from __future__ import annotations

import sys
import tkinter as tk

KEY = "#010203"  # painted, then made see-through (Windows)
WDA_NONE = 0x00  # visible to capture, so screen recorders can see it
WDA_EXCLUDEFROMCAPTURE = 0x11  # hidden from all capture (Windows 10 2004 and later)
MARK_COLOR = "#FF517F"
MARK_MS = 12000  # marks leave by themselves after this
MAX_MARKS = 5
ARROW_PX = 60  # how far an arrow's tail is from its control, across and down


def _ghost(win: tk.Misc, exclude_from_capture: bool = True, user32=None) -> None:
    """Click-through, no focus, and hidden from screenshots unless
    exclude_from_capture is False (show_in_recordings). Pass user32 to test
    without a real window."""
    if user32 is None:
        if sys.platform != "win32":  # pragma: no cover - Windows only
            return
        import ctypes

        user32 = ctypes.windll.user32
    win.update_idletasks()
    hwnd = user32.GetAncestor(win.winfo_id(), 2)
    ex = user32.GetWindowLongW(hwnd, -20)
    user32.SetWindowLongW(hwnd, -20, ex | 0x80000 | 0x20 | 0x80 | 0x08000000)
    user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE if exclude_from_capture else WDA_NONE)


def screen_rect(root: tk.Misc) -> tuple[int, int, int, int]:  # pragma: no cover - needs a display
    """(left, top, width, height) of the whole virtual screen."""
    if sys.platform == "win32":
        import ctypes

        gm = ctypes.windll.user32.GetSystemMetrics
        left, top, w, h = gm(76), gm(77), gm(78), gm(79)
        if w > 0 and h > 0:
            return left, top, w, h
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


def _monitors() -> list:  # pragma: no cover - needs a display
    try:
        from ..screen.monitors import list_monitors

        return list_monitors()
    except Exception:
        return []


class Marks:
    """A few circles, arrows and underlines around controls, given as screen
    boxes (left, top, width, height). The next set replaces them, clear()
    removes them, and after MARK_MS they leave by themselves."""

    def __init__(self, stage) -> None:
        self.stage = stage
        self.items: list = []
        self.timer = None

    def clear(self) -> None:
        canvas = self.stage.canvas
        if self.timer is not None:
            canvas.after_cancel(self.timer)
            self.timer = None
        for item in self.items:
            canvas.delete(item)
        self.items = []

    def show(self, marks: list) -> None:
        self.clear()
        for mark in marks[:MAX_MARKS]:
            self._draw(mark["box"], mark.get("shape", "circle"), mark.get("label", ""))
        if self.items:
            self.timer = self.stage.canvas.after(MARK_MS, self.clear)

    def _draw(self, box, shape: str, label: str) -> None:
        canvas = self.stage.canvas
        x, y, w, h = box
        x, y = self.stage.to_canvas(x, y)
        at, anchor = (x + w / 2, y - 14), "s"  # the label: above the control
        if shape == "arrow":  # from below and left, or the other way near an edge
            left = x - ARROW_PX >= 0
            below = y + h + ARROW_PX <= self.stage.height
            tip = (x if left else x + w, y + h if below else y)
            tail = (tip[0] + (-ARROW_PX if left else ARROW_PX), tip[1] + (ARROW_PX if below else -ARROW_PX))
            self.items.append(canvas.create_line(*tail, *tip, fill=MARK_COLOR, width=5, arrow="last",
                                                 arrowshape=(18, 22, 8)))
            at, anchor = tail, "n" if below else "s"
        elif shape == "underline":
            self.items.append(canvas.create_line(x, y + h + 4, x + w, y + h + 4, fill=MARK_COLOR, width=4))
        else:
            self.items.append(canvas.create_oval(x - 8, y - 8, x + w + 8, y + h + 8, outline=MARK_COLOR, width=4))
        if label:
            text = canvas.create_text(*at, text=label, anchor=anchor, fill="white", font=("Segoe UI", 11, "bold"))
            x1, y1, x2, y2 = canvas.bbox(text)
            back = canvas.create_rectangle(x1 - 5, y1 - 2, x2 + 5, y2 + 2, fill="#202333", outline=MARK_COLOR)
            canvas.tag_raise(text, back)
            self.items += [back, text]


class Stage:  # pragma: no cover - a window
    KEY = KEY

    def __init__(self, root: tk.Tk, exclude_from_capture: bool = True) -> None:
        self.root = root
        self.left, self.top, self.width, self.height = screen_rect(root)
        self.monitors = _monitors()
        win = tk.Toplevel(root)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=KEY)
        if sys.platform == "win32":
            win.attributes("-transparentcolor", KEY)
        win.geometry(f"{self.width}x{self.height}{self.left:+d}{self.top:+d}")
        self.canvas = tk.Canvas(win, width=self.width, height=self.height, bg=KEY, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.win = win
        self.marks = Marks(self)
        self._visible = False
        _ghost(win, exclude_from_capture=exclude_from_capture)

    @property
    def visible(self) -> bool:
        return self._visible

    def show(self) -> None:
        if not self._visible:
            self.win.deiconify()
            self._visible = True
        self.raise_()

    def hide(self) -> None:
        if self._visible:
            self.win.withdraw()
            self._visible = False

    def to_canvas(self, x: float, y: float) -> tuple[float, float]:
        return x - self.left, y - self.top

    def raise_(self) -> None:
        self.win.attributes("-topmost", True)
        self.win.lift()
