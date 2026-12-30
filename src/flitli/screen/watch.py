"""Live view of the screen, for any model.

Chat models (Claude, GPT, Gemini, ...) take pictures, not video, so the
screen is streamed the way open desktop agents do it: a background thread
grabs the screen several times a second and keeps a tiny grey fingerprint of
each frame. Comparing fingerprints (a few milliseconds) tells when the screen
is changing and when it has settled, without asking the model. The model gets
the newest frame only when it needs to decide, and only once the screen has
settled; between steps the agent waits for the screen to settle instead of
sleeping a fixed time, and knows whether a step changed anything at all.
"""

from __future__ import annotations

import os
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable

from .capture import DEFAULT_FORMAT, MAX_WIDTH, Shot, encode_image

FPS = 8
SIG_SIZE = (64, 40)  # fingerprint: 64x40 grey pixels
PIXEL_DELTA = 12  # a fingerprint pixel this much brighter or darker counts as changed
QUIET_S = 0.35  # no change for this long: the screen has settled
# The fingerprint in tiles (idea from BUA Dive's tile watcher): a tile that kept
# changing before a step (a playing video, a spinner, an animated ad) is moving
# on its own, and the wait after the step ignores it instead of running out.
TILE = 8  # fingerprint pixels per side of a tile: 64x40 -> 8x5 tiles
TILES_X, TILES_Y = SIG_SIZE[0] // TILE, SIG_SIZE[1] // TILE
BUSY_FRAMES = 8  # look back this many frames (about 1 s at 8 a second)
BUSY_SHARE = 0.75  # a tile that changed in this share of them is moving on its own
BUSY_MAX = 0.5  # more of the screen than this moving: nothing is ignored
IGNORE_MOVING = os.environ.get("FLITLI_IGNORE_MOVING", "1") != "0"


def fingerprint(img) -> bytes:
    """Tiny grey copy of a frame, for change checks."""
    return img.convert("L").resize(SIG_SIZE).tobytes()


def changed(a: bytes | None, b: bytes | None) -> float:
    """Share of fingerprint pixels that differ, 0.0 to 1.0."""
    if not a or not b or len(a) != len(b):
        return 1.0
    return sum(1 for p, q in zip(a, b) if abs(p - q) > PIXEL_DELTA) / len(a)


