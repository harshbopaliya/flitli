"""The floating Flitli butterfly: `flitli live`.

Only the Flitli butterfly floats above every app, in the bottom-right corner.
Click it, or press Ctrl+Alt+O from any app, and speak; it stops listening
when you pause and answers aloud. Its wings beat while it listens, works and
speaks, and a thin ring shows the state. When Flitli works on the screen, a
second butterfly flies to each spot just before the click, with a small ring
on the exact point, so you can follow along; clicks pass through it and it
never shows up in Flitli's own screenshots. When it needs a yes or no it asks
aloud and listens (clicking the butterfly also means yes). To stop: move the
mouse while it works on screen, press Esc twice in any app, or click the
butterfly. Drag it anywhere. Right-click: type a task, or quit.

Everything here runs on Tk's own thread; the task runs on a worker thread
(live.py) and only reaches the window through a queue.
"""

from __future__ import annotations

import math
import queue
import sys
import time
import tkinter as tk
from importlib import resources

from .voice.audio import RATE

KEY = "#010203"  # painted, then made see-through (Windows)
ICON = 64
PAD = 10
FRAMES = 8  # wing-beat frames in data/beat-<size>-<n>.png
FLY_ICON = 48
FLY_SIZE = 96  # the flying pointer's window; the target ring sits at its centre
FLY_MS = 420  # how long the flight to a new spot takes
SIZE = ICON + 2 * PAD
C = SIZE // 2
RING_R = ICON // 2 + 6
COLORS = {
    "listening": "#ef5c8f",
    "hearing": "#b80f49",
    "thinking": "#b80f49",
    "acting": "#ffb62b",
    "speaking": "#ffe09a",
    "asking": "#f07c00",
    "done": "#2fb344",
    "error": "#e5484d",
}
SPINNING = ("hearing", "thinking", "acting")
FLASH_S = 2.5  # how long the done / error ring stays
TICK_MS = 40


def ghost(win: tk.Misc, click_through: bool) -> None:  # pragma: no cover - Windows only
    """Hide a window from screenshots (so the model never sees Flitli itself)
    and, for the flying pointer, let clicks pass through to the app below."""
    if sys.platform != "win32":
        return
    import ctypes

    user32 = ctypes.windll.user32
    win.update_idletasks()
    hwnd = user32.GetAncestor(win.winfo_id(), 2)  # the top-level window
    if click_through:
        ex = user32.GetWindowLongW(hwnd, -20)
        user32.SetWindowLongW(hwnd, -20, ex | 0x80000 | 0x20 | 0x80 | 0x08000000)  # layered, transparent, tool, no-activate
    user32.SetWindowDisplayAffinity(hwnd, 0x11)  # exclude from capture (Windows 10 2004 and later)


def key_down(code: int) -> bool:  # pragma: no cover - Windows only
    if sys.platform != "win32":
        return False
    import ctypes

    return bool(ctypes.windll.user32.GetAsyncKeyState(code) & 0x8000)


def shortcut_down() -> bool:  # pragma: no cover - Windows only
    """Ctrl+Alt+O held right now, whatever app is in front. Polled from Tk's
    thread, so no extra thread or global hook is needed."""
    if sys.platform != "win32":
        return False
    import ctypes

    state = ctypes.windll.user32.GetAsyncKeyState
    return all(state(key) & 0x8000 for key in (0x11, 0x12, 0x4F))  # Ctrl, Alt, O


