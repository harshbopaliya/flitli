"""Every monitor, watched: a picture goes to the model only when a monitor
changed since the model last saw it (#128).

The watcher (watch.py) follows the monitor the front window is on: that is
the picture the model clicks on. This stream keeps a tiny fingerprint of
every monitor's newest frame and of the frame the model last saw from it, so
each turn can add the other monitors that changed, as small pictures, and
skip the ones that did not ("no change, no picture"). It also counts the
picture bytes sent, for FLITLI_TIMING and the speed checks.

Monitors are numbered 1, 2, 3... from left to right, as in monitors.py.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Callable

from .capture import DEFAULT_FORMAT, MAX_WIDTH, Shot, encode_image
from .watch import changed, fingerprint

THUMB_WIDTH = MAX_WIDTH // 2  # other monitors go as smaller pictures: context, not for clicking
CHANGED = 0.01  # share of fingerprint pixels that must differ to count as a change


@dataclass
class View:
    """One monitor's newest frame."""

    monitor: int
    image: object  # PIL image, full size
    left: int
    top: int
    sig: bytes


def grab_monitors() -> list[tuple[int, object, int, int]]:  # pragma: no cover - needs a screen
    """(monitor number, PIL image, left, top) for every monitor, left to right."""
    import mss
    from PIL import Image

    grabber = getattr(mss, "MSS", None) or mss.mss
    out = []
    with grabber() as m:
        mons = sorted(m.monitors[1:], key=lambda mon: (mon["left"], mon["top"]))
        for i, mon in enumerate(mons, start=1):
            raw = m.grab(mon)
            out.append((i, Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX"), mon["left"], mon["top"]))
    return out


class Stream:
    """Fingerprints of every monitor and of what the model last saw from each."""

    def __init__(self, grab: Callable[[], list] = grab_monitors, fmt: str = DEFAULT_FORMAT,
                 thumb_width: int = THUMB_WIDTH, threshold: float = CHANGED) -> None:
        self.grab, self.fmt, self.thumb_width, self.threshold = grab, fmt, thumb_width, threshold
        self.views: dict[int, View] = {}
        self.seen: dict[int, bytes] = {}  # monitor -> fingerprint of the frame the model last saw
        self.bytes_sent = 0
        self.pictures_sent = 0
        self._lock = threading.Lock()

    def capture(self) -> list[View]:
        """Grab every monitor now."""
        views = [View(i, img, left, top, fingerprint(img)) for i, img, left, top in self.grab()]
        with self._lock:
            self.views = {v.monitor: v for v in views}
        return views

    def changed(self) -> list[int]:
        """Monitors whose newest frame differs from the one the model last saw
        (or that it never saw), left to right."""
        with self._lock:
            return [m for m, v in sorted(self.views.items())
                    if m not in self.seen or changed(self.seen[m], v.sig) > self.threshold]

    def saw(self, monitor: int, sig: bytes | None = None) -> None:
        """The model was sent this monitor's frame (its newest one unless `sig` is given)."""
        with self._lock:
            view = self.views.get(monitor)
            if sig is None and view is not None:
                sig = view.sig
            if sig:
                self.seen[monitor] = sig

    def count(self, image: bytes) -> None:
        if image:
            self.bytes_sent += len(image)
            self.pictures_sent += 1

    def pictures(self, monitors: list[int], redact: Callable | None = None) -> list[tuple[int, Shot]]:
        """Small encoded pictures of these monitors (newest frames), marked as
        seen and counted. `redact(img, left, top)` may black out parts first."""
        out = []
        with self._lock:
            views = [self.views[m] for m in monitors if m in self.views]
        for v in views:
            img, scale = v.image, 1.0
            if img.width > self.thumb_width:
                from PIL import Image

                scale = img.width / self.thumb_width
                img = img.resize((self.thumb_width, round(img.height / scale)), Image.LANCZOS)
            if redact is not None:
                img = redact(img, v.left, v.top, scale)
            data = encode_image(img, self.fmt)
            self.count(data)
            self.saw(v.monitor, v.sig)
            out.append((v.monitor, Shot(data, img.width, img.height, scale, v.left, v.top)))
        return out


def front_note(before: int | None, now: int | None, total: int) -> str:
    """A line for the model and the talker when the front window is on another
    monitor than before ("" when it is not, or with one monitor)."""
    if now is None or total < 2 or before is None or before == now:
        return ""
    return f"The front window is now on monitor {now} of {total} (it was on monitor {before})."


def front_monitor() -> tuple[int | None, int]:  # pragma: no cover - Windows only
    """(monitor number of the front window, number of monitors); (None, n) when unknown."""
    from . import monitors as mons
    from .instant import WindowsDesktop

    found = mons.list_monitors()
    try:
        win = WindowsDesktop().front()
    except Exception:
        return None, len(found)
    m = mons.monitor_for(found, win.rect) if win is not None else None
    return (m.index if m else None), len(found)


def windows_by_monitor() -> dict[int, list[str]]:  # pragma: no cover - Windows only
    """Titles of the visible windows on each monitor, to keep private apps out of pictures."""
    from . import monitors as mons
    from .instant import WindowsDesktop

    found = mons.list_monitors()
    out: dict[int, list[str]] = {m.index: [] for m in found}
    for win in WindowsDesktop().windows():
        for m in found:
            if mons.overlap(m.rect, win.rect):
                out[m.index].append(win.title)
    return out
