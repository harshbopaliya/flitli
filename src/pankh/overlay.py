"""The floating voice bar: `pankh live`.

A small pill with no window frame, always above every app, at the bottom of
the screen. Click the mic (or press its shortcut from any app on Windows) and
speak; it stops listening when you pause. The bar shows what Pankh is
doing (listening, understanding, each step, questions with Yes/No) and
speaks the answer. Stop any time: the square button, Esc twice, or the
shortcut again. Drag it anywhere. Needs only tkinter (and the `voice`
extra for the microphone).
"""

from __future__ import annotations

import array
import math
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import font as tkfont

from .live import Live

KEY = "#010203"  # painted, then made see-through (Windows)
PILL = "#14114f"  # the logo's deep indigo
ORB = "#f48a1d"  # the icon's orange
TEXT = "#ffffff"
MUTED = "#b9b6d6"
SAFFRON, WHITE, GREEN = "#ff9933", "#ffffff", "#2fb344"
BAR_COLORS = ("#0b5f8a", "#16b3b0", "#fff1c1", "#16b3b0", "#0b5f8a")  # the feather: blue, teal, cream
W, H, ASK_H = 480, 64, 112
FONT = "Nirmala UI" if sys.platform == "win32" else "Noto Sans"  # covers all Indian scripts
# Tried in order; the first one no other app holds wins. (modifiers, key code, label)
HOTKEYS = ((0x3, 0x20, "Ctrl+Alt+Space"), (0x3, 0x4F, "Ctrl+Alt+O"), (0x3, 0x4A, "Ctrl+Alt+J"))
IDLE_TITLE = "Click the mic and speak"
RATE = 16000