class Overlay:  # pragma: no cover - a window
    def __init__(self, live_factory) -> None:
        self.events: queue.Queue = queue.Queue()
        self.recorder = None  # the task being spoken
        self.answer_rec = None  # a yes/no being spoken (recorded by the worker)
        self.live = live_factory(self.events.put, self._listen_for_answer)
        self.root = tk.Tk()
        self.root.title("Flitli")
        self.root.overrideredirect(True)  # no frame, no taskbar button
        self.root.attributes("-topmost", True)
        self.root.configure(bg=KEY)
        if sys.platform == "win32":
            self.root.attributes("-transparentcolor", KEY)
        self.canvas = tk.Canvas(self.root, width=SIZE, height=SIZE, bg=KEY, highlightthickness=0, bd=0)
        self.canvas.pack()
        data = resources.files("flitli") / "data"
        self.frames = [tk.PhotoImage(file=str(data / f"beat-{ICON}-{i}.png")) for i in range(FRAMES)]
        self.fly_frames = [tk.PhotoImage(file=str(data / f"beat-{FLY_ICON}-{i}.png")) for i in range(FRAMES)]
        self.frame = 0.0
        r = RING_R
        self.ring = self.canvas.create_oval(C - r, C - r, C + r, C + r, outline="", width=3)
        self.arc = self.canvas.create_arc(C - r, C - r, C + r, C + r, start=90, extent=100,
                                          style="arc", outline="", width=4, state="hidden")
        self.body = self.canvas.create_image(C, C, image=self.frames[0])
        self.kind = "idle"
        self.flash_until = 0.0
        self.phase = 0.0
        self.last_esc = 0.0
        self.shortcut_was_down = False
        self.press = (0, 0)
        self.dragged = False
        self.entry_win: tk.Toplevel | None = None
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.x, self.y = sw - SIZE - 20, sh - SIZE - 64  # bottom-right, above the taskbar
        self.root.geometry(f"{SIZE}x{SIZE}+{self.x}+{self.y}")
        self.menu = tk.Menu(self.root, tearoff=0)
        self.menu.add_command(label="Type a task", command=self._type)
        self.menu.add_command(label="Quit", command=self.root.destroy)
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Button-3>", lambda e: self.menu.tk_popup(e.x_root, e.y_root))
        self.esc_was_down = False  # Esc is read from the keyboard state in _tick, in any app
        self._make_flyer()
        ghost(self.root, click_through=False)
        self.root.after(TICK_MS, self._tick)

    # ------------------------------------------------------------ the flying pointer
    def _make_flyer(self) -> None:
        fly = tk.Toplevel(self.root)
        fly.overrideredirect(True)
        fly.attributes("-topmost", True)
        fly.configure(bg=KEY)
        if sys.platform == "win32":
            fly.attributes("-transparentcolor", KEY)
        c = tk.Canvas(fly, width=FLY_SIZE, height=FLY_SIZE, bg=KEY, highlightthickness=0, bd=0)
        c.pack()
        m = FLY_SIZE // 2
        self.fly_ring = c.create_oval(m - 12, m - 12, m + 12, m + 12, outline=COLORS["listening"], width=3)
        self.fly_body = c.create_image(m - 22, m - 22, image=self.fly_frames[0])  # just up-left of the point
        self.fly_canvas, self.fly = c, fly
        self.fly_pos: tuple[float, float] | None = None  # centre, in screen pixels
        self.flight: tuple | None = None  # (start, end, started_at, done_event)
        fly.geometry(f"{FLY_SIZE}x{FLY_SIZE}+{self.x}+{self.y}")
        ghost(fly, click_through=True)
        fly.withdraw()

    def _fly_to(self, x: int, y: int, done) -> None:
        start = self.fly_pos or (self.x + SIZE / 2, self.y + SIZE / 2)
        self.flight = (start, (x, y), time.monotonic(), done)
        self.fly.deiconify()
        self.fly.attributes("-topmost", True)

    def _fly_step(self) -> None:
        if self.flight is None:
            return
        (x0, y0), (x1, y1), t0, done = self.flight
        t = min(1.0, (time.monotonic() - t0) * 1000 / FLY_MS)
        ease = t * t * (3 - 2 * t)
        lift = math.sin(math.pi * t) * min(120, 0.25 * math.hypot(x1 - x0, y1 - y0))  # a little arc, like a flight
        x, y = x0 + (x1 - x0) * ease, y0 + (y1 - y0) * ease - lift
        self.fly_pos = (x, y)
        self.fly.geometry(f"+{round(x - FLY_SIZE / 2)}+{round(y - FLY_SIZE / 2)}")
        self.fly_canvas.itemconfigure(self.fly_ring, state="normal" if t >= 1 else "hidden")
        if t >= 1:
            self.flight = None
            if done is not None:
                done.set()

    def _land(self) -> None:
        """The task is over: the pointer goes away."""
        self.flight = None
        self.fly_pos = None
        self.fly.withdraw()

    # ------------------------------------------------------------ input
    def _on_press(self, event) -> None:
        self.press = (event.x_root, event.y_root)
        self.dragged = False

    def _on_drag(self, event) -> None:
        dx, dy = event.x_root - self.press[0], event.y_root - self.press[1]
        if not self.dragged and abs(dx) + abs(dy) < 5:
            return
        self.dragged = True
        self.press = (event.x_root, event.y_root)
        self.x, self.y = self.x + dx, self.y + dy
        self.root.geometry(f"+{self.x}+{self.y}")

    def _on_release(self, event) -> None:
        if not self.dragged:
            self._activate()

    def _activate(self) -> None:
        """One click or the shortcut: talk, send, say yes, or stop."""
        if self.kind == "asking" or self.answer_rec is not None:
            self.answer_rec = None  # ends the spoken-answer recording
            self.live.answer(True)
            self._set("thinking")
        elif self.recorder is not None:
            self._send()
        elif self.live.busy:
            self._stop()
        else:
            self._listen()

    def _on_escape(self, event=None) -> None:
        now = time.monotonic()
        if now - self.last_esc < 0.7:
            self._stop()
        self.last_esc = now

    # ------------------------------------------------------------ voice
    def _listen(self) -> None:
        from .voice.mic import Recorder

        try:
            self.recorder = Recorder()
        except Exception as exc:
            print(f"flitli: the microphone didn't start: {exc}", file=sys.stderr)
            self._set("error")
            return
        self._set("listening")

    def _send(self) -> None:
        rec, self.recorder = self.recorder, None
        pcm = rec.stop() if rec else b""
        if pcm:
            self.live.start_audio(pcm, RATE)
            self._set("hearing")
        else:
            self._set("idle")

    def _listen_for_answer(self) -> bytes:
        """Called on the worker thread: record one spoken yes/no. The window
        only reads its loudness to draw the ring."""
        from .voice.mic import Recorder

        rec = Recorder(max_seconds=8, wait_seconds=6)
        self.answer_rec = rec
        try:
            while not rec.finished() and self.answer_rec is rec:
                time.sleep(0.05)
        finally:
            self.answer_rec = None
            pcm = rec.stop()
        return pcm

    def _stop(self) -> None:
        if self.recorder is not None:
            self.recorder.stop()
            self.recorder = None
        self.answer_rec = None
        if self.live.busy:
            self.live.stop()
        self._land()
        self._set("idle")

    # ------------------------------------------------------------ typing
    def _type(self) -> None:
        if self.entry_win is not None or self.live.busy:
            return
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg="#3a0620")
        entry = tk.Entry(win, width=34, font=("Nirmala UI" if sys.platform == "win32" else "Noto Sans", 11),
                         bg="#5a1838", fg="#ffffff", insertbackground="#ffffff", relief="flat")
        entry.pack(padx=8, pady=8)
        win.update_idletasks()
        win.geometry(f"+{self.x - win.winfo_reqwidth() - 6}+{self.y + (SIZE - win.winfo_reqheight()) // 2}")

        def close(event=None) -> None:
            self.entry_win = None
            win.destroy()

        def submit(event=None) -> None:
            text = entry.get().strip()
            close()
            if text and not self.live.busy:
                self.live.start_text(text)
                self._set("thinking")

        entry.bind("<Return>", submit)
        entry.bind("<Escape>", close)
        self.entry_win = win
        win.focus_force()
        entry.focus_set()

    # ------------------------------------------------------------ drawing
    def _set(self, kind: str) -> None:
        self.kind = kind
        self.flash_until = time.monotonic() + FLASH_S if kind in ("done", "error") else 0.0

    def _wings(self, kind: str) -> None:
        """Beat the wings: faster while working, with the voice while listening."""
        speed = {"hearing": 0.5, "thinking": 0.5, "acting": 0.6, "speaking": 0.35, "asking": 0.2, "done": 0.25}.get(kind, 0.0)
        if kind == "listening":
            rec = self.answer_rec or self.recorder
            speed = 0.15 + 0.6 * (rec.level if rec is not None else 0.0)
        if speed:
            self.frame = (self.frame + speed) % FRAMES
        elif int(self.frame) != 0:  # finish the beat, then rest with open wings
            self.frame = (self.frame + 0.5) % FRAMES
        self.canvas.itemconfigure(self.body, image=self.frames[int(self.frame)])
        if self.fly_pos is not None:
            self.fly_canvas.itemconfigure(self.fly_body, image=self.fly_frames[int(self.phase * 2.4) % FRAMES])

    def _draw(self) -> None:
        c, kind = self.canvas, self.kind
        if self.answer_rec is not None:
            kind = "listening"
        color = COLORS.get(kind, "")
        self.phase += 0.25
        self._wings(kind)
        r = RING_R
        if kind in SPINNING:
            c.itemconfigure(self.ring, outline="")
            c.itemconfigure(self.arc, state="normal", outline=color, start=(90 - self.phase * 40) % 360)
            return
        c.itemconfigure(self.arc, state="hidden")
        if not color:
            c.itemconfigure(self.ring, outline="")
            return
        width = 3
        if kind == "listening":
            rec = self.answer_rec or self.recorder
            level = rec.level if rec is not None else 0.0
            width = 2 + round(6 * level)
        elif kind in ("speaking", "asking"):
            width = 2 + round(2 * (1 + math.sin(self.phase)))
        grow = width // 2
        c.coords(self.ring, C - r - grow, C - r - grow, C + r + grow, C + r + grow)
        c.itemconfigure(self.ring, outline=color, width=width)

    # ------------------------------------------------------------ loop
    def _tick(self) -> None:
        try:
            while True:
                event = self.events.get_nowait()
                if event[0] == "state":
                    kind = event[1]
                    if kind == "error" and event[3:4]:
                        print(f"flitli: {event[2]}: {event[3]}", file=sys.stderr)
                    self._set("idle" if kind == "idle" else kind)
                    if kind in ("idle", "done", "error"):
                        self._land()
                elif event[0] == "point":  # ("point", x, y, why, done_event)
                    self._fly_to(event[1], event[2], event[4])
        except queue.Empty:
            pass
        if self.recorder is not None:
            why = self.recorder.finished()
            if why == "silent":
                self.recorder.stop()
                self.recorder = None
                self._set("idle")
            elif why:
                self._send()
        down = shortcut_down()
        if down and not self.shortcut_was_down:
            self._activate()
        self.shortcut_was_down = down
        esc = key_down(0x1B)  # Esc twice in any app stops a running task, like Skydive
        if esc and not self.esc_was_down and (self.live.busy or self.recorder is not None):
            self._on_escape()
        self.esc_was_down = esc
        self._fly_step()
        if self.flash_until and time.monotonic() > self.flash_until:
            self._set("idle")
        self._draw()
        self.root.after(TICK_MS, self._tick)

    def run(self) -> None:
        self.root.mainloop()


def run(live_factory) -> int:  # pragma: no cover - a window
    Overlay(live_factory).run()
    return 0
