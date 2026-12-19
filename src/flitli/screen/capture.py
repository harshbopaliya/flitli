"""Screenshots of the main screen, shrunk for the model (needs the `screen`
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


def take(max_width: int = MAX_WIDTH, fmt: str = DEFAULT_FORMAT) -> Shot:  # pragma: no cover - needs a screen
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
    return Shot(encode_image(img, fmt), img.width, img.height, scale, mon["left"], mon["top"])
