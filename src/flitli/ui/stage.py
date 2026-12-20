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
