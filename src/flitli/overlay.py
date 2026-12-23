"""The floating Flitli butterfly: `flitli live`.

Only the Flitli butterfly floats above every app, in the bottom-right corner.
Click it or press Ctrl+P+K on Windows to toggle continuous listening.
After each reply it listens again. Its wings beat while it listens, works and
speaks, and a thin ring shows the state. When Flitli works on the screen, a
full-screen click-through stage (ui/stage.py) shows an agent pointer that
glides to each spot, clicks with a ripple and types visibly, a caption saying
what it does, and a glowing screen edge; none of it shows up in Flitli's own
screenshots. `flitli live --demo` replays a scripted tour. When it needs a yes or no it asks
aloud and listens (clicking the butterfly also means yes). To stop: press
Esc twice in any app, or click the butterfly. Moving the mouse while it works
on screen makes it wait until the mouse rests. Drag it anywhere. Right-click: type a task, turn Always listen on or
off (just speak between tasks, no click: --always-listen), or quit.

Everything here runs on Tk's own thread (a 40 ms tick, plus a 16 ms loop for
the animation while the stage is visible); the task runs on a worker thread
(live.py) and only reaches the window through a queue.
"""

from __future__ import annotations

import math
import os
import queue
import sys
import time
import tkinter as tk
from importlib import resources

from .ui import effects as fx
from .ui.caption import Caption
from .ui.glow import EdgeGlow
from .ui.pointer import PINK, AgentPointer
from .ui.stage import Stage
from .voice.audio import RATE

KEY = "#010203"  # painted, then made see-through (Windows)
ICON = 64
PAD = 10
FRAMES = 8  # wing-beat frames in data/beat-<size>-<n>.png
FLY_ICON = 48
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
FAST_MS = 16  # the animation loop, while the stage is visible
AFTER_SPEECH_S = 1.5  # the reply stays this long after its last word
COST_S = 6.0  # how long the time, tokens and cost stay in the corner
HEARD_S = 3.0  # how long "You said ..." stays
ORANGE = "#f07c00"
WORKING = ("hearing", "thinking", "acting", "speaking", "asking")  # the arrow stays on screen
PARK_EVERY_S = 0.4  # how often the resting arrow checks which window is in front
POINT_HOLD_S = 2.0  # after the agent points somewhere, leave the arrow there this long


WDA_NONE = 0x00  # visible to capture, so screen recorders can see it
WDA_EXCLUDEFROMCAPTURE = 0x11  # exclude from all capture (Windows 10 2004 and later)


def ghost(win: tk.Misc, click_through: bool, exclude_from_capture: bool = True, user32=None) -> None:
    """Hide a window from screenshots (so the model never sees Flitli itself),
    unless exclude_from_capture is False (show_in_recordings, for demo
    recordings). For the flying pointer, let clicks pass through to the app
    below. Pass user32 to test without a real window."""
    if user32 is None:
        if sys.platform != "win32":  # pragma: no cover - Windows only
            return
        import ctypes

        user32 = ctypes.windll.user32
    win.update_idletasks()
    hwnd = user32.GetAncestor(win.winfo_id(), 2)  # the top-level window
    if click_through:
        ex = user32.GetWindowLongW(hwnd, -20)
        user32.SetWindowLongW(hwnd, -20, ex | 0x80000 | 0x20 | 0x80 | 0x08000000)  # layered, transparent, tool, no-activate
    user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE if exclude_from_capture else WDA_NONE)


def key_down(code: int) -> bool:  # pragma: no cover - Windows only
    if sys.platform != "win32":
        return False
    import ctypes

    return bool(ctypes.windll.user32.GetAsyncKeyState(code) & 0x8000)


def shortcut_down() -> bool:  # pragma: no cover - Windows only
    """Ctrl+P+K held right now, whatever app is in front. Polled from Tk's
    thread, so no extra thread or global hook is needed."""
    if sys.platform != "win32":
        return False
    return key_down(0x11) and key_down(0x50) and key_down(0x4B)


