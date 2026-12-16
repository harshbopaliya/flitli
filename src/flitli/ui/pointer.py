"""The agent pointer: an orange arrow that glides to each spot, clicks, types,
with Flitli's butterfly riding along and a short sparkle trail.

Everything is drawn on the shared transparent Stage canvas. All methods run on
Tk's thread; `tick(now)` (now = time.monotonic()) advances every animation and
only reconfigures existing canvas items.
"""

from __future__ import annotations

import math
import time

from . import effects as fx

ORANGE = "#f07c00"
PINK = "#ef5c8f"
AMBER = "#ffb62b"
SHADOW = "#1a0610"
WHITE = "#ffffff"
CHIP_BG = "#3a0620"
CHIP_EDGE = "#ef5c8f"
FONT = ("Segoe UI", 10)
FONT_KEY = ("Segoe UI", 10, "bold")

ARROW_H = 22.0
SHADOW_OFF = 2
BUTTERFLY_DX, BUTTERFLY_DY = -26, -26
RIPPLE_MS = 380
DOUBLE_GAP = 0.12
SQUASH_S = 0.09
SQUASH_SCALE = 0.85
KEY_S = 0.9
SCROLL_S = 0.5
LAND_S = 0.25
TYPE_HOLD_S = 1.2
TYPE_FADE_S = 0.3
TRAIL_POOL = 18
RIPPLE_POOL = 3
CHAR_W = 7
MAX_SHOWN = 40

# classic mouse arrow, tip at (0, 0), y down; max y is 21 so scale 1.0 is ~22px with the outline
_ARROW = (
    (0.0, 0.0), (0.0, 17.0), (4.2, 13.2), (7.2, 20.5), (10.0, 19.3),
    (7.0, 12.2), (12.5, 12.2),
)


# ---------------------------------------------------------------- pure helpers
def arrow_points(x: float, y: float, scale: float = 1.0) -> list[float]:
    """Flat [x0, y0, x1, y1, ...] of the arrow polygon, tip at (x, y)."""
    k = scale * ARROW_H / 21.0
    out: list[float] = []
    for px, py in _ARROW:
        out += [x + px * k, y + py * k]
    return out


def text_width(text: str) -> int:
    """Rough pixel width of text in the small UI font (no Tk needed)."""
    return len(text) * CHAR_W


def keycap_size(keys: str) -> tuple[int, int]:
    """(width, height) of the keycap chip for e.g. 'Ctrl + S'."""
    return text_width(keys) + 22, 26


def bubble_size(text: str) -> tuple[int, int]:
    """(width, height) of the keystroke bubble for text (shown tail only)."""
    shown = text[-MAX_SHOWN:]
    return max(36, text_width(shown) + 22), 26


def rounded_rect_points(x0: float, y0: float, x1: float, y1: float, r: float = 7) -> list[float]:
    """Polygon (use with smooth=True) approximating a rounded rectangle."""
    r = min(r, (x1 - x0) / 2, (y1 - y0) / 2)
    return [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1,
            x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]


def chevron_points(cx: float, cy: float, up: bool, size: float = 7) -> list[float]:
    """A small V (down) or inverted V (up) centred on (cx, cy)."""
    d = -size / 2 if up else size / 2
    return [cx - size, cy - d, cx, cy + d, cx + size, cy - d]


