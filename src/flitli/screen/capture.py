"""Screenshots of the monitor the front window is on, shrunk for the model (needs the `screen`
extra: mss and Pillow)."""

from __future__ import annotations

import io
from dataclasses import dataclass

MAX_WIDTH = 1280  # fewer image tokens: models read a smaller picture faster and cheaper; clicks are scaled back
FORMATS = ("jpeg", "png")
DEFAULT_FORMAT = "jpeg"  # far quicker to encode and smaller to upload than PNG; models read it just as well
JPEG_QUALITY = 75


def encode_image(img, fmt: str = DEFAULT_FORMAT, quality: int = JPEG_QUALITY) -> bytes:
    """Encode a PIL image for the model: JPEG by default, PNG when asked.
    Redaction must already be done: whatever is in `img` is what gets sent."""
    buf = io.BytesIO()
    if fmt == "png":
        img.save(buf, "PNG", optimize=True)
    elif fmt == "jpeg":
        if img.mode != "RGB":
            img = img.convert("RGB")
        img.save(buf, "JPEG", quality=quality)
    else:
        raise ValueError(f"unknown screenshot format {fmt!r}; use jpeg or png")
    return buf.getvalue()


def image_format(data: bytes) -> str:
    """"jpeg" or "png", from the bytes themselves ("" when neither)."""
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    return ""


@dataclass
class Shot:
    image: bytes  # encoded picture (JPEG or PNG), b"" when hidden or not taken
    width: int  # of the picture the model sees
    height: int
    scale: float  # screen pixels per picture pixel
    left: int = 0  # where the screen starts, in desktop pixels
    top: int = 0
    redacted: int = 0  # password boxes already blacked out before encoding

    @property
    def ext(self) -> str:
        """File extension for saving the picture (debug mode)."""
        return "jpg" if image_format(self.image) == "jpeg" else "png"

    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        return round(self.left + x * self.scale), round(self.top + y * self.scale)


def front_rect() -> tuple[int, int, int, int] | None:  # pragma: no cover - Windows only
    """(left, top, width, height) of the front window, or None."""
    import sys

    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        r = wintypes.RECT()
        if not hwnd or user32.IsIconic(hwnd) or not user32.GetWindowRect(hwnd, ctypes.byref(r)):
            return None
        return r.left, r.top, r.right - r.left, r.bottom - r.top
    except Exception:
        return None


def pick_monitor(mss_monitors: list[dict], rect: tuple[int, int, int, int] | None) -> dict:
    """The mss monitor showing most of `rect` (the front window), else the main
    one (mss_monitors[1]; [0] is the whole desktop)."""
    from .monitors import overlap

    screens = mss_monitors[1:] or mss_monitors
    if rect is None:
        return screens[0]
    best = max(screens, key=lambda m: overlap((m["left"], m["top"], m["width"], m["height"]), rect))
    return best if overlap((best["left"], best["top"], best["width"], best["height"]), rect) else screens[0]


def take(max_width: int = MAX_WIDTH, fmt: str = DEFAULT_FORMAT) -> Shot:  # pragma: no cover - needs a screen
    try:
        import mss
        from PIL import Image
    except ImportError:
        raise RuntimeError('seeing the screen needs the screen extra: pip install -e ".[screen]"') from None
    grabber = getattr(mss, "MSS", None) or mss.mss
    with grabber() as m:
        mon = pick_monitor(m.monitors, front_rect())  # the monitor the front window is on
        raw = m.grab(mon)
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    scale = 1.0
    if img.width > max_width:
        scale = img.width / max_width
        img = img.resize((max_width, round(img.height / scale)), Image.LANCZOS)
    return Shot(encode_image(img, fmt), img.width, img.height, scale, mon["left"], mon["top"])