def foreground_rect() -> tuple[int, int, int, int] | None:  # pragma: no cover - Windows only
    """(left, top, width, height) of the window in front, unless it is one of
    Flitli's own or minimised; None elsewhere."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd or user32.IsIconic(hwnd):
        return None
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if pid.value == os.getpid():
        return None
    r = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return None
    w, h = r.right - r.left, r.bottom - r.top
    if w < 120 or h < 80:
        return None
    return r.left, r.top, w, h


class Overlay:  # pragma: no cover - a window
    def __init__(self, live_factory) -> None:
        self.events: queue.Queue = queue.Queue()
        self.recorder = None  # the task being spoken
        self.answer_rec = None  # a yes/no being spoken (recorded by the worker)
        self.live = live_factory(self.events.put, self._listen_for_answer)
        # always listening between tasks (#125): just speak, no click; the menu turns it off and on
        self.always_listen = bool(getattr(getattr(self.live, "cfg", None), "always_listen", False))
        self.ear = None  # the ear.Ear that finds spoken tasks
        self.ear_stream = None  # the open microphone while nothing runs
        self.last_work = time.monotonic()  # when flitli last worked or spoke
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
        self.reply_text = ""
        self.reply_until = 0.0  # when to hide the reply; never while it is being spoken
        self.cost_until = 0.0
        self.press = (0, 0)
        self.dragged = False
        self.entry_win: tk.Toplevel | None = None
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.x, self.y = sw - SIZE - 20, sh - SIZE - 64  # bottom-right, above the taskbar
        self.root.geometry(f"{SIZE}x{SIZE}+{self.x}+{self.y}")
        self.menu = tk.Menu(self.root, tearoff=0)
        self.menu.add_command(label="Type a task", command=self._type)
        self.mute_var = tk.BooleanVar(value=False)
        self.menu.add_checkbutton(label="Mute microphone", variable=self.mute_var, command=self._mute_input)
        self.mute_dot = self.canvas.create_oval(SIZE-22, 5, SIZE-6, 21, fill="#FC5068",
                                                outline="white", width=2, state="hidden")
        self.menu.add_command(label="Annotate screen…", command=self._annotate)
        self.menu.add_command(label="Clear diagram", command=lambda: self.diagram.hide())
        self.menu.add_command(label="Clear writing and highlights", command=self._clear_marks)
        self.listen_var = tk.BooleanVar(value=self.always_listen)
        self.menu.add_checkbutton(label="Always listen", variable=self.listen_var, command=self._toggle_listen)
        self.menu.add_command(label="Last task's screen steps", command=self._show_audit)
        self.menu.add_command(label="Quit", command=self.root.destroy)
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Button-3>", lambda e: self.menu.tk_popup(e.x_root, e.y_root))
        self.esc_was_down = False  # Esc is read from the keyboard state in _tick, in any app
        self._show_in_recordings = bool(getattr(getattr(self.live, "cfg", None), "show_in_recordings", False))
        self._stage_shown_before = False  # was the stage visible before we hid it for a screenshot
        self.stage = self.pointer = self.caption = self.glow = None
        from .ui.cards import Card

        self.diagram = Card(self.root, not self._show_in_recordings, diagram=True)
        from .ui.notes import Note
        self.note = Note(self.root, not self._show_in_recordings)
        self.guide = None
        self.annotation = None
        self.draft = ""
        self.bar_position = None
        self.compact = None
        try:
            if sys.platform == "win32":
                self.stage = Stage(self.root, exclude_from_capture=not self._show_in_recordings)
                self.pointer = AgentPointer(self.stage, self.fly_frames)
                self.caption = Caption(self.stage)
                self.glow = EdgeGlow(self.stage)
            else:
                self.compact = Card(self.root, not self._show_in_recordings)
        except Exception as exc:
            print(f"flitli: the on-screen pointer is unavailable: {exc}", file=sys.stderr)
            self.stage = None
        # the status pill (#42): the step count, Pause and Stop, while a task runs
        self.pill = None
        self.run_state, self.step, self.total = "running", 0, 0
        cfg = getattr(self.live, "cfg", None)
        if getattr(cfg, "status_pill", True) and hasattr(self.live, "toggle_pause"):
            try:
                from .ui.status import StatusPill

                self.pill = StatusPill(self.root, on_pause=self._pause_clicked, on_stop=self._stop_clicked,
                                       exclude_from_capture=not self._show_in_recordings)
            except Exception as exc:
                print(f"flitli: the status pill is unavailable: {exc}", file=sys.stderr)
        if hasattr(self.live, "size"):  # the demo tours the real screen
            self.live.size = (sw, sh)
        self.fast_on = False
        self.caption_until = 0.0  # when to hide the caption (0: leave it)
        self.docked = False  # caption pinned at the top instead of following the pointer
        self.last_show = 0.0
        self.last_point = 0.0  # when the agent last pointed at a spot
        self.last_park = 0.0
        self.park_rect: tuple[int, int, int, int] | None = None
        ghost(self.root, click_through=False, exclude_from_capture=not self._show_in_recordings)
        self.root.after(TICK_MS, self._tick)

    def _annotate(self) -> None:
        if (self.live.busy or self.kind == "asking" or self.answer_rec is not None
                or self.recorder is not None or any(t.is_alive() for t in
                                                   list(getattr(self.live, "_background", {}).values()))):
            self._say("Finish the current task or recording before drawing", for_s=FLASH_S)
            return
        if self.entry_win is not None:
            self.close_entry()
        try:
            if self.annotation is None:
                from .ui.annotations import AnnotationBoard
                self.annotation = AnnotationBoard(self.root, not self._show_in_recordings)
            self.annotation.show()
        except Exception as exc:
            print(f"flitli: annotations unavailable: {exc}", file=sys.stderr)
            if self.annotation is not None:
                self.annotation.close()

    # ------------------------------------------------------------ the on-screen stage
    def _ui(self, fn, *args) -> None:
        """A drawing error must never kill the task."""
        if self.stage is None or fn is None:
            return
        try:
            fn(*args)
        except Exception as exc:
            print(f"flitli: drawing error: {exc}", file=sys.stderr)

    def _stage_on(self) -> None:
        if self.stage is None:
            return
        if not self.stage.visible:
            self._ui(self.stage.show)
        if not self.fast_on:
            self.fast_on = True
            self.root.after(FAST_MS, self._fast)

    def _fast(self) -> None:
        if self.stage is None or not self.stage.visible or (
                self.guide and self.kind == "idle" and not self.caption_until and not self.reply_until and not self.pointer.busy):
            self.fast_on = False
            return
        now = time.monotonic()
        self._ui(self.pointer.tick, now)
        if not self.docked:
            pos = self.pointer.position
            if pos:
                self._ui(self.caption.follow, pos[0], pos[1])
        self._ui(self.caption.tick, now)
        self._ui(self.glow.tick, now)
        self.root.after(FAST_MS, self._fast)

    def _say(self, title: str, detail: str = "", accent: str = "#ffb62b", for_s: float = 0.0, dock: bool = False) -> None:
        if self.stage is None:
            if self.compact:
                self.compact.show(title, [detail] if detail else [])
                self.caption_until = time.monotonic() + for_s if for_s else 0.0
            return
        self._stage_on()
        self.docked = dock
        if dock:
            self._ui(self.caption.dock_top)
        self._ui(self.caption.say, title, detail, accent)
        self.caption_until = time.monotonic() + for_s if for_s else 0.0

    def _land(self) -> None:
        """The task is over: the pointer goes away."""
        if self.stage is None:
            return
        self._ui(self.pointer.land)

    def _park(self, force: bool = False) -> None:
        """Keep the arrow on screen while the agent works without
        clicking (thinking, running a command, speaking): it rests over the
        window in front and flies to each new window as it opens."""
        if self.stage is None or self.pointer is None:
            return
        now = time.monotonic()
        self.last_park = now
        if now - self.last_point < POINT_HOLD_S or self.pointer.busy and self.pointer.position is not None:
            return
        rect = foreground_rect()
        if rect is None:  # no window in front: rest on the main monitor, not across all of them
            from .screen.monitors import stage_area

            rect = stage_area(self.stage)
        if not force and rect == self.park_rect and self.pointer.position is not None:
            return
        self.park_rect = rect
        self._stage_on()
        x, y = fx.park_spot(rect)
        self._ui(self.pointer.fly_to, x, y)

    def _quiet(self) -> None:
        """Hide the stage once nothing is moving, showing or glowing."""
        if self.stage is None or not self.stage.visible:
            return
        if self.kind in ("idle", "done", "error") and not self.caption_until and not self.reply_until \
                and not self.cost_until and not self.pointer.busy and not self.guide:
            self._ui(self.caption.hide)
            self._ui(self.glow.set_mode, "off")
            self._ui(self.stage.hide)

    def _glow_for(self, kind: str) -> None:
        mode = {"listening": "listening", "asking": "asking", "hearing": "working", "thinking": "working",
                "acting": "working"}.get(kind)
        if self.stage is None:
            return
        if mode:
            self._stage_on()
            self._ui(self.glow.set_mode, mode)
        elif kind in ("idle", "done", "error"):
            self._ui(self.glow.set_mode, "off")

    def _on_hide(self, hidden: bool, done) -> None:  # ("hide_overlay", hidden, done_event)
        """Withdraw the overlay while the model takes its own screenshot, so it
        stays out of that shot even when show_in_recordings leaves it in capture.
        Only used when show_in_recordings is on."""
        try:
            if hidden:
                self._stage_shown_before = self.stage is not None and self.stage.visible
                panels = (self.note.win, self.diagram.win, self.entry_win,
                          self.annotation.win if self.annotation else None)
                self._restore_panels = [win for win in panels if win and win.winfo_viewable()]
                for win in self._restore_panels:
                    win.withdraw()
                self.root.withdraw()
                if self.pill is not None:
                    self.pill.win.withdraw()
                if self.stage is not None:
                    self.stage.hide()
            else:
                self.root.deiconify()
                for win in getattr(self, "_restore_panels", ()):
                    if win.winfo_exists():
                        win.deiconify()
                self._restore_panels = []
                if self.pill is not None and self.pill.shown:
                    self.pill.win.deiconify()
                if self.stage is not None and self._stage_shown_before:
                    self.stage.show()
                self._stage_shown_before = False
        finally:
            if done is not None:
                done.set()

    def _on_point(self, event) -> None:  # ("point", x, y, why, done_event)
        _, x, y, why, done = event
        if self.stage is None:
            if done is not None:
                done.set()
            return
        self._stage_on()
        self.docked = False
        self.last_point = time.monotonic()
        self._ui(self.pointer.fly_to, x, y, why, done)
        if why:
            self._say(why)

    def _on_show(self, d: dict) -> None:
        if d.get("kind") == "guide":
            self._clear_marks(clear_note=False)
            if self.stage:
                self._stage_on()
                x, y, w, h = d["box"]
                x, y = self.stage.to_canvas(x, y)
                self.guide = self.stage.canvas.create_oval(x-8, y-8, x+w+8, y+h+8, outline="#FF517F", width=4)
                self.stage.marks.show(d.get("marks", []))
            self._say(d["why"], for_s=6, dock=True)
            return
        if self.stage is None:
            return
        self._stage_on()
        self.last_show = time.monotonic()
        kind = d.get("kind")
        if kind in ("click", "type", "scroll", "drag", "press", "release"):
            self.last_point = self.last_show
        if kind == "step":
            self._say(f"Step {d.get('n', '')} · {d.get('why') or d.get('action', '')}".strip())
        elif kind == "plan":
            box = d.get("box")
            if box:
                self._ui(self.pointer.highlight, box)
            steps = d.get("steps") or []
            if steps:
                self.caption_until = time.monotonic() + FLASH_S
                self._ui(self.caption.show_plan, steps)
        elif kind == "click":
            self._ui(self.pointer.click, d["x"], d["y"], d.get("button", "left"), d.get("times", 1))
            times, button = d.get("times", 1), d.get("button", "left")
            self._say("Double-clicking" if times == 2 else "Right-clicking" if button == "right" else "Clicking")
        elif kind == "type":
            text = d.get("text", "")
            if "shown" in d:
                self._ui(self.pointer.typed, text, d["shown"])
            else:
                self._ui(self.pointer.typing, text)
        elif kind == "key":
            keys = str(d.get("keys", ""))
            self._ui(self.pointer.key, keys)
            pretty = " + ".join(k.strip().capitalize() if len(k.strip()) > 1 else k.strip().upper() for k in keys.split("+"))
            self._say(f"Pressing {pretty}")
        elif kind == "scroll":
            self._ui(self.pointer.scroll, d["x"], d["y"], d.get("amount", 0))
            self._say("Scrolling")
        elif kind == "drag":  # the butterfly travels the drag's path, start to drop
            self._ui(self.pointer.click, d["x"], d["y"], "left", 1)
            self._ui(self.pointer.fly_to, d["x2"], d["y2"], "Dragging")
            self._say("Dragging")
        elif kind in ("press", "release"):
            self._ui(self.pointer.click, d["x"], d["y"], "left", 1)
            self._say("Holding the button" if kind == "press" else "Letting go")
        elif kind == "wait":
            self._say("Waiting")
        elif kind == "privacy":
            note = str(d.get("note", "")).strip()
            if note:
                self._say(note, accent="#2fb344")

    def _on_state(self, event) -> None:
        kind, title = event[1], event[2] if len(event) > 2 else ""
        detail = event[3] if len(event) > 3 else ""
        if kind == "error" and detail:
            print(f"flitli: {title}: {detail}", file=sys.stderr)
        self._set("idle" if kind == "idle" else kind)
        if kind in ("idle", "done", "error"):
            self.step = self.total = 0
            if self.pill is not None:
                self._ui_pill(self.pill.hide)
        elif kind in ("thinking", "acting", "speaking", "asking"):
            self._update_pill()
        if kind == "done" and not title and detail == "talker":
            title, detail = self.reply_text, ""
        if kind in ("idle", "done", "error"):
            self.reply_text = ""
            self.park_rect = None
            if self.compact:
                self.compact.hide()
            self._land()
            if kind == "done" and title:
                self._reply(title)
            elif kind != "idle" and (title or detail):
                self._say(title or detail, detail if title else "", "#2fb344" if kind == "done" else "#e5484d", FLASH_S)
        elif kind == "asking":
            if title:
                self._say(title, detail, ORANGE)
        elif kind == "thinking":
            self._park()
            self._say(title or "Thinking…", accent=PINK)
        elif kind == "acting":
            self._park()
            if time.monotonic() - self.last_show > 1.5:
                self._say(title or "Working", accent=PINK)
        elif kind == "speaking":
            self._park()
            if title:
                self.reply_text = title
                self._reply(title)

    def _reply(self, text: str) -> None:
        duration = min(30, max(4, len(text) / 14))
        if self.stage is None:
            self._say(text, for_s=duration)
            return
        self._stage_on()
        self.docked = True
        self._ui(self.caption.reply, text)
        self.reply_until = time.monotonic() + duration

    def _reply_tick(self, now: float) -> None:
        """Take the reply away once its time is over and the voice has finished it."""
        if self.reply_until:
            if self.kind == "speaking" or bool(getattr(self.live, "speaking", False)):
                self.reply_until = max(self.reply_until, now + AFTER_SPEECH_S)
            elif now > self.reply_until:
                self.reply_until = 0.0
                self._ui(self.caption.hide_reply)
        if self.cost_until and now > self.cost_until:
            self.cost_until = 0.0
            self._ui(self.caption.show_cost, "")

    def _show_audit(self) -> None:
        """The last task's screen steps (#56), in the caption; flitli audit --undo reverses them."""
        from .screen import audit
        from .ui.caption import format_step_list

        cfg = getattr(self.live, "cfg", None)
        steps = audit.last_task(cfg.data_dir) if cfg is not None else []
        lines = [f"{i}. {audit.describe(e)}" for i, e in enumerate(steps, 1)] or ["No screen steps logged yet"]
        if self.stage is None:
            self._say("Last task's screen steps", format_step_list(lines, max_lines=6), for_s=8)
            return
        self._stage_on()
        self.docked = True
        self._ui(lambda: self.caption.say("Last task's screen steps", format_step_list(lines, max_lines=6), PINK,
                                          keep_newlines=True))
        self._ui(self.caption.dock_top)
        self.caption_until = time.monotonic() + 8.0

    # ------------------------------------------------------------ the status pill (#42)
    def _ui_pill(self, fn, *args) -> None:
        try:
            fn(*args)
        except Exception as exc:
            print(f"flitli: status pill error: {exc}", file=sys.stderr)

    def _update_pill(self) -> None:
        if self.pill is None or self.kind in ("idle", "done", "error", "listening"):
            return
        self._ui_pill(self.pill.show, self.run_state, self.step, self.total, (self.x, self.y, SIZE))

    def _pause_clicked(self) -> None:
        self.run_state = self.live.toggle_pause()
        self._update_pill()

    def _stop_clicked(self) -> None:
        self._clear_marks(clear_note=False)
        self.live.stop()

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
        if self.pill is not None and self.pill.shown:
            self._update_pill()  # the pill stays above the butterfly

    def _on_release(self, event) -> None:
        if not self.dragged:
            self._activate()

    def _activate(self) -> None:
        """One click or the shortcut: talk, send, say yes, or stop."""
        if getattr(self, "annotation", None) and self.annotation.win.winfo_viewable():
            self.annotation.close()
            return
        if self.entry_win is not None and not self.live.busy:
            self.close_entry()
        if self.kind == "asking" or self.answer_rec is not None:
            self.answer_rec = None  # ends the spoken-answer recording
            self.live.answer(True)
            self._set("thinking")
        elif self.recorder is not None:
            self._send()
        elif self.live.busy:
            self._stop()
        else:
            self._toggle_session()

    def _toggle_session(self) -> None:
        if self.annotation and self.annotation.win.winfo_viewable():
            self.annotation.close()
            return
        if self.entry_win is not None:
            self.close_entry()
        if not self.always_listen and self.mute_var.get():
            self._say("Microphone muted", "Right-click to unmute", for_s=FLASH_S)
            return
        self.listen_var.set(not self.always_listen)
        self._toggle_listen()

    def _on_escape(self, event=None) -> None:
        now = time.monotonic()
        if now - self.last_esc < 1.0:
            self._stop()
        self.last_esc = now

    # ------------------------------------------------------------ voice
    def _mute_input(self) -> None:
        from .voice import mic

        muted = self.mute_var.get()
        if muted:
            mic.muted.set()
            if self.recorder is not None:
                self.recorder.stop()
                self.recorder = None
                self._set("idle")
            self.answer_rec = None
        else:
            mic.muted.clear()
        self.canvas.itemconfigure(self.mute_dot, state="normal" if muted else "hidden")
        if self.kind != "asking":
            self._say("Microphone muted" if muted else "Microphone on", for_s=FLASH_S)

    def _listen(self) -> None:
        from .voice import mic

        if self.mute_var.get():
            self._say("Microphone muted", "Right-click to unmute", for_s=FLASH_S)
            return
        try:
            self.recorder = mic.Recorder(stream_factory=getattr(self.live, "new_stream", None),
                                        silence=mic.turn_silence(getattr(self.live, "cfg", None)))
        except Exception as exc:
            print(f"flitli: the microphone didn't start: {exc}", file=sys.stderr)
            self._set("error")
            return
        self._set("listening")

    def _send(self) -> None:
        rec, self.recorder = self.recorder, None
        pcm = rec.stop(submit=True) if rec else b""
        if pcm:
            if rec.uplink:
                self.live.start_audio(pcm, RATE, stream=rec.uplink)
            else:
                self.live.start_audio(pcm, RATE)
            self._set("hearing")
        else:
            self._set("idle")

    def _toggle_listen(self) -> None:
        self.always_listen = bool(self.listen_var.get())
        if self.always_listen and not self.live.busy and not getattr(self.live, "speaking", False):
            self.last_work = 0.0
        self._say("Listening between tasks" if self.always_listen else "Listening off",
                  accent=PINK, for_s=FLASH_S)

    def _ear_tick(self) -> None:
        """Open the always-on microphone while nothing runs, close it otherwise (#125)."""
        from .voice.ear import should_listen
        from .voice import mic

        now = time.monotonic()
        # a line still playing after its task (the talker's answer) counts as work: the
        # microphone would hear flitli's own voice (#176)
        busy = self.live.busy or bool(getattr(self.live, "speaking", False))
        if getattr(self, "annotation", None) and self.annotation.win.winfo_viewable():
            busy = True
        if not busy and self.kind == "speaking":
            self._set("idle")
        if busy or self.kind not in ("idle", "listening", "done", "error"):
            self.last_work = now
        want = should_listen(self.always_listen and not mic.muted.is_set(), busy, self.recorder is not None,
                             self.answer_rec is not None, self.entry_win is not None, self.kind,
                             now - self.last_work)
        if want and self.ear_stream is None:
            from .voice.ear import Ear

            if self.ear is None:
                self.ear = Ear(silence_s=mic.turn_silence(getattr(self.live, "cfg", None)),
                               stream_factory=getattr(self.live, "new_stream", None),
                               on_speech=lambda: mic._fire(mic.hooks.speech))

            def heard(pcm):
                stream, self.ear.completed = self.ear.completed, None
                self.events.put(("ear", pcm, stream))

            try:
                self.ear_stream = mic.EarStream(self.ear, heard)
            except Exception as exc:
                print(f"flitli: always listening is off, the microphone didn't start: {exc}", file=sys.stderr)
                self._say("Microphone unavailable", str(exc), for_s=FLASH_S)
                self.always_listen = False
                self.listen_var.set(False)
                return
        elif not want and self.ear_stream is not None:
            stream, self.ear_stream = self.ear_stream, None
            try:
                stream.close()
            except Exception:
                pass
            if self.kind == "listening" and self.recorder is None:
                self._set("idle")
            return
        if self.ear_stream is not None and self.recorder is None and self.answer_rec is None:
            hearing = self.ear.hearing
            if hearing and self.kind != "listening":
                self._set("listening")
            elif not hearing and self.kind == "listening":
                self._set("idle")

    def _ear_heard(self, pcm: bytes, stream=None) -> None:
        """A spoken task from the always-on microphone: the same as a click, then a pause."""
        from .voice import mic
        if (mic.muted.is_set() or self.live.busy or getattr(self.live, "speaking", False)
                or (getattr(self, "annotation", None) and self.annotation.win.winfo_viewable())
                or self.recorder is not None or not self.always_listen):
            if stream:
                stream.cancel()
            return  # something else started meanwhile, or flitli is speaking (#176)
        if stream:
            self.live.start_audio(pcm, RATE, by_ear=True, stream=stream)
        else:
            self.live.start_audio(pcm, RATE, by_ear=True)
        self.last_work = time.monotonic()
        self._set("hearing")

    def _listen_for_answer(self) -> bytes:
        """Called on the worker thread: record one spoken yes/no. The window
        only reads its loudness to draw the ring."""
        from .voice.mic import Recorder

        from .voice.mic import muted
        if muted.is_set():
            return b""
        rec = Recorder(max_seconds=8, wait_seconds=6)
        self.answer_rec = rec
        try:
            while not rec.finished() and self.answer_rec is rec:
                time.sleep(0.05)
        finally:
            self.answer_rec = None
            pcm = rec.stop()
        return b"" if muted.is_set() else pcm

    def _stop(self) -> None:
        if self.recorder is not None:
            self.recorder.stop()
            self.recorder = None
        self.answer_rec = None
        if self.live.busy:
            self.live.stop()
        self._clear_marks(clear_note=False)
        self._land()
        self._set("idle")

    # ------------------------------------------------------------ typing
    def _clear_marks(self, clear_note=True):
        if clear_note:
            self.note.hide()
        if self.guide:
            self.stage.canvas.delete(self.guide)
            self.guide = None
        if self.stage:
            self.stage.marks.clear()

    def _type(self) -> None:
        from .ui.notes import draggable, note_options

        if getattr(self, "annotation", None) and self.annotation.win.winfo_viewable():
            self.annotation.close()

        if self.entry_win is not None:
            self.entry_win.lift()
            return
        if self.kind == "asking" or self.recorder is not None:
            return
        editing = self.live.busy
        paused_here = editing and self.live.pause()
        win = self.entry_win = tk.Toplevel(self.root)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        dark, mint = "#151621", "#91F1D1"
        face = "Nirmala UI" if sys.platform == "win32" else "Noto Sans"
        win.configure(bg=dark, padx=10, pady=8, highlightbackground="#48495D", highlightthickness=1)
        row = tk.Frame(win, bg=dark)
        row.pack(fill="x")
        grip = tk.Label(row, text="⠿  Flitli", font=(face, 10, "bold"), bg=dark, fg=mint)
        grip.pack(side="left")
        draggable(grip, win)
        hint = tk.Label(row, text="Correct the running task" if editing else "Speak or type a task",
                        font=(face, 9), bg=dark, fg="#C6C9E0")
        hint.pack(side="left", padx=12)
        field = tk.Text(win, width=44, height=2, wrap="word", font=(face, 12), bg="#252738",
                        fg="white", insertbackground=mint, relief="flat", padx=10, pady=6, undo=True)
        field.pack(pady=7, fill="x")
        field.insert("1.0", self.draft)
        tools = tk.Frame(win, bg=dark)
        tools.pack(fill="x")

        def close(event=None, discard=False):
            self.draft = "" if discard else field.get("1.0", "end-1c")
            self.bar_position = (win.winfo_x(), win.winfo_y())
            self.entry_win = None
            win.destroy()
            if paused_here:
                self.live.resume()
            return "break"

        def submit(event=None, mode=""):
            text = field.get("1.0", "end-1c").strip()
            if not text:
                hint.configure(text={"note": "Type text to pin as a local note",
                                     "guide": "Describe what to point out"}.get(mode, "Type a task first"))
                field.focus_set()
                return "break"
            if mode:
                text = f"/{mode} {text}"
            if text == "/clear":
                self._clear_marks()
                self.diagram.hide()
            elif text.startswith("/note "):
                try:
                    self.note.update(note_options({"text": text[6:]}))
                except ValueError as exc:
                    hint.configure(text=str(exc))
                    return "break"
            elif editing:
                if not self.live.correct_text(text):
                    hint.configure(text="No active task. Minimize to keep draft.")
                    return "break"
            elif self.live.busy or self.kind == "asking":
                hint.configure(text="Wait for the current task")
                return "break"
            else:
                close(discard=True)
                self.live.start_text(text)
                self._set("thinking")
                return "break"
            return close(discard=True)

        def talk(event=None):
            if self.live.busy:
                return "break"
            close()
            if self.mute_var.get():
                self.mute_var.set(False)
                self._mute_input()
            self.listen_var.set(True)
            self._toggle_listen()
            return "break"

        def button(parent, text, fn, color=dark, fg="white"):
            tk.Button(parent, text=text, command=fn, bg=color, fg=fg, relief="flat", bd=0,
                      cursor="hand2", padx=10, pady=4, font=(face, 10, "bold")).pack(side="right")

        self.close_entry = close
        button(row, "−", close)
        button(tools, "Correct" if editing else "Send  ↵", submit, mint, dark)
        if editing:
            button(tools, "Stop", lambda: (self._stop(), close()), fg="#FFACB9")
        else:
            button(tools, "Voice", talk)
            button(tools, "Guide", lambda: submit(mode="guide"), fg=mint)
            button(tools, "Note", lambda: submit(mode="note"), fg=mint)
        tk.Checkbutton(tools, text="Mute mic", variable=self.mute_var, command=self._mute_input,
                       bg=dark, fg="#C6C9E0", selectcolor="#30324A", activebackground=dark,
                       activeforeground=mint).pack(side="left")
        field.bind("<Return>", submit)
        field.bind("<Shift-Return>", lambda e: (field.insert("insert", "\n"), "break")[1])
        field.bind("<Escape>", close)
        field.bind("<Command-d>" if sys.platform == "darwin" else "<Control-d>", talk)
        win.update_idletasks()
        x, y = self.bar_position or (max(0, (win.winfo_screenwidth()-win.winfo_reqwidth())//2), 20)
        win.geometry(f"+{x}+{y}")
        ghost(win, False, not self._show_in_recordings)
        win.deiconify()
        field.focus_force()

    # ------------------------------------------------------------ drawing
    def _set(self, kind: str) -> None:
        self.kind = kind
        self.flash_until = time.monotonic() + FLASH_S if kind in ("done", "error") else 0.0
        self._glow_for(kind)
        if self.pointer is not None:
            self.pointer.working = kind in WORKING and kind != "asking"  # still while it waits for an answer

    def _wings(self, kind: str) -> None:
        """Beat the wings: faster while working, with the voice while listening."""
        speed = {"hearing": 0.5, "thinking": 0.5, "acting": 0.6, "speaking": 0.35, "asking": 0.2, "done": 0.25}.get(kind, 0.0)
        if kind == "listening":
            rec = self.answer_rec or self.recorder or self.ear_stream
            speed = 0.15 + 0.6 * (rec.level if rec is not None else 0.0)
        if speed:
            self.frame = (self.frame + speed) % FRAMES
        elif int(self.frame) != 0:  # finish the beat, then rest with open wings
            self.frame = (self.frame + 0.5) % FRAMES
        self.canvas.itemconfigure(self.body, image=self.frames[int(self.frame)])

    def _draw(self) -> None:
        c, kind = self.canvas, self.kind
        if self.answer_rec is not None or (kind == "idle" and self.ear_stream is not None):
            kind = "listening"
        if kind == "idle" and self.frame == 0 and getattr(self, "_drawn_idle", False):
            return
        self._drawn_idle = kind == "idle" and self.frame == 0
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
            rec = self.answer_rec or self.recorder or self.ear_stream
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
                try:
                    if event[0] == "state":
                        self._on_state(event)
                    elif event[0] == "diagram":
                        if event[2]:
                            self.diagram.show(event[1], event[2])
                        else:
                            self.diagram.hide()
                    elif event[0] == "note":
                        if event[1].get("text") == "":
                            self._clear_marks()
                        else:
                            self.note.update(event[1])
                    elif event[0] == "point":
                        self._on_point(event)
                    elif event[0] == "hide_overlay":
                        self._on_hide(event[1], event[2])
                    elif event[0] == "show":
                        self._on_show(event[1])
                    elif event[0] == "ear":  # always listening: a spoken task (#125)
                        self._ear_heard(*event[1:])
                    elif event[0] == "heard" or (event[0] == "partial" and self.kind == "listening"):
                        if event[1]:
                            self._reply(event[1])
                            if self.stage is None:
                                self.caption_until = time.monotonic() + HEARD_S
                            else:
                                self.reply_until = time.monotonic() + HEARD_S
                    elif event[0] == "session":  # the live voice session's status (#48)
                        if self.stage is not None:
                            self._ui(self.caption.set_badge, event[1])
                    elif event[0] == "report":  # what the request took: in the corner, never in the reply
                        if self.stage is not None:
                            self._stage_on()
                            self._ui(self.caption.show_cost, event[1])
                            self.cost_until = time.monotonic() + COST_S
                    elif event[0] == "run":  # running, paused or stopping (#42)
                        self.run_state = event[1]
                        self._update_pill()
                    elif event[0] == "progress":  # Step 3 of 6 (#42)
                        self.step, self.total = event[1], event[2]
                        self._update_pill()
                    elif event[0] == "task":  # a task's state when several run (#131): task 2 waiting
                        if self.stage is not None:
                            self._ui(self.caption.set_badge, f"Task {event[1]}: {event[2]}")
                except Exception as exc:
                    print(f"flitli: event error: {exc}", file=sys.stderr)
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
        if self.always_listen or self.ear_stream is not None:
            try:
                self._ear_tick()
            except Exception as exc:
                print(f"flitli: always listening: {exc}", file=sys.stderr)
        down = shortcut_down()
        if down and not self.shortcut_was_down:
            self._toggle_session()
        self.shortcut_was_down = down
        esc = key_down(0x1B)  # Esc twice in any app stops a running task, like Skydive
        if esc and not self.esc_was_down and (self.live.busy or self.recorder is not None):
            self._on_escape()
        self.esc_was_down = esc
        self._reply_tick(time.monotonic())
        if self.caption_until and time.monotonic() > self.caption_until:
            self.caption_until = 0.0
            self.docked = False
            if self.compact:
                self.compact.hide()
            elif self.caption:
                self._ui(self.caption.hide)
        if self.kind in WORKING and self.live.busy and time.monotonic() - self.last_park > PARK_EVERY_S:
            self._park()
        self._quiet()
        if self.flash_until and time.monotonic() > self.flash_until:
            self._set("idle")
        self._draw()
        self.root.after(TICK_MS, self._tick)

    def run(self) -> None:
        from .voice.mic import muted

        try:
            self.root.mainloop()
        finally:
            if self.recorder:
                self.recorder.stop()
            if self.ear_stream:
                self.ear_stream.close()
            muted.clear()


def run(live_factory) -> int:  # pragma: no cover - a window
    Overlay(live_factory).run()
    return 0
