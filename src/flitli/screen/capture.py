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


def take(max_width: int = MAX_WIDTH) -> Shot:  # pragma: no cover - needs a screen
    try:
        import mss
        from PIL import Image
    except ImportError:
        raise RuntimeError('seeing the screen needs the screen extra: pip install -e ".[screen]"') from None
    grabber = getattr(mss, "MSS", None) or mss.mss
    with grabber() as m:
        mon = m.monitors[1]
        raw = m.grab(mon)
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    scale = 1.0
    if img.width > max_width:
        scale = img.width / max_width
        img = img.resize((max_width, round(img.height / scale)), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return Shot(buf.getvalue(), img.width, img.height, scale, mon["left"], mon["top"])