def changed_tiles(a: bytes | None, b: bytes | None) -> frozenset[int]:
    """The tiles (row * TILES_X + column) where two fingerprints differ."""
    if a is not None and a == b:
        return frozenset()
    if not a or not b or len(a) != len(b) or len(a) != SIG_SIZE[0] * SIG_SIZE[1]:
        return frozenset(range(TILES_X * TILES_Y)) if changed(a, b) > 0 else frozenset()
    width = SIG_SIZE[0]
    out = set()
    for i, (p, q) in enumerate(zip(a, b)):
        if abs(p - q) > PIXEL_DELTA:
            y, x = divmod(i, width)
            out.add((y // TILE) * TILES_X + x // TILE)
    return frozenset(out)


@dataclass
class Frame:
    image: object  # PIL image, full size
    left: int
    top: int
    sig: bytes
    at: float


def grab_screen():  # pragma: no cover - needs a screen
    """(PIL image of the monitor the front window is on, left, top). It
    follows the window, so a window moved to another monitor is still seen."""
    import mss
    from PIL import Image

    from .capture import front_rect, pick_monitor

    grabber = getattr(mss, "MSS", None) or mss.mss
    with grabber() as m:
        mon = pick_monitor(m.monitors, front_rect())
        raw = m.grab(mon)
        return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX"), mon["left"], mon["top"]


class Watcher:
    """Grabs the screen `fps` times a second while open."""

    def __init__(self, grab: Callable = grab_screen, fps: float = FPS, max_width: int = MAX_WIDTH,
                 fmt: str = DEFAULT_FORMAT, quiet_s: float = QUIET_S):
        self.grab, self.period, self.max_width, self.fmt = grab, 1.0 / fps, max_width, fmt
        self.quiet_s = quiet_s  # settle() waits for this long without change (the speed setting)
        self._frame: Frame | None = None
        self._changed_at = 0.0
        self._tile_at = [0.0] * (TILES_X * TILES_Y)  # when each tile last changed
        self._recent: deque = deque(maxlen=BUSY_FRAMES)  # each frame's changed tiles
        self._lock = threading.Lock()
        self._new = threading.Condition(self._lock)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def __enter__(self) -> "Watcher":
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def start(self) -> None:
        if self._thread is None:
            self.capture()  # a frame is ready before the first look
            self._thread = threading.Thread(target=self._loop, name="flitli-watch", daemon=True)
            self._thread.start()

    def close(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1)
            self._thread = None

    def _loop(self) -> None:
        while not self._stop.wait(self.period):
            try:
                self.capture()
            except Exception:  # a missed frame is fine; the next one comes soon
                pass

    def capture(self) -> Frame:
        img, left, top = self.grab()
        frame = Frame(img, left, top, fingerprint(img), time.monotonic())
        with self._new:
            tiles = changed_tiles(self._frame.sig if self._frame else None, frame.sig)
            if tiles:
                self._changed_at = frame.at
                for t in tiles:
                    self._tile_at[t] = frame.at
            if self._frame is not None:
                self._recent.append(tiles)
            self._frame = frame
            self._new.notify_all()
        return frame

    def signature(self) -> bytes:
        with self._lock:
            return self._frame.sig if self._frame else b""

    def busy(self) -> frozenset[int]:
        """The tiles that are moving on their own now (a video, a spinner):
        changed in most of the last BUSY_FRAMES frames. Empty when too few
        frames were seen or most of the screen is moving."""
        if not IGNORE_MOVING:
            return frozenset()
        with self._lock:
            frames = list(self._recent)
        if len(frames) < BUSY_FRAMES:
            return frozenset()
        counts: dict[int, int] = {}
        for tiles in frames:
            for t in tiles:
                counts[t] = counts.get(t, 0) + 1
        moving = frozenset(t for t, n in counts.items() if n >= BUSY_SHARE * len(frames))
        return moving if len(moving) <= BUSY_MAX * TILES_X * TILES_Y else frozenset()

    def settle(self, timeout: float = 3.0, quiet: float | None = None, ignore: frozenset[int] = frozenset()) -> bool:
        """Wait until the screen has not changed for `quiet` seconds (the
        watcher's quiet_s by default), or `timeout` passes. True when it settled.
        Tiles in `ignore` (busy() before the step) don't count as change."""
        quiet = self.quiet_s if quiet is None else quiet
        end = time.monotonic() + timeout
        while True:
            with self._lock:
                ready = self._frame is not None
                if ignore:
                    changed_at = max((at for t, at in enumerate(self._tile_at) if t not in ignore), default=0.0)
                else:
                    changed_at = self._changed_at
            now = time.monotonic()
            if ready and now - changed_at >= quiet:
                return True
            if now >= end:
                return False
            if self._thread is None:  # not running: grab ourselves
                time.sleep(min(self.period, end - now))
                self.capture()
            else:
                with self._new:
                    self._new.wait(min(self.period * 2, end - now))

    def look(self, encode: bool = True, redact_boxes: list[tuple[int, int, int, int]] | None = None,
             fresh: bool = False) -> Shot:
        """The newest frame, shrunk and encoded for the model (JPEG unless
        `fmt` is png). `redact_boxes` (screen pixels) are blacked out before
        encoding, so the encoded bytes never hold them. With `encode=False`
        only its size and place (image is empty): enough to map positions,
        without an encode a text-only turn does not need. With `fresh`, grab a
        new frame now instead of the background thread's latest, so a caller that
        just hid an overlay gets a frame taken after the hide, not before it."""
        if fresh:
            frame = self.capture()  # taken now, after any overlay was hidden
        else:
            with self._lock:
                frame = self._frame
            if frame is None:
                frame = self.capture()
        img, scale = frame.image, 1.0
        if img.width > self.max_width:
            scale = img.width / self.max_width
        size = (self.max_width, round(img.height / scale)) if scale != 1.0 else (img.width, img.height)
        if not encode:
            return Shot(b"", size[0], size[1], scale, frame.left, frame.top)
        if scale != 1.0:
            from PIL import Image

            img = img.resize(size, Image.LANCZOS)
        redacted = 0
        if redact_boxes:
            from .redact import black_out_image

            img, redacted = black_out_image(img, redact_boxes, left=frame.left, top=frame.top, scale=scale)
        return Shot(encode_image(img, self.fmt), img.width, img.height, scale, frame.left, frame.top, redacted)


# ------------------------------------------------------------ waiting for a slow app (#131)
WAIT_PERIOD_S = 1.0  # a waiting task looks this often: a fingerprint, no model call
WAIT_CHANGE = 0.02  # this share of the window's fingerprint changed: something happened


def grab_rect(rect: tuple[int, int, int, int] | None):  # pragma: no cover - needs a screen
    """PIL image of `rect` (left, top, width, height), or of the front window's monitor."""
    if rect is None:
        return grab_screen()[0]
    import mss
    from PIL import Image

    left, top, width, height = rect
    grabber = getattr(mss, "MSS", None) or mss.mss
    with grabber() as m:
        raw = m.grab({"left": left, "top": top, "width": max(1, width), "height": max(1, height)})
        return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")


def wait_for_change(limit_s: float, stopped: Callable[[], bool] = lambda: False,
                    rect: tuple[int, int, int, int] | None = None, grab: Callable | None = None,
                    period: float = WAIT_PERIOD_S, threshold: float = WAIT_CHANGE,
                    clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep) -> bool:
    """Wait until the window at `rect` (the waiting task's window) changes,
    `limit_s` passes or the task is stopped. Only tiny grey fingerprints are
    compared, so waiting costs no model call. True when it changed."""
    look = grab or (lambda: grab_rect(rect))
    first = fingerprint(look())
    end = clock() + limit_s
    while True:
        if stopped():
            return False
        if clock() >= end:
            return False
        sleep(min(period, max(0.0, end - clock())))
        if stopped():
            return False
        try:
            now = fingerprint(look())
        except Exception:  # a missed look is fine; the next one comes soon
            continue
        if changed(first, now) >= threshold:
            return True

