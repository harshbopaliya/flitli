"""Screenshots of the main screen, shrunk for the model (needs the `screen`
extra: mss and Pillow)."""

from __future__ import annotations

import io
from dataclasses import dataclass

MAX_WIDTH = 1280  # fewer image tokens: models read a smaller picture faster and cheaper; clicks are scaled back


@dataclass
class Shot:
    png: bytes
    width: int  # of the picture the model sees
    height: int
    scale: float  # screen pixels per picture pixel
    left: int = 0  # where the screen starts, in desktop pixels
    top: int = 0

    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        return round(self.left + x * self.scale), round(self.top + y * self.scale)


# Flitli's own windows (left, top, width, height), painted over in pictures on
# systems that can't keep a window out of screenshots. Set by overlay.py.
own_windows: list[tuple[int, int, int, int]] = []


def tidy(img, mon: dict):
    """The picture in the units clicks use, without Flitli's own windows. A
    Mac's Retina screen gives two or more pixels for each point."""
    if img.width != mon["width"]:
        img = img.resize((mon["width"], mon["height"]))
    for x, y, w, h in own_windows:
        img.paste((0, 0, 0), (x - mon["left"], y - mon["top"], x - mon["left"] + w, y - mon["top"] + h))
    return img


def grab():  # pragma: no cover - needs a screen
    """(PIL image of the main screen, left, top)."""
    try:
        import mss
        from PIL import Image
    except ImportError:
        raise RuntimeError('seeing the screen needs the screen extra: pip install -e ".[screen]"') from None
    grabber = getattr(mss, "MSS", None) or mss.mss
    with grabber() as m:
        mon = m.monitors[1]
        raw = m.grab(mon)
        return tidy(Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX"), mon), mon["left"], mon["top"]


def take(max_width: int = MAX_WIDTH) -> Shot:  # pragma: no cover - needs a screen
    from PIL import Image

    img, left, top = grab()
    scale = 1.0
    if img.width > max_width:
        scale = img.width / max_width
        img = img.resize((max_width, round(img.height / scale)), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return Shot(buf.getvalue(), img.width, img.height, scale, left, top)
