"""EdgeGlow: a soft breathing border around the screen while the agent is in control."""

from __future__ import annotations

import math

DARK = "#1a0610"
MODES = {  # mode -> (colour, pulse period in seconds)
    "working": ("#ffb62b", 1.6),
    "asking": ("#f07c00", 0.8),
    "listening": ("#ef5c8f", 1.6),
}
# (line width, inset, blend toward dark) outermost first
LAYERS = ((3, 1, 0.55), (4, 4, 0.7), (6, 8, 0.85))


def _rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def blend(a: str, b: str, t: float) -> str:
    """Hex colour t of the way from a to b (t clamped to 0..1)."""
    t = max(0.0, min(1.0, t))
    ca, cb = _rgb(a), _rgb(b)
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(ca, cb))


def pulse_level(now: float, period: float) -> float:
    """Breathing value 0..1 (sine)."""
    return 0.5 + 0.5 * math.sin(2 * math.pi * now / period)


class EdgeGlow:  # pragma: no cover - drawn on a canvas
    def __init__(self, stage) -> None:
        self.stage = stage
        self.mode = "off"
        c = stage.canvas
        w, h = stage.width, stage.height
        self.ids = []
        for width, inset, _ in LAYERS:
            self.ids.append(c.create_rectangle(inset, inset, w - inset, h - inset,
                                               outline=DARK, width=width, state="hidden"))

    def set_mode(self, mode: str) -> None:
        self.mode = mode if mode in MODES else "off"
        state = "hidden" if self.mode == "off" else "normal"
        for i in self.ids:
            self.stage.canvas.itemconfigure(i, state=state)
        if self.mode != "off":
            self.tick(0.0)

    def tick(self, now: float) -> None:
        if self.mode == "off":
            return
        colour, period = MODES[self.mode]
        level = pulse_level(now, period)
        for i, (_, _, soft) in zip(self.ids, LAYERS):
            # brighter toward the pulse peak; outer layers stay softer
            t = soft - 0.45 * level
            self.stage.canvas.itemconfigure(i, outline=blend(colour, DARK, t))