class Recorder:  # pragma: no cover - needs a microphone
    """Records until the speaker pauses (or the mic is clicked again)."""

    MAX_S, SILENCE_S, WAIT_S = 29.5, 1.3, 8.0

    def __init__(self) -> None:
        import sounddevice

        self.level = 0.0
        self._chunks: list[bytes] = []
        self._started = time.monotonic()
        self._spoke_at = 0.0
        self._stream = sounddevice.RawInputStream(samplerate=RATE, channels=1, dtype="int16",
                                                  blocksize=RATE // 20, callback=self._on_audio)
        self._stream.start()

    def _on_audio(self, data, frames, when, status) -> None:
        raw = bytes(data)
        self._chunks.append(raw)
        samples = array.array("h")
        samples.frombytes(raw)
        rms = math.sqrt(sum(s * s for s in samples) / max(len(samples), 1))
        self.level = min(1.0, rms / 2500)
        if self.level > 0.12:
            self._spoke_at = time.monotonic()

    def finished(self) -> str:
        """'' while recording; else why it stopped: 'pause', 'long' or 'silent'."""
        now = time.monotonic()
        if now - self._started > self.MAX_S:
            return "long"
        if self._spoke_at and now - self._spoke_at > self.SILENCE_S:
            return "pause"
        if not self._spoke_at and now - self._started > self.WAIT_S:
            return "silent"
        return ""

    def stop(self) -> bytes:
        self._stream.stop()
        self._stream.close()
        return b"".join(self._chunks)


def watch_hotkey(on_press) -> str:  # pragma: no cover - Windows only
    """A shortcut that works from any app. Returns its label, or '' when none could be had."""
    if sys.platform != "win32":
        return ""
    import ctypes
    from ctypes import wintypes

    ready, got = threading.Event(), []

    def loop() -> None:
        user32 = ctypes.windll.user32
        no_repeat, wm_hotkey = 0x4000, 0x312
        for mods, key, label in HOTKEYS:
            if user32.RegisterHotKey(None, 1, mods | no_repeat, key):
                got.append(label)
                break
        ready.set()
        if not got:
            return
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == wm_hotkey:
                on_press()

    threading.Thread(target=loop, daemon=True).start()
    ready.wait(2)
    return got[0] if got else ""


class Overlay:  # pragma: no cover - a window
    def __init__(self, live_factory) -> None:
        self.events: queue.Queue = queue.Queue()
        self.live: Live = live_factory(self.events.put)
        self.root = tk.Tk()
        self.root.title("Pankh")
        self.root.overrideredirect(True)  # no frame, no taskbar button
        self.root.attributes("-topmost", True)
        self.root.configure(bg=KEY)
        if sys.platform == "win32":
            self.root.attributes("-transparentcolor", KEY)
        else:
            self.root.attributes("-alpha", 0.95)
        self.title_font = tkfont.Font(family=FONT, size=11, weight="bold")
        self.detail_font = tkfont.Font(family=FONT, size=9)
        self.canvas = tk.Canvas(self.root, width=W, height=H, bg=KEY, highlightthickness=0, bd=0)
        self.canvas.pack()
        self.idle_detail = "Any Indian language  ·  Esc Esc stops"
        self.kind, self.title, self.detail = "idle", IDLE_TITLE, self.idle_detail
        self.height = H
        self.recorder: Recorder | None = None
        self.entry: tk.Entry | None = None
        self.last_esc = 0.0
        self.idle_at = 0.0
        self.phase = 0.0
        self._drag = (0, 0)
        self._was_busy = False
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.x, self.y = sw - W - 24, sh - H - 72  # bottom-right, above the taskbar
        self._place()
        self._draw()
        self.root.bind("<Escape>", self._on_escape)
        shortcut = watch_hotkey(lambda: self.events.put(("hotkey",)))
        if shortcut:
            self.idle_detail = f"{shortcut} from any app  ·  Esc Esc stops  ·  any Indian language"
            self.detail = self.idle_detail
            self._draw()
        self.root.after(40, self._tick)

    # ------------------------------------------------------------ drawing
    def _place(self) -> None:
        self.root.geometry(f"{W}x{self.height}+{self.x}+{self.y - (self.height - H)}")
        self.canvas.configure(height=self.height)

    def _pill(self, x0, y0, x1, y1, r, **kw):
        c = self.canvas
        c.create_oval(x0, y0, x0 + 2 * r, y0 + 2 * r, outline="", **kw)
        c.create_oval(x1 - 2 * r, y0, x1, y0 + 2 * r, outline="", **kw)
        c.create_oval(x0, y1 - 2 * r, x0 + 2 * r, y1, outline="", **kw)
        c.create_oval(x1 - 2 * r, y1 - 2 * r, x1, y1, outline="", **kw)
        c.create_rectangle(x0 + r, y0, x1 - r, y1, outline="", **kw)
        c.create_rectangle(x0, y0 + r, x1, y1 - r, outline="", **kw)

    def _fit(self, text: str, font: tkfont.Font, width: int) -> str:
        text = " ".join(text.split())
        if font.measure(text) <= width:
            return text
        while text and font.measure(text + "…") > width:
            text = text[:-1]
        return text + "…"

    def _draw(self) -> None:
        c = self.canvas
        c.delete("all")
        h = self.height
        self._pill(1, 1, W - 1, h - 1, min(H // 2, 30), fill=PILL, tags=("drag",))
        cx, cy, r = H // 2 + 2, H // 2, 22
        c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=ORB, outline="", tags=("mic",))
        for i, color in enumerate(BAR_COLORS):
            x = cx - 12 + i * 6
            c.create_line(x, cy - 3, x, cy + 3, fill=color, width=4, capstyle="round", tags=("mic", f"bar{i}"))
        text_x, text_w = H + 10, W - H - 10 - 76
        c.create_text(text_x, 24, anchor="w", text=self._fit(self.title, self.title_font, text_w),
                      fill=TEXT, font=self.title_font, tags=("drag",))
        c.create_text(text_x, 44, anchor="w", text=self._fit(self.detail, self.detail_font, text_w),
                      fill=MUTED, font=self.detail_font, tags=("drag",))
        busy = self.live.busy or self.kind == "listening"
        c.create_text(W - 66, cy, text="⌨", fill=MUTED, font=(FONT, 14), tags=("type",))
        c.create_text(W - 30, cy, text="■" if busy else "✕", fill=SAFFRON if busy else MUTED,
                      font=(FONT, 13 if busy else 12), tags=("close",))
        if self.kind == "asking":
            for label, x, color, yes in (("Yes", W // 2 - 70, GREEN, True), ("No", W // 2 + 70, "#55527a", False)):
                tag = "yes" if yes else "no"
                self._pill(x - 52, H + 4, x + 52, H + 38, 17, fill=color, tags=(tag,))
                c.create_text(x, H + 21, text=label, fill=TEXT, font=self.title_font, tags=(tag,))
                c.tag_bind(tag, "<Button-1>", lambda e, y=yes: self._answer(y))
        c.tag_bind("mic", "<Button-1>", lambda e: self._mic())
        c.tag_bind("close", "<Button-1>", lambda e: self._close())
        c.tag_bind("type", "<Button-1>", lambda e: self._type())
        c.tag_bind("drag", "<ButtonPress-1>", self._drag_start)
        c.tag_bind("drag", "<B1-Motion>", self._drag_move)
        if self.entry is not None:
            c.create_window(text_x, cy, anchor="w", window=self.entry, width=text_w, height=30)

    def _bars(self) -> None:
        self.phase += 0.35
        kind = self.kind
        for i in range(5):
            if kind == "listening" and self.recorder is not None:
                amp = 3 + 15 * self.recorder.level * (0.6 + 0.4 * abs(math.sin(self.phase + i)))
            elif kind in ("hearing", "thinking"):
                amp = 4 + 7 * (1 + math.sin(self.phase - i * 0.9)) / 2
            elif kind == "speaking":
                amp = 4 + 12 * abs(math.sin(self.phase * 1.7 + i * 1.3) * math.cos(self.phase * 0.6 + i))
            elif kind in ("acting", "asking"):
                amp = 4 + 5 * (1 + math.sin(self.phase * 0.6 + i * 0.5)) / 2
            else:
                amp = (3, 6, 9, 6, 3)[i]
            cx, cy = H // 2 + 2, H // 2
            x = cx - 12 + i * 6
            self.canvas.coords(f"bar{i}", x, cy - amp, x, cy + amp)

    # ------------------------------------------------------------ actions
    def _set(self, kind: str, title: str, detail: str) -> None:
        self.kind, self.title, self.detail = kind, title or "", detail or ""
        self.height = ASK_H if kind == "asking" else H
        self.idle_at = time.monotonic() + 12 if kind in ("done", "error") or title == "Stopped" else 0.0
        self._place()
        self._draw()

    def _mic(self) -> None:
        if self.live.busy:
            return
        if self.recorder is not None:
            self._send_recording()
            return
        try:
            self.recorder = Recorder()
        except Exception as exc:
            self._set("error", "The microphone didn't start", f'{exc}. Install it with: pip install -e ".[voice]"')
            return
        self._set("listening", "Listening…", "Speak, then pause. Click the mic to send now.")

    def _send_recording(self) -> None:
        rec, self.recorder = self.recorder, None
        if rec is None:
            return
        pcm = rec.stop()
        self.live.start_audio(pcm, RATE)
        self._set("hearing", "Understanding…", "")

    def _type(self) -> None:
        if self.live.busy or self.recorder is not None:
            return
        if self.entry is not None:
            self.entry = None
            self._draw()
            return
        self.entry = tk.Entry(self.root, font=self.title_font, bg="#2a2670", fg=TEXT, insertbackground=TEXT,
                              relief="flat", highlightthickness=0)
        self.entry.bind("<Return>", self._submit_text)
        self.entry.bind("<Escape>", lambda e: self._type())
        self._draw()
        self.root.focus_force()
        self.entry.focus_set()

    def _submit_text(self, event=None) -> None:
        text = self.entry.get().strip() if self.entry else ""
        self.entry = None
        if text:
            self.live.start_text(text)
            self._set("thinking", "Thinking…", text)
        else:
            self._draw()

    def _answer(self, yes: bool) -> None:
        self.live.answer(yes)
        self._set("thinking", "Yes" if yes else "No", "")

    def _stop(self) -> None:
        if self.recorder is not None:
            self.recorder.stop()
            self.recorder = None
            self._set("idle", IDLE_TITLE, self.idle_detail)
        elif self.live.busy:
            self.live.stop()
            self._set("thinking", "Stopping…", "")

    def _close(self) -> None:
        if self.live.busy or self.recorder is not None:
            self._stop()
        else:
            self.root.destroy()

    def _on_escape(self, event=None) -> None:
        now = time.monotonic()
        if now - self.last_esc < 0.7:
            self._stop()
        self.last_esc = now

    def _drag_start(self, event) -> None:
        self._drag = (event.x_root - self.x, event.y_root - self.y)

    def _drag_move(self, event) -> None:
        self.x, self.y = event.x_root - self._drag[0], event.y_root - self._drag[1]
        self._place()

    # ------------------------------------------------------------ loop
    def _tick(self) -> None:
        try:
            while True:
                event = self.events.get_nowait()
                if event[0] == "hotkey":
                    if self.live.busy:
                        self._stop()
                    else:
                        self._mic()
                elif event[0] == "heard":
                    self._set("thinking", f"“{event[1]}”", "")
                elif event[0] == "state":
                    self._set(*event[1:])
        except queue.Empty:
            pass
        if self.recorder is not None:
            why = self.recorder.finished()
            if why == "silent":
                self.recorder.stop()
                self.recorder = None
                self._set("error", "I didn't hear anything", "Click the mic and speak")
            elif why:
                self._send_recording()
        if self.idle_at and time.monotonic() > self.idle_at and not self.live.busy:
            self._set("idle", IDLE_TITLE, self.idle_detail)
        if self.live.busy != self._was_busy:  # swap the stop button back to close
            self._was_busy = self.live.busy
            self._draw()
        self._bars()
        self.root.after(40, self._tick)

    def run(self) -> None:
        self.root.mainloop()


def run(live_factory) -> int:  # pragma: no cover - a window
    Overlay(live_factory).run()
    return 0
