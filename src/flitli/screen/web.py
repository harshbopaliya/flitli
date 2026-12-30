"""A Google search, done directly: in the Google tab that is open, else in a
new tab of the person's own browser. No model works the page."""

from __future__ import annotations

import re
import sys
import time
from urllib.parse import quote_plus

BROWSERS = {"chrome", "msedge", "brave", "firefox", "opera", "vivaldi"}
GOOGLE_TAB = re.compile(r"^(?:Google|.+ - Google Search|New [Tt]ab)(?: and \d+ more pages?)?(?: - | — )")
MAX_QUERY = 200


def search_url(query: str) -> str:
    return "https://www.google.com/search?q=" + quote_plus(" ".join(query.split())[:MAX_QUERY])


def is_google_tab(title: str, process: str) -> bool:
    """The window's open tab is Google itself, its results or an empty tab."""
    return process.casefold() in BROWSERS and bool(GOOGLE_TAB.match(title.replace("\u200b", "")))


def _open(url: str) -> None:  # pragma: no cover - opens the browser
    import webbrowser

    webbrowser.open(url)


def _in_tab(url: str) -> bool:  # pragma: no cover - needs Windows
    """Go to `url` in an open Google tab. False when there is none, or its
    window did not come to the front: then nothing was typed anywhere."""
    if sys.platform != "win32":
        return False
    from .control import Windows
    from .elements import foreground, open_windows
    from .instant import Step, WindowsDesktop
    from .open_app import process_of

    hwnd = next((h for h, title in open_windows() if is_google_tab(title, process_of(h))), 0)
    if not hwnd:
        return False
    if foreground() != hwnd:
        WindowsDesktop().apply(Step("focus", hwnd=hwnd))
        end = time.monotonic() + 1.0
        while foreground() != hwnd:
            if time.monotonic() > end:
                return False
            time.sleep(0.03)
    hands = Windows()
    hands.press("ctrl+l")
    time.sleep(0.12)
    if foreground() != hwnd:
        return False
    hands.type_text(url, cps=2000)
    if foreground() != hwnd:
        return False
    hands.press("enter")
    return True


# Well-known sites that "open YouTube" opens with no model call (idea from BUA Dive's local
# command router): name -> (address, the site's name as its tabs show it in the window title).
SITES: dict[str, tuple[str, str]] = {
    "youtube": ("https://www.youtube.com/", "YouTube"),
    "gmail": ("https://mail.google.com/", "Gmail"),
    "google": ("https://www.google.com/", "Google"),
    "google maps": ("https://www.google.com/maps", "Google Maps"),
    "google drive": ("https://drive.google.com/", "Google Drive"),
    "google docs": ("https://docs.google.com/document/", "Google Docs"),
    "google sheets": ("https://docs.google.com/spreadsheets/", "Google Sheets"),
    "github": ("https://github.com/", "GitHub"),
    "linkedin": ("https://www.linkedin.com/", "LinkedIn"),
    "instagram": ("https://www.instagram.com/", "Instagram"),
    "facebook": ("https://www.facebook.com/", "Facebook"),
    "twitter": ("https://x.com/", "X"),
    "whatsapp": ("https://web.whatsapp.com/", "WhatsApp"),
    "chatgpt": ("https://chatgpt.com/", "ChatGPT"),
    "claude": ("https://claude.ai/", "Claude"),
    "gemini": ("https://gemini.google.com/", "Gemini"),
    "wikipedia": ("https://www.wikipedia.org/", "Wikipedia"),
    "amazon": ("https://www.amazon.in/", "Amazon"),
    "flipkart": ("https://www.flipkart.com/", "Flipkart"),
}
SITE_NAMES = {"you tube": "youtube", "utube": "youtube", "g mail": "gmail",
              "यूट्यूब": "youtube", "યુટ્યુબ": "youtube", "યૂટ્યૂબ": "youtube", "जीमेल": "gmail", "જીમેલ": "gmail",
              "गूगल": "google", "ગૂગલ": "google", "व्हाट्सएप": "whatsapp", "वॉट्सऐप": "whatsapp", "વોટ્સએપ": "whatsapp",
              "इंस्टाग्राम": "instagram", "ઇન્સ્ટાગ્રામ": "instagram", "फेसबुक": "facebook", "ફેસબુક": "facebook",
              "लिंक्डइन": "linkedin", "લિંક્ડઇન": "linkedin", "चैटजीपीटी": "chatgpt", "ચેટજીપીટી": "chatgpt",
              "google mail": "gmail", "gmail.com": "gmail", "youtube.com": "youtube", "github.com": "github",
              "x.com": "twitter", "whatsapp web": "whatsapp", "chat gpt": "chatgpt", "maps": "google maps",
              "google map": "google maps", "drive": "google drive", "linked in": "linkedin", "insta": "instagram"}


def site(name: str) -> str:
    """The SITES key for a spoken site name ("YouTube", "you tube", "यूट्यूब"), or ""."""
    said = " ".join((name or "").casefold().replace("’", "'").split()).strip(" .")
    for form in (said,):
        if form in SITES:
            return form
        if form in SITE_NAMES:
            return SITE_NAMES[form]
        if form.replace(" ", "") in SITES:
            return form.replace(" ", "")
    return ""


def _site_window(title: str) -> bool:  # pragma: no cover - needs Windows
    """Bring to the front a browser window whose open tab is that site. False when there is none."""
    if sys.platform != "win32":
        return False
    from .elements import open_windows
    from .instant import Step, WindowsDesktop
    from .open_app import process_of

    shows = re.compile(r"(?:^|\W)" + re.escape(title) + r"(?: - | — |$)")
    hwnd = next((h for h, t in open_windows() if process_of(h).casefold() in BROWSERS and shows.search(t)), 0)
    if not hwnd:
        return False
    WindowsDesktop().apply(Step("focus", hwnd=hwnd))
    return True


def open_site(key: str, in_window=_site_window, opener=_open) -> str:
    """Open a SITES site: its window when one shows it, else a new tab. Returns where."""
    url, title = SITES[key]
    if in_window(title):
        return "its open window"
    opener(url)
    return "a new tab"


def youtube(query: str, opener=_open) -> str:
    """YouTube's results for `query`, in a new tab of the person's browser."""
    if not query.strip():
        raise ValueError("nothing to search for")
    opener("https://www.youtube.com/results?search_query=" + quote_plus(" ".join(query.split())[:MAX_QUERY]))
    return "in a new tab"


def search(query: str, in_tab=_in_tab, opener=_open) -> str:
    """Search Google for `query`; returns where it went."""
    if not query.strip():
        raise ValueError("nothing to search for")
    url = search_url(query)
    if in_tab(url):
        return "in your Google tab"
    opener(url)
    return "in a new tab"
