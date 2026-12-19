"""Local redaction of password fields and private apps before any screenshot leaves the computer."""

from __future__ import annotations

import io
import re
from typing import Iterable

from ..config import DEFAULT_PRIVATE_APPS
from .capture import Shot, encode_image, image_format

_PASSWORD_NAME = re.compile(r"\b(password|passcode|pin|cvv|passphrase)\b", re.I)


def match_window_title(title: str, private_apps: Iterable[str] = DEFAULT_PRIVATE_APPS) -> str | None:
    """Return the matched private-app rule if `title` names a private app, else None."""
    low = (title or "").lower()
    if not low:
        return None
    for app in private_apps:
        token = str(app).strip().lower()
        if token and re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", low):
            return token
    return None


def is_private_app(snap, private_apps: Iterable[str] = DEFAULT_PRIVATE_APPS) -> str | None:
    """Return the matched private-app rule if `snap`'s front window is private, else None."""
    if snap is None:
        return None
    return match_window_title(getattr(snap, "title", "") or "", private_apps)


def password_boxes(snap) -> list[tuple[int, int, int, int]]:
    """Collect screen-pixel bounding boxes for password fields in `snap`."""
    if snap is None:
        return []
    boxes: list[tuple[int, int, int, int]] = []
    for el in getattr(snap, "items", ()):
        if getattr(el, "password", False) or (
            getattr(el, "kind", "") == "Edit" and _PASSWORD_NAME.search(getattr(el, "name", "") or "")
        ):
            box = getattr(el, "box", None)
            if box and len(box) == 4 and box[2] > 0 and box[3] > 0:
                boxes.append((int(box[0]), int(box[1]), int(box[2]), int(box[3])))
    return boxes


def _image_rect(
    box: tuple[int, int, int, int],
    width: int,
    height: int,
    left: int = 0,
    top: int = 0,
    scale: float = 1.0,
) -> tuple[int, int, int, int] | None:
    bx, by, bw, bh = box
    s = scale if scale > 0 else 1.0
    x0 = max(0, int((bx - left) / s))
    y0 = max(0, int((by - top) / s))
    x1 = min(width, int(((bx + bw) - left) / s + 0.999))
    y1 = min(height, int(((by + bh) - top) / s + 0.999))
    if x1 <= x0 or y1 <= y0:
        return None
    return x0, y0, x1, y1


def black_out_image(
    img,
    boxes: Iterable[tuple[int, int, int, int]],
    left: int = 0,
    top: int = 0,
    scale: float = 1.0,
) -> tuple[object, int]:
    """Return a copy of PIL `img` with each screen box filled solid black, and count applied."""
    box_list = list(boxes)
    if not box_list:
        return img, 0
    from PIL import ImageDraw

    out = img.copy()
    draw = ImageDraw.Draw(out)
    applied = 0
    for box in box_list:
        rect = _image_rect(box, out.width, out.height, left=left, top=top, scale=scale)
        if rect is not None:
            draw.rectangle(rect, fill=(0, 0, 0))
            applied += 1
    return out, applied


def redact_image(
    data: bytes,
    boxes: Iterable[tuple[int, int, int, int]],
    left: int = 0,
    top: int = 0,
    scale: float = 1.0,
) -> tuple[bytes, int]:
    """Black out `boxes` inside an encoded picture (JPEG or PNG) in memory,
    and encode it again in the same format."""
    box_list = list(boxes)
    if not data or not box_list:
        return data, 0
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as opened:
            rgb = opened.convert("RGB")
    except (OSError, ValueError):
        # Fail closed if an image containing password fields cannot be decoded/redacted.
        return b"", len(box_list)
    redacted, count = black_out_image(rgb, box_list, left=left, top=top, scale=scale)
    if not count:
        return data, 0
    return encode_image(redacted, image_format(data) or "png"), count


def redact_shot(
    shot: Shot,
    snap,
    private_apps: Iterable[str] = DEFAULT_PRIVATE_APPS,
    title: str = "",
) -> tuple[Shot, str]:
    """Hide or redact `shot` locally before it can be sent to a model.

    Returns (safe_shot, user_note). Fails closed when `snap is None` or a private
    app is in front by clearing `image`; otherwise blacks out password boxes
    (or only reports them when the watcher blacked them out before encoding)."""
    if snap is None:
        matched = match_window_title(title, private_apps)
        hidden = Shot(b"", shot.width, shot.height, shot.scale, shot.left, shot.top)
        reason = matched or "control list unavailable"
        return hidden, f"Screenshot hidden ({reason})"
    matched = is_private_app(snap, private_apps)
    if matched is not None:
        hidden = Shot(b"", shot.width, shot.height, shot.scale, shot.left, shot.top)
        return hidden, f"Screenshot hidden ({matched})"
    if shot.redacted:  # already blacked out before encoding
        return shot, _blacked_out(shot.redacted)
    boxes = password_boxes(snap)
    if not boxes or not shot.image:
        return shot, ""
    data, count = redact_image(shot.image, boxes, left=shot.left, top=shot.top, scale=shot.scale)
    if not count:
        return shot, ""
    return Shot(data, shot.width, shot.height, shot.scale, shot.left, shot.top, count), _blacked_out(count)


def _blacked_out(count: int) -> str:
    return f"Blacked out {count} password field{'s' if count != 1 else ''} in screenshot"
