"""An explicit drawing mode for teaching on top of the desktop."""
from __future__ import annotations

import sys
import tkinter as tk

from .stage import screen_rect


class AnnotationBoard:
    """Capture the mouse only while open; Escape always withdraws the board."""

    def __init__(self, root, exclude_from_capture=True):
        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.title("Flitli annotations")
        self.win.attributes("-topmost", True)
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.mode = "pen"
        self.items = []
        self.current = None
        self.points = []
        if sys.platform == "win32":
            self.win.overrideredirect(True)
            self.win.configure(bg="#202333")
            # Color-keyed pixels pass mouse input on Windows; a translucent
            # tint keeps the board drawable while showing the desktop below.
            self.win.attributes("-alpha", 0.55)
            left, top, width, height = screen_rect(root)
            self.win.geometry(f"{width}x{height}{left:+d}{top:+d}")
            background = "#202333"
        else:
            # A normal bounded window is safer than an opaque full-screen overlay.
            self.win.geometry("900x600")
            background = "#202333"
        bar = tk.Frame(self.win, bg="#171827", padx=8, pady=6)
        bar.pack(fill="x")
        tk.Label(bar, text="FLITLI  /  ANNOTATE", bg="#171827", fg="#f7b2cc",
                 font=("Segoe UI", 10, "bold")).pack(side="left", padx=(4, 18))
        for label, action in (("Pen  1", lambda: self.select("pen")),
                              ("Arrow  2", lambda: self.select("arrow")),
                              ("Highlight  3", lambda: self.select("highlight")),
                              ("Undo  Ctrl+Z", self.undo), ("Clear", self.clear),
                              ("Done  Esc", self.close)):
            tk.Button(bar, text=label, command=action, bg="#34364c", fg="white",
                      activebackground="#b83d71", activeforeground="white", relief="flat",
                      padx=10, pady=5, cursor="hand2").pack(side="left", padx=2)
        self.status = tk.Label(bar, text="Pen", bg="#171827", fg="#f7b2cc")
        self.status.pack(side="right", padx=8)
        self.canvas = tk.Canvas(self.win, bg=background, highlightthickness=0, cursor="crosshair")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<ButtonPress-1>", self.start)
        self.canvas.bind("<B1-Motion>", self.move)
        self.canvas.bind("<ButtonRelease-1>", self.finish)
        self.win.bind("<Escape>", lambda e: self.close())
        self.win.bind("<Control-z>", lambda e: self.undo())
        for key, mode in (("1", "pen"), ("2", "arrow"), ("3", "highlight")):
            self.win.bind(key, lambda e, m=mode: self.select(m))
        from ..overlay import ghost
        ghost(self.win, False, exclude_from_capture)

    def show(self):
        self.win.deiconify()
        self.win.lift()
        self.win.focus_force()

    def close(self):
        # Never grab the pointer; withdrawing immediately restores desktop input.
        self.current = None
        self.win.withdraw()

    def select(self, mode):
        self.mode = mode
        self.status.config(text=mode.title())

    def start(self, event):
        self.points = [event.x, event.y, event.x, event.y]
        options = {"pen": dict(fill="#ff5e93", width=4, capstyle="round", joinstyle="round"),
                   "arrow": dict(fill="#ff5e93", width=5, arrow="last", arrowshape=(18, 22, 8)),
                   "highlight": dict(fill="#ffd34e", width=18, stipple="gray50", capstyle="round")}
        self.current = self.canvas.create_line(*self.points, **options[self.mode])
        self.items.append(self.current)

    def move(self, event):
        if self.current is None:
            return
        if self.mode == "arrow":
            self.points[-2:] = [event.x, event.y]
        else:
            self.points.extend((event.x, event.y))
        self.canvas.coords(self.current, *self.points)

    def finish(self, event):
        self.move(event)
        self.current = None

    def undo(self):
        if self.items:
            self.canvas.delete(self.items.pop())
            self.current = None

    def clear(self):
        for item in self.items:
            self.canvas.delete(item)
        self.items.clear()
        self.current = None
