"""Caption: a rounded pill on the stage canvas that says what the agent is doing."""

from __future__ import annotations

import sys
import time

from .glow import blend

DARK = "#141521"
CREAM = "#C6C9E0"
WHITE = "#ffffff"
FADE_S = 0.18
TITLE_MAX, DETAIL_MAX = 60, 80
PAD_X, PAD_Y, DOT_R, RADIUS = 17, 11, 4, 15
SLIDE_PX = 8


def truncate(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def with_badge(detail: str, badge: str) -> str:
    """The caption's detail line with the small live-voice status after it."""
    detail, badge = (detail or "").strip(), (badge or "").strip()
    if not badge:
        return detail
    if not detail:
        return f"● {badge}"
    return f"{detail}  ·  ● {badge}"


def format_step_list(steps: list[str], max_lines: int = 4) -> str:
    """Compact multi-line step list for the caption pill in dry-run mode."""
    if not steps:
        return ""
    shown = [truncate(s, DETAIL_MAX) for s in steps[-max_lines:]]
    if len(steps) > max_lines:
        shown.insert(0, f"… ({len(steps) - max_lines} earlier)")
    return "\n".join(shown)


def pill_box(x: float, y: float, w: float, h: float, stage_w: float, stage_h: float,
             dx: float = 22, dy: float = 26, area: tuple[float, float, float, float] | None = None) -> tuple[float, float]:
    """Top-left of a w*h pill for a pointer at (x, y): right/below by default,
    flipped left/up if it would leave the area, then clamped inside it. The
    area is (left, top, width, height) on the canvas, usually the monitor
    under the pointer, so the pill never straddles two screens; the whole
    stage when not given."""
    al, at, aw, ah = area if area is not None else (0, 0, stage_w, stage_h)
    left = x + dx
    if left + w > al + aw:
        left = x - dx - w
    top = y + dy
    if top + h > at + ah:
        top = y - dy - h
    left = max(al, min(left, al + aw - w))
    top = max(at, min(top, at + ah - h))
    return left, top


def dock_spot(stage, w: float, point: tuple[float, float] | None = None, margin: float = 28) -> tuple[float, float]:
    """Canvas top-left of a w-wide pill docked at the top centre of the
    monitor holding `point` (desktop pixels), or of the main monitor."""
    from ..screen.monitors import stage_area

    left, top, mw, _ = stage_area(stage, *(point or (None, None)))
    return left - stage.left + (mw - w) / 2, top - stage.top + margin


def _canvas_area(stage, x: float, y: float) -> tuple[float, float, float, float]:
    from ..screen.monitors import stage_area

    left, top, w, h = stage_area(stage, x, y)
    return left - stage.left, top - stage.top, w, h


def round_points(left: float, t: float, r: float, b: float, rad: float) -> list[float]:
    return [left + rad, t, r - rad, t, r, t, r, t + rad, r, b - rad, r, b,
            r - rad, b, left + rad, b, left, b, left, b - rad, left, t + rad, left, t]


class Caption:  # pragma: no cover - drawn on a canvas
    def __init__(self, stage) -> None:
        self.stage = stage
        c = stage.canvas
        self.font_t = ("Nirmala UI", 10, "bold") if sys.platform == "win32" else ("Noto Sans", 10, "bold")
        self.font_d = ("Nirmala UI", 9) if sys.platform == "win32" else ("Noto Sans", 9)
        self.shown = False
        self.accent = "#ffb62b"
        self.pos = (0.0, 0.0)  # canvas coords of the pill's top-left
        self.size = (0.0, 0.0)
        self.started = 0.0
        self.pending_fade = False
        self.docked = False
        self.last_point: tuple[float, float] | None = None
        self.badge = ""  # the live voice session's status, shown after the detail (#48)
        self.bg = c.create_polygon(0, 0, 0, 0, 0, 0, smooth=True, fill=DARK, outline="", width=1, state="hidden")
        self.dot = c.create_oval(0, 0, 0, 0, fill=self.accent, outline="", state="hidden")
        self.title = c.create_text(0, 0, anchor="nw", text="", fill=WHITE, font=self.font_t, state="hidden")
        self.detail = c.create_text(0, 0, anchor="nw", text="", fill=CREAM, font=self.font_d, state="hidden")
        self.items = (self.bg, self.dot, self.title, self.detail)
        # Outline the text so the reply needs no panel behind it.
        self.subtitle = tuple(c.create_text(0, 0, anchor="n", justify="center", state="hidden",
                                            font=(self.font_t[0], 15, "bold"), fill=color)
                              for color in (DARK, DARK, DARK, DARK, WHITE))

        self.replying = ""  # the reply on screen: only another reply or hide_reply takes it away
        self.reply_at = 0.0
        self.cost = c.create_text(0, 0, anchor="se", text="", fill=CREAM, font=self.font_d, state="hidden")

    def reply(self, text: str) -> None:
        """The person's words or Flitli's answer, large at the top. It stays,
        whole, while steps come and go in the pill under it."""
        if text == self.replying:
            return
        grows = bool(self.replying) and text.startswith(self.replying)  # more of the same line: no new fade
        self.replying = text
        self.reply_at = 0.0 if grows else time.monotonic()
        c = self.stage.canvas
        width = min(780, max(100, self.stage.width - 60))
        left, top = dock_spot(self.stage, width, self.last_point)
        offsets = ((-1, 0), (1, 0), (0, -1), (0, 1), (0, 0))
        for item, (dx, dy) in zip(self.subtitle, offsets):
            c.itemconfigure(item, text=text, width=width, state="normal")
            c.coords(item, left + width / 2 + dx, top + dy)
            c.tag_raise(item)
        self._fade_reply(time.monotonic())
        if self.shown and self.docked:
            self.dock_top()

    def _fade_reply(self, now: float) -> None:
        k = min(1.0, (now - self.reply_at) / FADE_S) if self.reply_at else 1.0
        key = self.stage.KEY
        for item, color in zip(self.subtitle, (DARK, DARK, DARK, DARK, WHITE)):
            self.stage.canvas.itemconfigure(item, fill=blend(key, color, max(0.15, k)))
        if k >= 1.0:
            self.reply_at = 0.0

    def hide_reply(self) -> None:
        self.replying, self.reply_at = "", 0.0
        for item in self.subtitle:
            self.stage.canvas.itemconfigure(item, state="hidden")
        if self.shown and self.docked:
            self.dock_top()

    def show_cost(self, text: str) -> None:
        """What the request took, small in the bottom corner, away from the reply; "" hides it."""
        c = self.stage.canvas
        if text:
            from ..screen.monitors import stage_area

            left, top, w, h = stage_area(self.stage, *(self.last_point or (None, None)))
            c.coords(self.cost, left - self.stage.left + w - 24, top - self.stage.top + h - 64)
        c.itemconfigure(self.cost, text=text, state="normal" if text else "hidden")

    def say(self, title: str, detail: str = "", accent: str = "#ffb62b", *, keep_newlines: bool = False) -> None:
        c = self.stage.canvas
        self.hide()
        self.accent = accent
        # shown before it is measured: Tk has no bbox for a hidden item
        c.itemconfigure(self.title, text=truncate(title, TITLE_MAX), state="normal")
        detail_text = detail if keep_newlines else truncate(detail, DETAIL_MAX)
        if not keep_newlines:
            detail_text = with_badge(detail_text, self.badge)
        detail = detail_text
        c.itemconfigure(self.detail, text=detail_text, state="normal" if detail_text else "hidden")
        c.itemconfigure(self.dot, fill=accent)
        tb = c.bbox(self.title)
        w = tb[2] - tb[0]
        h = tb[3] - tb[1]
        if detail:
            db = c.bbox(self.detail)
            w = max(w, db[2] - db[0])
            h += db[3] - db[1] + 2
        self.size = (PAD_X + DOT_R * 2 + 8 + w + PAD_X, h + 2 * PAD_Y)
        self.shown = True
        self.pending_fade = True
        for i in self.items:
            if i != self.detail or detail:
                c.itemconfigure(i, state="normal")
        self._place(*self.pos, anim=0.0)
        if self.docked:
            self.dock_top()
        elif self.last_point:
            self.follow(*self.last_point)

    def set_badge(self, text: str) -> None:
        """Show (or with "" hide) the live voice session's status; drawn with the next caption."""
        self.badge = text or ""

    def show_plan(self, steps: list[str], accent: str = "#ffb62b") -> None:
        """Display the dry-run step list inside the caption pill."""
        self.say(f"Dry run ({len(steps)} step{'s' if len(steps) != 1 else ''})",
                 format_step_list(steps), accent=accent, keep_newlines=True)
        self.dock_top()

    def show_privacy(self, note: str, accent: str = "#2fb344") -> None:
        """Tell the user briefly when a screenshot was hidden or redacted."""
        self.say(note, accent=accent)

    def follow(self, x: float, y: float) -> None:
        if not self.shown:
            return
        self.docked = False
        self.last_point = (x, y)
        cx, cy = self.stage.to_canvas(x, y)
        left, t = pill_box(cx, cy, self.size[0], self.size[1], self.stage.width, self.stage.height,
                           area=_canvas_area(self.stage, x, y))
        self._place(left, t)

    def dock_top(self) -> None:
        self.docked = True
        if not self.shown:
            return
        left, top = dock_spot(self.stage, self.size[0], self.last_point)
        if self.replying:  # under the reply, never over it
            box = self.stage.canvas.bbox(self.subtitle[-1])
            top = box[3] + 10 if box else top
        self._place(left, top)

    def hide(self) -> None:
        self.shown = False
        for i in self.items:
            self.stage.canvas.itemconfigure(i, state="hidden")

    def tick(self, now: float) -> None:
        if self.reply_at:
            self._fade_reply(now)
        if not self.shown:
            return
        if self.pending_fade:
            self.pending_fade = False
            self.started = now
        k = min(1.0, (now - self.started) / FADE_S)
        self._place(*self.pos, anim=k)

    def _place(self, left: float, t: float, anim: float = 1.0) -> None:
        self.pos = (left, t)
        if not self.shown:
            return
        c = self.stage.canvas
        w, h = self.size
        t += (1.0 - anim) * SLIDE_PX
        c.coords(self.bg, *round_points(left, t, left + w, t + h, RADIUS))
        # fade by blending toward the transparent key colour
        a = max(0.0, min(1.0, anim))
        key = self.stage.KEY
        c.itemconfigure(self.bg, fill=blend(key, DARK, a), outline=blend(key, self.accent, a))
        c.itemconfigure(self.dot, fill=blend(key, self.accent, a))
        c.itemconfigure(self.title, fill=blend(key, WHITE, a))
        c.itemconfigure(self.detail, fill=blend(key, CREAM, a))
        cy = t + h / 2
        x0 = left + PAD_X
        c.coords(self.dot, x0, cy - DOT_R, x0 + DOT_R * 2, cy + DOT_R)
        tx = x0 + DOT_R * 2 + 8
        c.coords(self.title, tx, t + PAD_Y)
        tb = c.bbox(self.title)
        c.coords(self.detail, tx, (tb[3] if tb else t + PAD_Y + 14) + 2)
        c.tag_raise(self.bg)
        for i in (self.dot, self.title, self.detail):
            c.tag_raise(i)
