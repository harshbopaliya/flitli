"""Reflexes: short commands done at once, with no model call.

"scroll down", "neeche scroll karo", "press ctrl+s", "enter dabao" are plain
enough to act on directly, so they take a fraction of a second instead of a
round trip to the model. So are window moves and everyday settings ("full
screen karo", "dusri screen pe le jao", "4 windows banao", "awaaz kam karo"),
whose phrases live in one data file per language in `reflex_phrases/` and
run as instant actions (`instant.py`). Anything else returns None and goes to
the agent. Reflexes never do anything risky: no clicks, no typing, no closing.

Adding a language is one file, `reflex_phrases/<code>.json`, with no code
change:

    {"language": "ta", "name": "Tamil", "reviewed": false,
     "fillers": ["words to ignore", ...],
     "words": {"number": {"irandu": "2"}, "screen": {"adutha": "next"}},
     "actions": {"maximize": ["phrase", ...],
                 "tile": ["{number} windows", ["split screen", "2"]],
                 "move_to_screen": ["{screen} screen"], "switch_to": ["{app} ..."]}}

A phrase is a string or [phrase, target]. {number}, {screen} and {app} are
filled from what was said; `words` maps the language's own words to the
English ones `instant.py` knows (`monitors.WHICH`, digits). "reviewed": false
marks a file no native speaker has checked yet.
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .control import key_codes

DOWN = ("down", "neeche", "niche", "नीचे", "નીચે")
UP = ("up", "upar", "oopar", "ऊपर", "ઉપર")
SCROLL = ("scroll", "स्क्रॉल", "स्क्रोल", "સ્ક્રોલ", "স্ক্রোল", "স্ক্রল", "ਸਕ੍ਰੋਲ", "ସ୍କ୍ରୋଲ", "ஸ்க்ரோல்", "స్క్రోల్", "ಸ್ಕ್ರೋಲ್",
          "സ്ക്രോൾ", "اسکرول", "سکرول")
# Only beside a scroll word: alone, some of these mean more than a direction. Not yet checked by native speakers.
SCROLL_DOWN = DOWN + ("खाली", "নিচে", "নীচে", "ਹੇਠਾਂ", "ਥੱਲੇ", "ତଳକୁ", "கீழே", "కిందకి", "కిందికి", "ಕೆಳಗೆ", "താഴേക്ക്", "താഴെ", "نیچے")
SCROLL_UP = UP + ("वर", "উপরে", "ওপরে", "ਉੱਪਰ", "ਉੱਤੇ", "ଉପରକୁ", "மேலே", "పైకి", "ಮೇಲೆ", "മുകളിലേക്ക്", "മുകളിൽ", "اوپر")
SCROLL_DO = ("करा", "কর", "করো", "করুন", "ਕਰੋ", "କର", "କରନ୍ତୁ", "செய்", "செய்யவும்", "பண்ணு", "చెయ్యి", "చేయండి", "ಮಾಡು", "ಮಾಡಿ",
             "ചെയ്യൂ", "ചെയ്യുക", "کرو", "کریں")
PRESS = ("press", "hit", "dabao", "dabaao", "daba", "dabavo", "dabavi", "दबाओ", "दबाएं", "दबाइए", "दबा", "દબાવો", "દબાવ", "દબાવી")
# key names as speech-to-text writes them in Devanagari or Gujarati: "कंट्रोल एस दबाओ" is "ctrl s dabao" (#199)
KEY_WORDS = {
    "कंट्रोल": "ctrl", "કંટ્રોલ": "ctrl", "कंट्रोल्ल": "ctrl", "एंटर": "enter", "ऐंटर": "enter", "એન્ટર": "enter", "ઍન્ટર": "enter",
    "टैब": "tab", "ટેબ": "tab", "ટૅબ": "tab", "एस्केप": "esc", "એસ્કેપ": "esc", "स्पेस": "space", "સ્પેસ": "space",
    "बैकस्पेस": "backspace", "બેકસ્પેસ": "backspace", "होम": "home", "હોમ": "home", "एंड": "end", "એન્ડ": "end",
    "प्लस": "plus", "પ્લસ": "plus", "माइनस": "minus", "માઇનસ": "minus", "ज़ीरो": "0", "जीरो": "0", "ઝીરો": "0",
    "ए": "a", "એ": "a", "सी": "c", "સી": "c", "एस": "s", "એસ": "s", "जेड": "z", "ज़ेड": "z", "ઝેડ": "z",
    "वाई": "y", "વાય": "y", "એફ": "f", "एफ": "f", "टी": "t", "ટી": "t", "एफ5": "f5", "એફ5": "f5",
}
POLITE = r"(please|plz|karo|kar do|kardo|kijiye|करो|कर दो|कीजिए|કરો|કરી દો|thoda|zara|aur|more|a bit|little)"
# key combinations a reflex may press; nothing that closes, deletes or sends
SAFE_KEYS = {"ctrl+s", "ctrl+c", "ctrl+z", "ctrl+y", "ctrl+a", "ctrl+f", "ctrl+t", "ctrl+plus", "ctrl+minus", "ctrl+0",
             "enter", "tab", "esc", "escape", "space", "home", "end", "pageup", "pagedown", "up", "down",
             "left", "right", "backspace", "f5",
             "alt+left", "alt+right", "ctrl+tab", "ctrl+shift+tab", "win+d",  # back, forward, tabs, desktop
             "win+printscreen"}  # a screenshot saved in Pictures


PHRASES = Path(__file__).with_name("reflex_phrases")
RAW = {"open_app", "new_window", "web_search"}  # matched on the exact words, so no word of a name is dropped
MAX_QUERY_WORDS = 12
SECOND_STEP = re.compile(r"\b(?:and|then|aur|ane|phir|pachi) (?:open|write|send|save|copy|click|tell|read|play|make|download)"
                         r"|\b(?:my|mari|mara|mera|meri) (?:file|folder|computer|desktop|downloads)|\bit$|\bthis$", re.I)
TAB = re.compile(r"(?<!\S)(?:tabs?|टैब|ટેબ)(?!\S)")
MAX_WORDS = 8  # longer than this is a real task, not a reflex


@dataclass
class Reflex:
    kind: str  # "scroll", "key", "instant" or "where" (target: a control's name to point at)
    amount: int = 0  # scroll: negative is down
    keys: str = ""
    why: str = ""
    action: str = ""  # instant: a name from instant.ACTIONS
    target: str = ""  # instant: monitor, window count or app name


def _clean(text: str) -> str:
    # one spelling for one sound: drop nukta dots and invisible joiners
    text = unicodedata.normalize("NFC", text).replace("\u093c", "").replace("\u0abc", "")
    text = text.replace("\u200c", "").replace("\u200d", "")
    text = re.sub(r"[.!?।,۔؟،]", " ", text.lower())
    # spaces, not \b: an Indic word ends in a vowel sign, which \b doesn't count as part of a word,
    # so "नीचे स्क्रॉल करो" kept its "करो" and missed the reflex (#199)
    text = re.sub(rf"(?<!\S){POLITE}(?!\S)", " ", text)
    return " ".join(text.split())


@lru_cache(maxsize=1)
def phrase_files() -> dict[str, dict]:
    """Every language file in reflex_phrases/, by language code."""
    out = {}
    for f in sorted(PHRASES.glob("*.json")):
        data = json.loads(f.read_text(encoding="utf-8"))
        out[data.get("language", f.stem)] = data
    return out


@lru_cache(maxsize=1)
def _vocab() -> tuple[frozenset, dict, dict]:
    """(fillers, number words, screen words) across all languages: people mix them."""
    fillers: set[str] = set()
    numbers: dict[str, str] = {"2": "2", "3": "3", "4": "4"}
    screens: dict[str, str] = {str(i): str(i) for i in range(1, 10)}
    for data in phrase_files().values():
        fillers.update(_clean(w) for w in data.get("fillers", []))
        words = data.get("words", {})
        numbers.update({_clean(k): v for k, v in words.get("number", {}).items()})
        screens.update({_clean(k): v for k, v in words.get("screen", {}).items()})
    return frozenset(fillers), numbers, screens


def _strip(text: str) -> str:
    fillers = _vocab()[0]
    return " ".join(w for w in _clean(text).split() if w not in fillers)


SLOT = {"number": r"(?P<number>\S+)", "screen": r"(?P<screen>\S+(?: wali| वाली| વાળી)?)", "app": r"(?P<app>.+?)"}


@lru_cache(maxsize=1)
def _patterns() -> list[tuple[re.Pattern, str, str]]:
    """(pattern, action, fixed target) for every phrase; phrases without an
    app name first, so "switch to dark mode" is dark mode, not an app."""
    found = []
    for data in phrase_files().values():
        for action, phrases in data.get("actions", {}).items():
            if action in RAW:
                continue
            for p in phrases:
                text, target = (p[0], p[1]) if isinstance(p, list) else (p, "")
                parts = []
                for w in _strip(text).split():
                    m = re.fullmatch(r"\{(\w+)\}", w)
                    parts.append(SLOT[m.group(1)] if m else re.escape(w))
                if parts:
                    found.append((re.compile(" ".join(parts)), action, target))
    found.sort(key=lambda f: "(?P<app>" in f[0].pattern)
    return found


# the Google search phrases, said of YouTube: "search X on youtube", "youtube pe X search karo"
YOUTUBE = (("google", "youtube"), ("गूगल", "यूट्यूब"), ("ગૂગલ", "યુટ્યુબ"))
# "YouTube par hi sab": what follows the site's name is grammar ("on", "in"), so these are not words to search for
NOT_A_QUERY = re.compile(r"(?:par|pe|per|mein|me|ma|पर|पे|में|मे|પર|માં|ko|को|ને)(?!\S)")
YOUTUBE_MORE = ("search youtube for {query}", "find {query} on youtube", "look up {query} on youtube")  # not "play": that needs a click


@lru_cache(maxsize=4)
def _open_patterns(action: str = "open_app") -> tuple[re.Pattern, ...]:
    """Only boundary politeness is optional; never strip words inside a target."""
    def optional(words):
        alternatives = "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
        return rf"(?:(?:{alternatives}) )*" if alternatives else ""

    found = []
    for data in phrase_files().values():
        polite = data.get("open_polite", {})
        prefix = optional(polite.get("leading", []))
        endings = "|".join(re.escape(w) for w in sorted(polite.get("trailing", []), key=len, reverse=True))
        trailing = rf"(?: (?:{endings}))*" if endings else ""
        article = optional(polite.get("article", []))
        phrases = data.get("actions", {}).get("web_search" if action == "youtube_search" else action, [])
        if action == "youtube_search":
            phrases = [_on_youtube(p) for p in phrases if _on_youtube(p) != p] + list(YOUTUBE_MORE)
        for phrase in phrases:
            body = re.escape(phrase).replace(re.escape("{app}"), article + "(?P<app>.+?)")
            body = body.replace(re.escape("{query}"), "(?P<query>.+?)")
            found.append(re.compile(prefix + body + trailing))
    return tuple(found)


def _on_youtube(phrase: str) -> str:
    for google, youtube in YOUTUBE:
        phrase = phrase.replace(google, youtube)
    return phrase


def _instant(text: str) -> Reflex | None:
    # Opening must preserve the entire request: stripping fillers can hide a second task.
    from . import open_app, web

    raw = " ".join(unicodedata.normalize("NFC", text).casefold().strip().rstrip(".!?,\u0964\u0965\u061f\u06d4 ").split())
    for action in ("new_window", "open_app"):
        for pattern in _open_patterns(action):
            m = pattern.fullmatch(raw)
            if m and TAB.search(m["app"]):
                continue  # "open a new tab" is a key press, not an app
            if m:
                app = open_app.resolve(m["app"])
                if app is not None:
                    why = f"open app {app.display_name}" if action == "open_app" else f"new {app.display_name} window"
                    return Reflex("instant", why=why, action=action, target=app.name)
                key = web.site(m["app"]) if action == "open_app" and LOCAL_SITES else ""
                if key:  # not an installed app, but a well-known site: "open YouTube"
                    return Reflex("instant", why=f"open {web.SITES[key][1]}", action="open_site", target=key)
    # the phrase that explains the most words wins: "google ma X search karo", not "google" + the rest
    queries = [m["query"] for m in (p.fullmatch(raw) for p in _open_patterns("web_search")) if m]
    if queries:
        query = re.sub(r"^(?:about|for) ", "", min(queries, key=len))
        if query and not NOT_A_QUERY.match(query) and len(query.split()) <= MAX_QUERY_WORDS and not SECOND_STEP.search(query):
            return Reflex("instant", why=f"search Google for {query}", action="web_search", target=query)
    found = [m["query"] for m in (p.fullmatch(raw) for p in _open_patterns("youtube_search")) if m] if LOCAL_SITES else []
    if found:  # "search X on youtube": its results page, with no model call
        query = re.sub(r"^(?:about|for) ", "", min(found, key=len))
        if query and not NOT_A_QUERY.match(query) and len(query.split()) <= MAX_QUERY_WORDS and not SECOND_STEP.search(query):
            return Reflex("instant", why=f"search YouTube for {query}", action="youtube_search", target=query)
    t = _strip(text)
    if not t or len(t.split()) > MAX_WORDS:
        return None
    _, numbers, screens = _vocab()
    for pattern, action, target in _patterns():
        m = pattern.fullmatch(t)
        if not m:
            continue
        slots = m.groupdict()
        if slots.get("number") is not None:
            target = numbers.get(slots["number"], "")
            if not target:
                continue
        if slots.get("screen") is not None:
            word = slots["screen"]
            target = screens.get(word) or screens.get(word.split()[0], "")
            if not target:
                continue
        if slots.get("app") is not None:
            app = slots["app"].strip()
            if len(app.split()) > 3 or re.search(r"\w\.\w|[/\\:@]", text):
                continue  # a web address or a long description: the agent's job
            target = app
        why = action.replace("_", " ") + (f" {target}" if target else "")
        return Reflex("instant", why=why, action=action, target=target)
    return None


# "where is Save?": point at the control with no model call (idea from BUA Dive's "show me where")
WHERE = [re.compile(p) for p in (
    r"^(?:(?:can you |please )?show me )?where(?:'s| is| are) (?:the |my )?(?P<name>.+?)$",
    r"^(?:(?:can you |please )?show me )?where (?:the |my )?(?P<name>.+?) (?:is|are)$",
    r"^where (?:can|do) i (?:find|see|click) (?:the |my )?(?P<name>.+?)$",
    r"^(?:point (?:to|at)|show me) (?:the |my )?(?P<name>.+?) (?:button|option|menu|icon|tab|box)$",
    r"^(?P<name>.+?) (?:kahan|kahaan|kaha|kidhar) (?:hai|he|h)$",
    r"^(?P<name>.+?) (?:कहाँ|कहां|कहा|किधर) (?:है|हैं)$",
    r"^(?P<name>.+?) (?:kya|kyan|kyaa|kyaan) (?:che|chhe|6e)$",
    r"^(?P<name>.+?) (?:ક્યાં|કયાં|ક્યા) છે$",
)]
WHERE_WORDS = 4  # longer than this is a question for the agent
LOCAL_WHERE = os.environ.get("FLITLI_LOCAL_WHERE", "1") != "0"
LOCAL_SITES = os.environ.get("FLITLI_LOCAL_SITES", "1") != "0"  # "open YouTube" with no model call


def where(text: str) -> str:
    """The name in "where is the Save button?" ("save button"), or ""."""
    if not LOCAL_WHERE:
        return ""
    raw = " ".join(unicodedata.normalize("NFC", text or "").casefold().strip().rstrip(".!?,\u0964\u0965\u061f ").split())
    for pattern in WHERE:
        m = pattern.match(raw)
        if m:
            name = m["name"].strip(" \"'“”‘’")
            if name and len(name.split()) <= WHERE_WORDS and not re.search(r"\b(?:i|you|we|it|this|that)\b", name):
                return name
    return ""


def match(text: str) -> Reflex | None:
    """A reflex for `text`, or None when it needs the agent."""
    name = where(text)
    if name:
        return Reflex("where", why=f"show where {name} is", target=name)
    t = _clean(text)
    words = t.split()
    if not words:
        return None
    if len(words) > 5:
        return _instant(text)
    if any(w in SCROLL for w in words) or (len(words) <= 2 and words[0] in DOWN + UP):
        rest = [w for w in words if w not in SCROLL and w not in SCROLL_DO]
        if rest and all(w in SCROLL_DOWN for w in rest):
            return Reflex("scroll", amount=-5, why="scroll down")
        if rest and all(w in SCROLL_UP for w in rest):
            return Reflex("scroll", amount=5, why="scroll up")
        return None
    if words[0] in PRESS or words[-1] in PRESS:
        combo = "+".join(KEY_WORDS.get(w, w) for w in words if w not in PRESS and w != "+").replace("++", "+")
        combo = combo.replace("control", "ctrl").replace("escape", "esc")
        if combo not in SAFE_KEYS:
            return None
        try:
            key_codes(combo)
        except ValueError:
            return None
        return Reflex("key", keys=combo, why=f"press {combo}")
    return _instant(text)


# may run on the live text, before the final one: easy to take back, and no harm if more words follow
EARLY_KEYS = frozenset({"home", "end", "pageup", "pagedown", "up", "down", "left", "right"})
EARLY_ACTIONS = frozenset({"maximize", "restore", "minimize", "snap_left", "snap_right", "zoom_in", "zoom_out", "zoom_reset",
                           "volume_up", "volume_down", "brightness_up", "brightness_down"})


def early(text: str) -> Reflex | None:
    """match(), for words that may still change: only what is safe to have done."""
    r = match(text)
    if r is None or r.kind == "where" or r.kind == "key" and r.keys not in EARLY_KEYS or r.kind == "instant" and r.action not in EARLY_ACTIONS:
        return None
    return r


# words that join a second step to the first: "open YouTube and find ...", "notepad kholo aur ...", "notepad kholo ane ..."
THEN = re.compile(r"(?:^|\s)(?:and then|and|then|aur phir|aur fir|aur|phir|fir|ane pachhi|ane pachi|ane|pachhi|pachi"
                  r"|और फिर|और|फिर|અને પછી|અને|પછી)(?=\s)", re.I)


def early_open(text: str) -> Reflex | None:
    """While they are still talking: the first step of the live text, when it
    is "open <app>" and they have gone on past it ("open Notepad and type
    ..."), so the app can open while the rest is said (idea from BUA Dive's
    steering every few words). None for anything else."""
    m = THEN.search(text or "")
    if m is None or not text[m.end():].split():
        return None  # no second step begun yet: the app's name may not be over
    first = text[:m.start()].strip()
    if not first:
        return None
    r = _instant(first)
    return r if r is not None and r.kind == "instant" and r.action in ("open_app", "open_site") else None


def format_plan(r: Reflex, step: int = 1) -> str:
    """Format a matched reflex as a numbered dry-run plan step."""
    if r.kind == "scroll":
        direction = "up" if r.amount > 0 else "down"
        return f"{step}. scroll {direction} ({r.amount:+d})"
    if r.kind == "instant":
        return f"{step}. instant {r.why}"
    if r.kind == "where":
        return f"{step}. point at {r.target}"
    return f"{step}. key {r.keys} ({r.why})"
