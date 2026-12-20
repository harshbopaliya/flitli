"""Pure animation math for the on-screen agent pointer (no tkinter)."""

from __future__ import annotations

import math

Point = tuple[float, float]


def ease_in_out(t: float) -> float:
    """Smoothstep easing, clamped to [0, 1]."""
    t = min(1.0, max(0.0, t))
    return t * t * (3.0 - 2.0 * t)


def _control(start: Point, end: Point, lift: float | None) -> Point:
    dx, dy = end[0] - start[0], end[1] - start[1]
    dist = math.hypot(dx, dy)
    if dist == 0:
        return start
    if lift is None:
        lift = min(140.0, 0.22 * dist)
    nx, ny = dy / dist, -dx / dist
    if ny > 0 or (ny == 0 and nx < 0):
        nx, ny = -nx, -ny
    return ((start[0] + end[0]) / 2 + nx * lift, (start[1] + end[1]) / 2 + ny * lift)


def flight_point(start: Point, end: Point, t: float, lift: float | None = None) -> Point:
    """Position on a gentle arc from start to end at progress t."""
    if t <= 0:
        return (float(start[0]), float(start[1]))
    if t >= 1:
        return (float(end[0]), float(end[1]))
    u = ease_in_out(t)
    cx, cy = _control(start, end, lift)
    a, b, c = (1 - u) ** 2, 2 * (1 - u) * u, u * u
    return (a * start[0] + b * cx + c * end[0], a * start[1] + b * cy + c * end[1])


def heading(start: Point, end: Point, t: float) -> float:
    """Direction of travel in degrees (0 right, 90 down) at progress t."""
    if start == end:
        return 0.0
    u = min(1.0, max(0.0, ease_in_out(t)))
    cx, cy = _control(start, end, None)
    dx = 2 * (1 - u) * (cx - start[0]) + 2 * u * (end[0] - cx)
    dy = 2 * (1 - u) * (cy - start[1]) + 2 * u * (end[1] - cy)
    if dx == 0 and dy == 0:
        return 0.0
    return math.degrees(math.atan2(dy, dx))


FLIGHT_SCALE = 1.0  # the speed setting's pointer pace (config.Speed.flight), set when flitli live starts


def flight_ms(start: Point, end: Point, base: int = 260, per_px: float = 0.35, most: int = 700,
              scale: float | None = None) -> int:
    """Flight duration in milliseconds, growing with distance, times the speed's pace."""
    dist = math.hypot(end[0] - start[0], end[1] - start[1])
    return int(min(most, base + per_px * dist) * (FLIGHT_SCALE if scale is None else scale))


def bob(now: float, amplitude: float = 3.0, period: float = 1.1) -> float:
    """Vertical hover offset for a resting butterfly."""
    return amplitude * math.sin(2 * math.pi * now / period)


def wing_frame(now: float, frames: int = 8, beats_per_s: float = 9.0) -> int:
    """Wing-beat frame index to show at time now."""
    return int(now * beats_per_s * frames) % frames


class Trail:
    """Fading sparkle trail behind the flying butterfly."""

    def __init__(self, life: float = 0.45, most: int = 18) -> None:
        self.life = life
        self.most = most
        self._pts: list[tuple[float, float, float]] = []

    def add(self, x: float, y: float, now: float) -> None:
        """Record a point unless it is within 4 px of the last one."""
        if self._pts and math.hypot(x - self._pts[-1][0], y - self._pts[-1][1]) < 4:
            return
        self._pts.append((x, y, now))
        del self._pts[: -self.most]

    def points(self, now: float) -> list[tuple[float, float, float]]:
        """Live points as (x, y, fade), fade 1.0 new down to 0.0 at life."""
        self._pts = [p for p in self._pts if now - p[2] < self.life]
        return [(x, y, 1.0 - (now - t0) / self.life) for x, y, t0 in self._pts]

    def clear(self) -> None:
        self._pts.clear()


def ripple(t: float) -> tuple[float, float]:
    """Click ripple (radius, alpha) at progress t."""
    t = min(1.0, max(0.0, t))
    eased = 1 - (1 - t) ** 3
    return (6 + 22 * eased, 1.0 - t)


