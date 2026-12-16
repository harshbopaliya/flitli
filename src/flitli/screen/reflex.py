"""Reflexes: short commands done at once, with no model call.

"scroll down", "neeche scroll karo", "press ctrl+s", "enter dabao" are plain
enough to act on directly, so they take a fraction of a second instead of a
round trip to the model. Anything else returns None and goes to the agent.
Reflexes never do anything risky: no clicks, no typing, no closing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .control import key_codes

DOWN = ("down", "neeche", "niche", "नीचे", "નીચે")
UP = ("up", "upar", "oopar", "ऊपर", "ઉપર")
SCROLL = ("scroll", "स्क्रॉल", "સ્ક્રોલ")
PRESS = ("press", "hit", "dabao", "dabaao", "daba", "dabavo", "दबाओ", "दबाएं", "દબાવો")
POLITE = r"(please|plz|karo|kar do|kardo|kijiye|करो|कर दो|कीजिए|કરો|કરી દો|thoda|zara|aur|more|a bit|little)"
# key combinations a reflex may press; nothing that closes, deletes or sends
SAFE_KEYS = {"ctrl+s", "ctrl+c", "ctrl+z", "ctrl+y", "ctrl+a", "ctrl+f", "ctrl+t", "ctrl+plus", "ctrl+minus",
             "enter", "tab", "esc", "escape", "space", "home", "end", "pageup", "pagedown", "up", "down",
             "left", "right", "backspace", "f5"}


@dataclass
class Reflex:
    kind: str  # "scroll" or "key"
    amount: int = 0  # scroll: negative is down
    keys: str = ""
    why: str = ""


def _clean(text: str) -> str:
    text = re.sub(r"[.!?।,]", " ", text.lower())
    text = re.sub(rf"\b{POLITE}\b", " ", text)
    return " ".join(text.split())


def match(text: str) -> Reflex | None:
    """A reflex for `text`, or None when it needs the agent."""
    t = _clean(text)
    words = t.split()
    if not words or len(words) > 5:
        return None
    if any(w in SCROLL for w in words) or (len(words) <= 2 and words[0] in DOWN + UP):
        rest = [w for w in words if w not in SCROLL]
        if rest and all(w in DOWN for w in rest):
            return Reflex("scroll", amount=-5, why="scroll down")
        if rest and all(w in UP for w in rest):
            return Reflex("scroll", amount=5, why="scroll up")
        return None
    if words[0] in PRESS or words[-1] in PRESS:
        combo = "+".join(w for w in words if w not in PRESS and w != "+").replace("++", "+")
        combo = combo.replace("control", "ctrl").replace("escape", "esc")
        if combo not in SAFE_KEYS:
            return None
        try:
            key_codes(combo)
        except ValueError:
            return None
        return Reflex("key", keys=combo, why=f"press {combo}")
    return None
