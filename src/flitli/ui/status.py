"""The status pill (#42): a small window above the butterfly while a task
runs, with what it is doing ("Working · Step 3 of 6") and Pause and Stop
buttons. Unlike the stage, it takes clicks. It is hidden from Flitli's own
screenshots, so the model never reads its buttons as part of the screen.
"""

from __future__ import annotations

import sys
import tkinter as tk

from ..runstate import PAUSED, RUNNING, STOPPING, pill_text

DARK = "#141521"
CREAM = "#91F1D1"
PINK = "#514D75"
GAP = 8  # between the pill and the butterfly


class StatusPill:  # pragma: no cover - a window
    def __init__(self, root: tk.Tk, on_pause, on_stop, exclude_from_capture: bool = True) -> None:
        self.root = root
        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.configure(bg=DARK, padx=5, pady=5, highlightbackground="#41425B", highlightthickness=1)
        font = ("Nirmala UI", 9, "bold") if sys.platform == "win32" else ("Noto Sans", 9, "bold")
        self.label = tk.Label(self.win, text="", fg=CREAM, bg=DARK, font=font, padx=10, pady=4)
        self.label.pack(side="left")
        style = dict(fg="white", bg=DARK, activebackground=PINK, activeforeground="white", bd=0,
                     relief="flat", font=font, padx=8, pady=2, cursor="hand2")
        self.pause = tk.Button(self.win, text="Pause", command=on_pause, **style)
        self.pause.configure(bg="#30324A")
        self.pause.pack(side="left", padx=(0, 4), pady=3)
        self.stop = tk.Button(self.win, text="Stop", command=on_stop, **style)
        self.stop.configure(bg="#502438", fg="#FFD5DC", activebackground="#A52F50")
        self.stop.pack(side="left", padx=(0, 6), pady=3)
        self.shown = False
        self.win.withdraw()
        from ..overlay import ghost

        try:
            ghost(self.win, click_through=False, exclude_from_capture=exclude_from_capture)
        except Exception:
            pass

    def show(self, state: str, step: int, total: int, anchor: tuple[int, int, int]) -> None:
        """Show (or update) the pill above the butterfly at anchor (x, y, size)."""
        self.label.configure(text=pill_text(state, step, total))
        self.pause.configure(text="Resume" if state == PAUSED else "Pause",
                             state="normal" if state in (RUNNING, PAUSED) else "disabled")
        self.stop.configure(state="disabled" if state == STOPPING else "normal")
        self.win.update_idletasks()
        w, h = self.win.winfo_reqwidth(), self.win.winfo_reqheight()
        x, y, size = anchor
        top = y - h - GAP if y >= h + GAP else y + size + GAP
        self.win.geometry(f"+{max(0, x + size - w)}+{top}")
        if not self.shown:
            self.win.deiconify()
            self.win.lift()
            self.shown = True

    def hide(self) -> None:
        if self.shown:
            self.win.withdraw()
            self.shown = False
