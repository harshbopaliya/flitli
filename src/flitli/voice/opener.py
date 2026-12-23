"""Only the start of a request: "Can you…", "Kya aap…", "શું તમે…".

People pause there to think, and the pause ends the recording. Such a piece is
kept, without a model call or an answer, and put in front of what they say next."""

from __future__ import annotations

import re

KEEP_S = 10.0  # what follows later than this is a new request
OPENERS = frozenset("""
can you|could you|would you|will you|please|can you please|could you please|hey|flitli|hey flitli|i want|i want you to|i want to|here can you
kya|kya aap|kya tum|aap|tum|mujhe|zara|kya aap mujhe|kya aap mere liye|क्या|क्या आप|क्या तुम|आप|तुम|मुझे|ज़रा|जरा|क्या आप मुझे|क्या आप मेरे लिए
shu|su|shu tame|su tame|tame|mane|shu tame mane|shu tame mara mate|શું|શુ|શું તમે|શુ તમે|તમે|મને|શું તમે મને|શું તમે મારા માટે
tumhi|tumhi mala|mala|तुम्ही|तू|मला|तुम्ही मला|apni|apni ki|apni ki amake|আপনি|আপনি কি|আমাকে|ki tusi|tusi|ਕੀ ਤੁਸੀਂ|ਤੁਸੀਂ|ਮੈਨੂੰ
neenga|enakku|நீங்கள்|நீங்க|எனக்கு|meeru|naaku|మీరు|నాకు|neevu|nanage|ನೀವು|ನನಗೆ|ningal|enikku|നിങ്ങൾ|എനിക്ക്|ଆପଣ|ଆପଣ କଣ|ମୋତେ|کیا|کیا آپ|آپ|مجھے
""".strip().replace("\n", "|").split("|"))


def is_opener(text: str) -> bool:
    words = [w for w in re.split(r"[\s.,!?;:।॥،۔؟…-]+", (text or "").casefold()) if w]
    words = [w for i, w in enumerate(words) if not i or w != words[i - 1]]  # "can can you"
    return bool(words) and " ".join(words) in OPENERS


def join(start: str, rest: str) -> str:
    """The kept start and what came after it ("Can you?" + "Can you open Excel?" says it once)."""
    start, rest = start.strip().rstrip(".,!?;:।॥،۔؟… "), rest.strip()
    if not start or rest.casefold().startswith(start.casefold()):
        return rest
    return f"{start} {rest}"
