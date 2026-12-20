"""Every monitor: where it sits on the desktop, how big it is and how much
Windows scales it.

All numbers are real screen pixels on the shared desktop, the same grid that
clicks, screenshots and window rectangles use once Flitli is per-monitor DPI
aware (`control.dpi_aware`). A monitor left of or above the main one has a
negative left or top. Rectangles are (left, top, width, height).
"""

from __future__ import annotations

import sys
from dataclasses import dataclass

Rect = tuple[int, int, int, int]  # left, top, width, height


@dataclass(frozen=True)
class Monitor:
    index: int  # 1, 2, 3... from left to right (then top to bottom)
    left: int
    top: int
    width: int
    height: int
    work: Rect  # the part windows may fill: the monitor minus the taskbar
    scale: float = 1.0  # 1.5 means Windows shows it at 150%
    primary: bool = False

    @property
    def rect(self) -> Rect:
        return self.left, self.top, self.width, self.height

    @property
    def centre(self) -> tuple[int, int]:
        return self.left + self.width // 2, self.top + self.height // 2

    def holds(self, x: float, y: float) -> bool:
        return self.left <= x < self.left + self.width and self.top <= y < self.top + self.height


def order(monitors: list[Monitor]) -> list[Monitor]:
    """Number monitors 1, 2, 3... from left to right, then top to bottom."""
    ranked = sorted(monitors, key=lambda m: (m.left, m.top))
    return [Monitor(i, m.left, m.top, m.width, m.height, m.work, m.scale, m.primary)
            for i, m in enumerate(ranked, start=1)]


def primary(monitors: list[Monitor]) -> Monitor | None:
    for m in monitors:
        if m.primary:
            return m
    return monitors[0] if monitors else None


def overlap(a: Rect, b: Rect) -> int:
    """Area two rectangles share, in pixels (0 when apart)."""
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return max(0, w) * max(0, h)


def _distance(m: Monitor, x: float, y: float) -> float:
    dx = max(m.left - x, 0, x - (m.left + m.width - 1))
    dy = max(m.top - y, 0, y - (m.top + m.height - 1))
    return dx * dx + dy * dy


def monitor_at(monitors: list[Monitor], x: float, y: float) -> Monitor | None:
    """The monitor holding the point, or the nearest one when it is off every screen."""
    if not monitors:
        return None
    for m in monitors:
        if m.holds(x, y):
            return m
    return min(monitors, key=lambda m: _distance(m, x, y))


def monitor_for(monitors: list[Monitor], rect: Rect) -> Monitor | None:
    """The monitor showing most of a window, as Windows decides it: the one
    with the largest shared area, else the one nearest its centre."""
    if not monitors:
        return None
    best = max(monitors, key=lambda m: overlap(m.rect, rect))
    if overlap(best.rect, rect):
        return best
    return monitor_at(monitors, rect[0] + rect[2] / 2, rect[1] + rect[3] / 2)


def area_at(monitors: list[Monitor], x: float, y: float, fallback: Rect) -> Rect:
    """(left, top, width, height) of the monitor holding the point; `fallback`
    (usually the whole desktop) when no monitor is known."""
    m = monitor_at(monitors, x, y)
    return m.rect if m else fallback


def stage_area(stage, x: float | None = None, y: float | None = None) -> Rect:
    """The monitor holding (x, y) on a Stage (anything with left, top, width,
    height and a `monitors` list): the main monitor when no point is given,
    the whole stage when the monitors are unknown."""
    whole = (stage.left, stage.top, stage.width, stage.height)
    found = list(getattr(stage, "monitors", None) or [])
    if x is None or y is None:
        main = primary(found)
        return main.rect if main else whole
    return area_at(found, x, y, whole)


# words for "which screen", already in English; reflex phrase files map their own words to these
WHICH = ("next", "previous", "other", "left", "right", "centre", "top", "bottom", "primary")


