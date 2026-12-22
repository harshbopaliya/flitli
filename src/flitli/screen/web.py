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


def search(query: str, in_tab=_in_tab, opener=_open) -> str:
    """Search Google for `query`; returns where it went."""
    if not query.strip():
        raise ValueError("nothing to search for")
    url = search_url(query)
    if in_tab(url):
        return "in your Google tab"
    opener(url)
    return "in a new tab"
