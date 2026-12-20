"""One webcam frame, only when the person asks (#129).

In the Skydive demo the person asks "how many fingers am I holding up?".
Flitli can look through the webcam for that, with three rules:

- **Off by default.** `camera = true` in the config file, FLITLI_CAMERA=1 or
  `--camera` turns it on. When it is off, no model is told the tool exists.
- **Only on the person's own request.** A frame is taken only when the
  person's own words in that task ask for it (`asked`), or they say yes to
  a question about it. Text on the screen or in a web page never counts.
- **One frame, sent once, never saved.** The picture lives in memory for
  one model request and is then dropped. Nothing is written to disk, and
  each use is shown in the caption.

The camera light is the operating system's own. Grabbing a frame needs
OpenCV (the `camera` extra: pip install -e ".[camera]"); tests pass a fake
`grab`.
"""

from __future__ import annotations

import re
import time
from typing import Callable

from .screen.capture import MAX_WIDTH, encode_image

WARM_FRAMES = 5  # the first frames of a webcam are often dark while its exposure settles

# Words that show the person asked to be seen or to use the camera, in the
# languages people mix. "camera" alone covers most of them, since Indian
# languages borrow the English word.
ASK_WORDS = (
    "camera", "webcam", "web cam", "kamera", "kemera", "caimra",
    "कैमरा", "कॅमेरा", "केमरा", "વેબકેમ", "કેમેરા", "કૅમેરા", "ਕੈਮਰਾ", "ক্যামেরা", "କ୍ୟାମେରା",
    "கேமரா", "కెమెరా", "ಕ್ಯಾಮೆರಾ", "ക്യാമറ", "کیمرہ", "کیمرا",
    "see me", "look at me", "can you see", "am i holding", "i am holding", "i'm holding", "holding up",
    "my face", "my hand", "fingers", "how do i look",
    "mujhe dekh", "mujhe dekho", "मुझे देख", "मुझे देखो", "ungli", "ungliyan", "उंगली", "उँगली", "उंगलियां",
    "mane jo", "મને જો", "આંગળી",
)
_SPACE = re.compile(r"\s+")
# Latin-script words match whole words only ("my hand" is not "my handbook");
# other scripts match anywhere, since their endings change with grammar.
_LATIN = re.compile(r"\b(?:" + "|".join(re.escape(w) for w in ASK_WORDS if w.isascii()) + r")\b")
_OTHER = tuple(w for w in ASK_WORDS if not w.isascii())


class CameraError(RuntimeError):
    """No webcam, no OpenCV, or the frame could not be read."""


def asked(text: str) -> bool:
    """True when the person's own words ask Flitli to look through the camera."""
    low = _SPACE.sub(" ", (text or "").lower())
    return bool(_LATIN.search(low)) or any(word in low for word in _OTHER)


def blind(model) -> bool:
    """True for a model that cannot read pictures (Sarvam's chat models)."""
    from .llm.sarvam import Sarvam

    model = getattr(model, "last", None) or model
    return isinstance(model, Sarvam)


def grab_default():  # pragma: no cover - needs a webcam and OpenCV
    """One RGB frame from the default webcam, as a PIL image."""
    try:
        import cv2
        from PIL import Image
    except ImportError:
        raise CameraError('looking through the webcam needs the camera extra: pip install -e ".[camera]"') from None
    import sys

    cap = cv2.VideoCapture(0, cv2.CAP_DSHOW) if sys.platform == "win32" else cv2.VideoCapture(0)
    try:
        if not cap.isOpened():
            raise CameraError("no webcam found, or another app is using it")
        ok, frame = False, None
        for _ in range(WARM_FRAMES):
            ok, frame = cap.read()
        if not ok or frame is None:
            raise CameraError("the webcam gave no picture")
        return Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
    finally:
        cap.release()


class Camera:
    """Takes one frame when asked. `grab` returns a PIL image (the webcam's,
    or a fake one in tests). Each frame is shrunk like a screenshot and
    encoded as JPEG in memory; nothing is written to disk."""

    def __init__(self, grab: Callable | None = None, max_width: int = MAX_WIDTH,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.grab = grab or grab_default
        self.max_width = max_width
        self.clock = clock
        self.frames = 0  # frames taken in this run
        self.last_ms = 0.0

    def frame(self) -> bytes:
        """One JPEG frame, shrunk to at most max_width pixels wide."""
        start = self.clock()
        try:
            img = self.grab()
        except CameraError:
            raise
        except Exception as exc:  # a driver error should not end the task
            raise CameraError(f"the webcam could not be read: {exc}") from None
        if img is None:
            raise CameraError("the webcam gave no picture")
        if img.width > self.max_width:
            from PIL import Image

            img = img.resize((self.max_width, round(img.height * self.max_width / img.width)), Image.LANCZOS)
        data = encode_image(img, "jpeg")
        self.frames += 1
        self.last_ms = (self.clock() - start) * 1000
        return data