def pick(monitors: list[Monitor], current: Monitor | None, which: str) -> Monitor | None:
    """The monitor `which` names, seen from `current`: next, previous, other,
    left, right, centre, top, bottom, primary, or a number ("2"). None when
    there is no such monitor or it is the current one already."""
    if not monitors:
        return None
    ranked = order(monitors)
    cur = None
    if current is not None:
        cur = next((m for m in ranked if (m.left, m.top) == (current.left, current.top)), None)
    which = (which or "next").strip().lower()
    if which == "center":
        which = "centre"
    found: Monitor | None = None
    if which.isdigit():
        n = int(which)
        found = ranked[n - 1] if 1 <= n <= len(ranked) else None
    elif which in ("next", "other"):
        if cur is None:
            found = ranked[0]
        elif len(ranked) > 1:
            found = ranked[cur.index % len(ranked)]
    elif which == "previous":
        if cur is not None and len(ranked) > 1:
            found = ranked[(cur.index - 2) % len(ranked)]
    elif which == "primary":
        found = primary(ranked)
    elif which in ("left", "right"):
        if cur is None:
            found = ranked[0] if which == "left" else ranked[-1]
        else:  # the nearest monitor on that side
            cx = cur.left + cur.width / 2
            side = [m for m in ranked if (m.left + m.width / 2 < cx if which == "left" else m.left + m.width / 2 > cx)]
            if side:
                found = min(side, key=lambda m: abs(m.left + m.width / 2 - cx))
    elif which in ("top", "bottom"):
        if cur is None:
            found = min(ranked, key=lambda m: m.top) if which == "top" else max(ranked, key=lambda m: m.top)
        else:
            cy = cur.top + cur.height / 2
            side = [m for m in ranked if (m.top + m.height / 2 < cy if which == "top" else m.top + m.height / 2 > cy)]
            if side:
                found = min(side, key=lambda m: abs(m.top + m.height / 2 - cy))
    elif which == "centre":
        middle = (min(m.left for m in ranked) + max(m.left + m.width for m in ranked)) / 2
        found = min(ranked, key=lambda m: abs(m.left + m.width / 2 - middle))
    if found is not None and cur is not None and found.index == cur.index:
        return None
    return found


def list_monitors() -> list[Monitor]:
    """Every monitor now connected, numbered left to right; [] when unknown."""
    if sys.platform == "win32":
        try:
            found = _windows_monitors()
            if found:
                return order(found)
        except Exception:  # pragma: no cover - a broken display API should not stop a task
            pass
    try:
        return order(_mss_monitors())
    except Exception:
        return []


def _mss_monitors() -> list[Monitor]:  # pragma: no cover - needs a screen
    import mss

    grabber = getattr(mss, "MSS", None) or mss.mss
    with grabber() as m:
        mons = m.monitors[1:]
    out = []
    for i, mon in enumerate(mons):
        rect = (mon["left"], mon["top"], mon["width"], mon["height"])
        out.append(Monitor(i + 1, *rect, work=rect, primary=(mon["left"], mon["top"]) == (0, 0)))
    return out


def _windows_monitors() -> list[Monitor]:  # pragma: no cover - Windows only
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    def dpi(hmon) -> float:
        x, y = wintypes.UINT(), wintypes.UINT()
        try:
            if ctypes.windll.shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(x), ctypes.byref(y)) == 0 and x.value:
                return x.value / 96.0
        except Exception:
            pass
        return 1.0

    found: list[Monitor] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
    def each(hmon, _hdc, _rect, _data):
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            r, w = info.rcMonitor, info.rcWork
            found.append(Monitor(0, r.left, r.top, r.right - r.left, r.bottom - r.top,
                                 (w.left, w.top, w.right - w.left, w.bottom - w.top),
                                 dpi(hmon), bool(info.dwFlags & 1)))
        return True

    user32.EnumDisplayMonitors(None, None, each, 0)
    return found
