"""The Stage: one click-through, capture-excluded window covering the whole
virtual screen. Everything the agent shows (glow, caption, pointer) is drawn
on its canvas."""

from __future__ import annotations

import sys
import tkinter as tk

KEY = "#010203"  # painted, then made see-through (Windows)


def see_through(win: tk.Misc) -> str:  # pragma: no cover - a window
    """Make the window's empty parts transparent; returns the colour to paint them."""
    if sys.platform == "win32":
        win.attributes("-transparentcolor", KEY)
    elif sys.platform == "darwin":
        win.attributes("-transparent", True)
        return "systemTransparent"
    return KEY


def mac_ghost(win: tk.Misc, title: str, click_through: bool) -> bool:  # pragma: no cover - needs a Mac
    """The same as _ghost on a Mac. False when the window was not found."""
    from AppKit import NSApplication

    win.title(title)
    win.update_idletasks()
    for one in NSApplication.sharedApplication().windows():
        if str(one.title()) == title:
            one.setIgnoresMouseEvents_(click_through)
            one.setSharingType_(0)  # left out of screenshots, where macOS still honours it
            one.setCollectionBehavior_(1 | 256)  # on every Space, and over full-screen apps
            return True
    return False


def _ghost(win: tk.Misc) -> None:  # pragma: no cover - needs a desktop
    """Click-through, no focus, and excluded from screenshots. The stage covers
    the whole screen, so without this it would swallow every click: then it
    raises, and Flitli works without the flying pointer."""
    if sys.platform == "darwin":
        if not mac_ghost(win, "Flitli stage", True):
            raise RuntimeError("macOS did not let clicks through it")
        return
    if sys.platform != "win32":
        raise RuntimeError("it is not made for Linux yet; watch the real mouse pointer instead")
    import ctypes

    user32 = ctypes.windll.user32
    win.update_idletasks()
    hwnd = user32.GetAncestor(win.winfo_id(), 2)
    ex = user32.GetWindowLongW(hwnd, -20)
    user32.SetWindowLongW(hwnd, -20, ex | 0x80000 | 0x20 | 0x80 | 0x08000000)
    user32.SetWindowDisplayAffinity(hwnd, 0x11)


def screen_rect(root: tk.Misc) -> tuple[int, int, int, int]:  # pragma: no cover - needs a display
    """(left, top, width, height) of the whole virtual screen."""
    if sys.platform == "win32":
        import ctypes

        gm = ctypes.windll.user32.GetSystemMetrics
        left, top, w, h = gm(76), gm(77), gm(78), gm(79)
        if w > 0 and h > 0:
            return left, top, w, h
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


class Stage:  # pragma: no cover - a window
    KEY = KEY

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.left, self.top, self.width, self.height = screen_rect(root)
        win = tk.Toplevel(root)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        empty = see_through(win)
        win.configure(bg=empty)
        win.geometry(f"{self.width}x{self.height}{self.left:+d}{self.top:+d}")
        self.canvas = tk.Canvas(win, width=self.width, height=self.height, bg=empty, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.win = win
        self._visible = False
        try:
            _ghost(win)
        except Exception:
            win.destroy()
            raise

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