def blend(hex_a: str, hex_b: str, k: float) -> str:
    """Mix two #rrggbb colours; k=0 gives a, k=1 gives b."""
    k = min(1.0, max(0.0, k))
    a = [int(hex_a[i : i + 2], 16) for i in (1, 3, 5)]
    b = [int(hex_b[i : i + 2], 16) for i in (1, 3, 5)]
    r, g, bl = (round(x + (y - x) * k) for x, y in zip(a, b))
    return f"#{r:02x}{g:02x}{bl:02x}"


def glow_alpha(now: float, period: float = 1.6, low: float = 0.35, high: float = 1.0) -> float:
    """Breathing pulse between low and high."""
    mid, half = (low + high) / 2, (high - low) / 2
    return mid + half * math.sin(2 * math.pi * now / period)


def typing_reveal(text: str, elapsed: float, cps: float = 40.0) -> str:
    """Prefix of text revealed after elapsed seconds."""
    return text[: max(0, int(elapsed * cps))]


# ---------------------------------------------------------------- gems
# Colours of the sparkle trail, click bursts and working sparkles: the
# butterfly's own, starting with the pink it shares with the arrow.
GEM_COLORS = ("#ef5c8f", "#ffb62b", "#f9b9cb", "#b80f49", "#ffe09a", "#f07c00")


def gem_color(i: int) -> str:
    """The jewel colour for the i-th gem (cycles through GEM_COLORS)."""
    return GEM_COLORS[i % len(GEM_COLORS)]


def gem_points(cx: float, cy: float, r: float, spin: float = 0.0) -> list[float]:
    """A cut-gem diamond (4 points, taller than wide) centred on (cx, cy),
    turned by `spin` radians. Flat [x0, y0, ...] for a canvas polygon."""
    out: list[float] = []
    for k, rr in enumerate((r * 1.35, r * 0.85, r * 1.35, r * 0.85)):
        a = spin + k * math.pi / 2 - math.pi / 2
        out += [cx + rr * math.cos(a), cy + rr * math.sin(a)]
    return out


def twinkle(now: float, i: int, period: float = 0.5) -> float:
    """0.55..1.0 shimmer for gem i, out of step with its neighbours."""
    return 0.775 + 0.225 * math.sin(2 * math.pi * now / period + i * 1.7)


def burst(t: float, n: int = 6, reach: float = 26.0) -> list[tuple[float, float, float]]:
    """Gems thrown out from a click at progress t (0..1): (dx, dy, size), size
    shrinking to 0 as they fly out."""
    t = min(1.0, max(0.0, t))
    eased = 1 - (1 - t) ** 2
    size = 4.5 * (1.0 - t)
    return [(reach * eased * math.cos(2 * math.pi * k / n - math.pi / 2),
             reach * eased * math.sin(2 * math.pi * k / n - math.pi / 2), size) for k in range(n)]


def star_points(cx: float, cy: float, r: float, spin: float = 0.0) -> list[float]:
    """A four-pointed sparkle centred on (cx, cy), as a flat point list."""
    out: list[float] = []
    for k in range(8):
        rr = r if k % 2 == 0 else r * 0.3
        a = spin + k * math.pi / 4 - math.pi / 2
        out += [cx + rr * math.cos(a), cy + rr * math.sin(a)]
    return out


def sparkles(now: float, n: int = 10, period: float = 1.5) -> list[tuple[float, float, float]]:
    """Fairy dust around the arrow and butterfly while the agent works:
    (dx, dy, size) for n sparkles. Each one pops up on a slowly turning ring,
    drifts up, shrinks to nothing and starts again, out of step with the rest."""
    out = []
    for i in range(n):
        t = (now / period + i / n) % 1.0
        a = 2 * math.pi * i * 0.382 + now * 0.9  # golden-angle steps spread them evenly
        reach = 0.8 + 0.35 * t
        out.append((40 * reach * math.cos(a), 34 * reach * math.sin(a) - 12 * t, 8.0 * math.sin(math.pi * t)))
    return out


def park_spot(rect: tuple[int, int, int, int]) -> tuple[float, float]:
    """Where the pointer rests over a window (left, top, width, height) while
    the agent works in it without clicking: centred, in its upper part."""
    left, top, w, h = rect
    w, h = max(1, w), max(1, h)
    return left + w * 0.5, top + min(h * 0.35, 220.0)