# ---------------------------------------------------------------- the pointer
class AgentPointer:
    def __init__(self, stage, wing_frames: list) -> None:
        self.stage = stage
        self.frames = wing_frames
        self._built = False
        self._pos: tuple[float, float] | None = None  # screen px
        self._flight: tuple | None = None  # (start, end, t0, ms, done)
        self._lead = (0.0, 0.0)
        self._flying = False
        self._ripples: list[tuple[float, float, float, str]] = []  # (t0, x, y, colour)
        self._typing: dict | None = None
        self._pending_type: tuple[str, ] | None = None
        self._chip: tuple[str, float] | None = None
        self._scroll: tuple[float, float, int, float] | None = None
        self._land_t0: float | None = None
        self._state: dict = {}  # item -> last state, to skip no-op config calls
        self._last_fade = -1.0
        self._last_frame = -1

    # ------------------------------------------------------------ properties
    @property
    def position(self) -> tuple[float, float] | None:
        return self._pos

    @property
    def busy(self) -> bool:
        return bool(self._flight or self._ripples or self._typing or self._pending_type
                    or self._chip or self._scroll or self._land_t0 is not None)

    # ------------------------------------------------------------ building
    def _build(self) -> None:
        if self._built:
            return
        c = self.stage.canvas
        self.c = c
        self._trail = fx.Trail()
        self._trail_items = [c.create_oval(0, 0, 0, 0, outline="", state="hidden") for _ in range(TRAIL_POOL)]
        self._ring_items = [c.create_oval(0, 0, 0, 0, fill="", width=3, state="hidden") for _ in range(RIPPLE_POOL)]
        self._chev_items = [c.create_line(0, 0, 0, 0, 0, 0, width=3, capstyle="round", joinstyle="round",
                                          state="hidden") for _ in range(2)]
        self._shadow = c.create_polygon(arrow_points(0, 0), fill=SHADOW, outline=SHADOW, width=2,
                                        joinstyle="round", state="hidden")
        self._arrow = c.create_polygon(arrow_points(0, 0), fill=ORANGE, outline=WHITE, width=2,
                                       joinstyle="round", state="hidden")
        self._fly = c.create_image(0, 0, image=self.frames[0], state="hidden")
        self._chip_bg = c.create_polygon(rounded_rect_points(0, 0, 10, 10), smooth=True, fill=CHIP_BG,
                                         outline=CHIP_EDGE, width=2, state="hidden")
        self._chip_tx = c.create_text(0, 0, text="", fill=WHITE, font=FONT_KEY, state="hidden")
        self._bub_bg = c.create_polygon(rounded_rect_points(0, 0, 10, 10), smooth=True, fill=CHIP_BG,
                                        outline=CHIP_EDGE, width=2, state="hidden")
        self._bub_tx = c.create_text(0, 0, text="", fill=WHITE, font=FONT, anchor="w", state="hidden")
        self._built = True

    def _show(self, item, shown: bool) -> None:
        st = "normal" if shown else "hidden"
        if self._state.get(item) != st:
            self._state[item] = st
            self.c.itemconfigure(item, state=st)

    def _ensure_stage(self) -> None:
        self._build()
        if not self.stage.visible:
            self.stage.show()

    # ------------------------------------------------------------ actions
    def fly_to(self, x: float, y: float, why: str = "", done=None) -> None:
        self._ensure_stage()
        self._land_t0 = None
        if self._pos is None:
            start = (self.stage.left + self.stage.width - 40.0, self.stage.top + self.stage.height - 40.0)
            self._pos = start
            self._trail.clear()
        start = self._pos
        end = (float(x), float(y))
        if self._flight is not None and self._flight[4] is not None:
            self._flight[4].set()  # superseded flight: don't leave a waiter hanging
        self._flight = (start, end, time.monotonic(), max(1, fx.flight_ms(start, end)), done)

    def click(self, x: float, y: float, button: str = "left", times: int = 1) -> None:
        self._ensure_stage()
        now = time.monotonic()
        colour = PINK if button == "right" else ORANGE
        for i in range(max(1, min(times, RIPPLE_POOL))):
            self._ripples.append((now + i * DOUBLE_GAP, float(x), float(y), colour))

    def typing(self, text: str, at=None) -> None:
        self._ensure_stage()
        if at is not None:
            self._pending_type = (text,)
            self.fly_to(at[0], at[1])
        else:
            self._start_typing(text, time.monotonic())

    def _start_typing(self, text: str, now: float) -> None:
        self._typing = {"text": text, "t0": now, "n": 0, "jit_until": 0.0, "jit": (0, 0), "full_at": None}

    def key(self, keys: str) -> None:
        self._ensure_stage()
        self._chip = (keys, time.monotonic() + KEY_S)

    def scroll(self, x: float, y: float, amount: int) -> None:
        self._ensure_stage()
        self._scroll = (float(x), float(y), 1 if amount > 0 else -1, time.monotonic())  # amount > 0 scrolls up

    def land(self) -> None:
        if not self._built or self._pos is None and not self.busy:
            return
        if self._flight is not None and self._flight[4] is not None:
            self._flight[4].set()
        self._flight = None
        self._pending_type = None
        if self._land_t0 is None:
            self._land_t0 = time.monotonic()

    def _finish_land(self) -> None:
        for item in (self._trail_items + self._ring_items + self._chev_items +
                     [self._shadow, self._arrow, self._fly, self._chip_bg, self._chip_tx,
                      self._bub_bg, self._bub_tx]):
            self._show(item, False)
        self._trail.clear()
        self._pos = None
        self._flight = self._typing = self._chip = self._scroll = None
        self._ripples = []
        self._land_t0 = None
        self._last_fade = -1.0
        self._recolor(0.0)
        self.stage.hide()

    # ------------------------------------------------------------ drawing
    def _recolor(self, fade: float) -> None:
        if abs(fade - self._last_fade) < 0.01:
            return
        self._last_fade = fade
        key = self.stage.KEY
        c = self.c
        c.itemconfigure(self._arrow, fill=fx.blend(ORANGE, key, fade), outline=fx.blend(WHITE, key, fade))
        c.itemconfigure(self._shadow, fill=fx.blend(SHADOW, key, fade), outline=fx.blend(SHADOW, key, fade))

    def tick(self, now: float) -> None:
        if not self._built or self._pos is None:
            return
        c, to_c = self.c, self.stage.to_canvas

        fade = 0.0
        if self._land_t0 is not None:
            fade = min(1.0, (now - self._land_t0) / LAND_S)
            if fade >= 1.0:
                self._finish_land()
                return

        # --- flight
        flying = False
        if self._flight is not None:
            start, end, t0, ms, done = self._flight
            t = min(1.0, (now - t0) * 1000.0 / ms)
            self._pos = fx.flight_point(start, end, t)  # flight_point eases t itself
            self._trail.add(self._pos[0], self._pos[1], now)
            flying = t < 1.0
            if flying:
                h = math.radians(fx.heading(start, end, t))
                target = (4.0 * math.cos(h), 4.0 * math.sin(h))
            else:
                target = (0.0, 0.0)
                self._flight = None
                self._pos = end
                if done is not None:
                    done.set()
                if self._pending_type is not None:
                    self._start_typing(self._pending_type[0], now)
                    self._pending_type = None
            self._lead = (self._lead[0] + (target[0] - self._lead[0]) * 0.3,
                          self._lead[1] + (target[1] - self._lead[1]) * 0.3)
        else:
            self._lead = (self._lead[0] * 0.7, self._lead[1] * 0.7)
        self._flying = flying
        px, py = self._pos

        # --- typing jitter and squash
        jx = jy = 0
        ty = self._typing
        if ty is not None:
            shown = fx.typing_reveal(ty["text"], now - ty["t0"])
            if len(shown) != ty["n"]:
                ty["n"] = len(shown)
                ty["jit_until"] = now + 0.04
                ty["jit"] = (1 if ty["n"] % 2 else -1, 1 if ty["n"] % 3 == 0 else 0)
            if now < ty["jit_until"]:
                jx, jy = ty["jit"]
        squash = any(r[0] <= now < r[0] + SQUASH_S for r in self._ripples)
        scale = SQUASH_SCALE if squash else 1.0
        ax, ay = to_c(px + jx, py + jy)
        pts = arrow_points(ax, ay, scale)
        c.coords(self._arrow, *pts)
        c.coords(self._shadow, *arrow_points(ax + SHADOW_OFF, ay + SHADOW_OFF, scale))
        self._show(self._arrow, True)
        self._show(self._shadow, True)
        self._recolor(fade)

        # --- butterfly
        speed = 2.6 if flying else 1.0
        frame = fx.wing_frame(now * speed, len(self.frames)) % len(self.frames)
        if frame != self._last_frame:
            self._last_frame = frame
            c.itemconfigure(self._fly, image=self.frames[frame])
        bob = 0.0 if flying else fx.bob(now)
        c.coords(self._fly, ax + BUTTERFLY_DX + self._lead[0], ay + BUTTERFLY_DY + self._lead[1] + bob)
        self._show(self._fly, fade < 0.5)

        # --- trail
        pts_t = self._trail.points(now)
        for i, item in enumerate(self._trail_items):
            if i < len(pts_t):
                tx, ty_, f = pts_t[i]
                tcx, tcy = to_c(tx, ty_)
                r = 2 + 2 * f
                c.coords(item, tcx - r, tcy - r, tcx + r, tcy + r)
                c.itemconfigure(item, fill=fx.blend(PINK, AMBER, f))
                self._show(item, fade < 0.5)
            else:
                self._show(item, False)

        # --- ripples
        key = self.stage.KEY
        live = []
        for r0, rx, ry, colour in self._ripples:
            if now - r0 < RIPPLE_MS / 1000.0:
                live.append((r0, rx, ry, colour))
        self._ripples = live
        active = [r for r in live if now >= r[0]]
        for i, item in enumerate(self._ring_items):
            if i < len(active):
                r0, rx, ry, colour = active[i]
                radius, alpha = fx.ripple((now - r0) * 1000.0 / RIPPLE_MS)
                rcx, rcy = to_c(rx, ry)
                c.coords(item, rcx - radius, rcy - radius, rcx + radius, rcy + radius)
                c.itemconfigure(item, outline=fx.blend(colour, key, 1.0 - alpha))
                self._show(item, True)
            else:
                self._show(item, False)

        # --- keystroke bubble
        bubble_on = False
        if ty is not None:
            full = ty["n"] >= len(ty["text"])
            if full and ty["full_at"] is None:
                ty["full_at"] = now
            k = 0.0
            if ty["full_at"] is not None:
                k = max(0.0, (now - ty["full_at"] - TYPE_HOLD_S) / TYPE_FADE_S)
            if k >= 1.0:
                self._typing = None
            else:
                caret = "" if full else ("▏" if int(now * 2.5) % 2 == 0 else " ")
                shown = fx.typing_reveal(ty["text"], now - ty["t0"])[-MAX_SHOWN:]
                w, h = bubble_size(shown + caret if caret else shown)
                bx, by = ax + 16, ay + 24
                c.coords(self._bub_bg, *rounded_rect_points(bx, by, bx + w, by + h))
                c.coords(self._bub_tx, bx + 11, by + h / 2)
                c.itemconfigure(self._bub_tx, text=shown + caret, fill=fx.blend(WHITE, key, max(k, fade)))
                c.itemconfigure(self._bub_bg, fill=fx.blend(CHIP_BG, key, max(k, fade)),
                                outline=fx.blend(CHIP_EDGE, key, max(k, fade)))
                bubble_on = True
        self._show(self._bub_bg, bubble_on)
        self._show(self._bub_tx, bubble_on)

        # --- keycap chip
        chip_on = False
        if self._chip is not None:
            keys, until = self._chip
            if now >= until:
                self._chip = None
            else:
                w, h = keycap_size(keys)
                bx, by = ax + 16, ay - 18 - h
                c.coords(self._chip_bg, *rounded_rect_points(bx, by, bx + w, by + h))
                c.coords(self._chip_tx, bx + w / 2, by + h / 2)
                c.itemconfigure(self._chip_tx, text=keys, fill=fx.blend(WHITE, key, fade))
                chip_on = True
        self._show(self._chip_bg, chip_on)
        self._show(self._chip_tx, chip_on)

        # --- scroll chevrons
        chev_on = False
        if self._scroll is not None:
            sx, sy, direction, s0 = self._scroll
            t = (now - s0) / SCROLL_S
            if t >= 1.0:
                self._scroll = None
            else:
                scx, scy = to_c(sx, sy)
                up = direction > 0
                sign = -1 if up else 1
                for i, item in enumerate(self._chev_items):
                    off = sign * (i * 9 + t * 12 - 6)
                    f = (1 - t) * (1.0 if i == 0 else 0.6)
                    c.coords(item, *chevron_points(scx, scy + off, up))
                    c.itemconfigure(item, fill=fx.blend(AMBER, key, 1.0 - f))
                chev_on = True
        for item in self._chev_items:
            self._show(item, chev_on)
