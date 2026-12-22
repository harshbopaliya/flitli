"""Every open window: what it is, where it is, and which ones can be seen now.

People work with two or more windows side by side. Each window gets a short
name that stays the same while it is open (w1, w2, ...), so a task can say
which one it means even when two have the same title:

    w3: Budget - Excel (left)    w5: Bills - Excel (right)    w1: Inbox - Chrome (behind)

The doer's `window` action reads one without touching it, brings one to the
front, or puts some side by side. Reading needs no picture and no model.
"""

from __future__ import annotations

import json
import re
import sys
import threading
from dataclasses import dataclass
from typing import Callable, Iterable

from .monitors import Rect, monitor_for, overlap

MOST = 12
READ_CHARS = 5000
SEEN = 0.3  # a window with less than this part uncovered counts as behind the others
_ID = re.compile(r"^\W*w(\d+)\b", re.I)
_ids: dict[int, int] = {}  # window handle -> its number
_guard = threading.Lock()


@dataclass(frozen=True)
class Window:
    id: str
    hwnd: int
    title: str
    where: str  # left, right, top, bottom, middle, full, behind or minimized
    screen: int = 0  # the monitor's number when there are several, else 0

    @property
    def seen(self) -> bool:
        return self.where not in ("behind", "minimized")

    @property
    def line(self) -> str:
        return f"{self.id}: {self.title} ({self.where}{f', screen {self.screen}' if self.screen else ''})"


def number(hwnd: int) -> str:
    with _guard:
        return f"w{_ids.setdefault(int(hwnd), len(_ids) + 1)}"


def hwnd_of(name: str) -> int:
    """The window meant by "w3" or by a whole line like "w3: Budget - Excel (left)"; 0 when neither."""
    m = _ID.match(name or "")
    if not m:
        return 0
    with _guard:
        return next((h for h, n in _ids.items() if n == int(m.group(1))), 0)


def _fit(name: str, title: str) -> int:
    """How well a title fits a spoken name: 0 best, 9 not at all."""
    name, title = name.lower().strip(), title.lower().strip("●* ")
    if not name:
        return 9
    if name == title:
        return 0
    if title.endswith(f" {name}"):  # "Book1 - Excel" is Excel; "excel tips - Edge" is not
        return 1
    if title.startswith(name):
        return 2
    if name in title:
        return 3
    words = re.findall(r"\w+", name)
    return 4 if len(words) > 1 and all(w in title for w in words) else 9


def meant(name: str, wins, skip: Iterable[int] = ()):
    """The window a name means: its number, else the best fitting title, the
    frontmost first. "VS Code" also finds "Visual Studio Code". None: no such window."""
    name, skip = name.strip().strip("\"'"), set(skip)
    hwnd = hwnd_of(name)
    if hwnd:
        return next((w for w in wins if w.hwnd == hwnd), None)
    wins = [w for w in wins if w.hwnd not in skip]

    def best(called: str):
        fits = [(_fit(called, w.title), i) for i, w in enumerate(wins)]
        return min(fits, default=(9, 0))

    fit, i = best(name)
    if fit > 2:
        from .open_app import resolve

        try:
            app = resolve(name)
        except Exception:
            app = None
        if app is not None:
            fit, i = min((fit, i), best(app.display_name))
    return wins[i] if fit < 9 else None


def place(rect: Rect, work: Rect) -> str:
    """Where a window sits on its monitor, in a word."""
    left, top, w, h = rect
    wide, high = w / max(1, work[2]), h / max(1, work[3])
    x, y = (left + w / 2 - work[0]) / max(1, work[2]), (top + h / 2 - work[1]) / max(1, work[3])
    if wide >= 0.8 and high >= 0.8:
        return "full"
    if wide <= 0.7 and x < 0.42:
        return "left"
    if wide <= 0.7 and x > 0.58:
        return "right"
    if high <= 0.7 and y < 0.42:
        return "top"
    if high <= 0.7 and y > 0.58:
        return "bottom"
    return "middle"


def uncovered(rect: Rect, above: Iterable[Rect], n: int = 8) -> float:
    """The part of a window that no window in front of it hides (0 to 1)."""
    above = [a for a in above if overlap(rect, a)]
    if not above:
        return 1.0
    left, top, w, h = rect
    points = [(left + w * (i + 0.5) / n, top + h * (j + 0.5) / n) for i in range(n) for j in range(n)]
    free = sum(not any(l <= x < l + aw and t <= y < t + ah for l, t, aw, ah in above) for x, y in points)
    return free / len(points)


def describe(wins, monitors) -> list[Window]:
    """instant.Win windows, front to back, as Window rows in the same order."""
    out, above = [], []
    for w in wins[:MOST * 2]:
        m = monitor_for(monitors, w.rect) if monitors else None
        if w.state == "minimized":
            where = "minimized"
        elif uncovered(w.rect, above) < SEEN:
            where = "behind"
        else:
            where = "full" if w.state == "maximized" or m is None else place(w.rect, m.work)
        if w.state != "minimized":
            above.append(w.rect)
        out.append(Window(number(w.hwnd), w.hwnd, w.title, where,
                          m.index if m is not None and len(monitors) > 1 and where != "minimized" else 0))
    return out[:MOST]


def listing() -> list[Window]:  # pragma: no cover - needs Windows
    """The windows open now, front first (Flitli's own left out); [] where that can't be told."""
    if sys.platform != "win32":
        return []
    try:
        from .elements import open_windows
        from .instant import WindowsDesktop

        desk = WindowsDesktop()
        return describe([desk._win(h, t) for h, t in open_windows() if not desk._cloaked(h)], desk.monitors())
    except Exception:
        return []


def contents(snap) -> str:
    """What a window shows, for reading only: its text first, then the names
    of its buttons and the rest, with no numbers to click."""
    from .screen_json import shown

    said: dict[str, list[str]] = {"text": [], "field": [], "other": []}
    for e in shown(snap):
        if e.frame or not (e.name or e.value):
            continue
        group = "text" if e.kind in ("Text", "Document", "DataItem", "ListItem", "Link") else (
            "field" if e.kind in ("Edit", "ComboBox") else "other")
        said[group].append(f"{e.name}: {e.value}" if e.name and e.value and e.value != e.name else e.value or e.name)
    return json.dumps({"window": snap.title, **{k: v for k, v in said.items() if v}}, ensure_ascii=False,
                      separators=(",", ":"))


class Windows:
    """The doer's `window` action."""

    def __init__(self, live=None, private: Iterable[str] = (), list_: Callable[[], list[Window]] = listing,
                 desk=None, bring: Callable[[int], None] | None = None) -> None:
        self.live, self.private, self.list, self._desk, self._bring = live, tuple(private), list_, desk, bring

    def hidden(self, title: str) -> bool:
        from .redact import match_window_title

        return match_window_title(title, self.private) is not None

    def lines(self, most: int = MOST) -> list[str]:
        return [w.line for w in self.list() if not self.hidden(w.title)][:most]

    def _find(self, name: str) -> Window | None:
        wins = [w for w in self.list() if not self.hidden(w.title)]
        return next((w for w in wins if w.where == name.strip().lower()), None) or meant(name, wins)

    def run(self, arg: str) -> str:
        from ..hands.agent import split_args

        what, *names = split_args(arg) or ["list"]
        what = what.lower()
        if what == "list":
            return "\n".join(self.lines()) or "no windows are open"
        if what not in ("read", "front", "side") or not names:
            return 'could not do that: use window list, window read w2, window front w2 or window side w1 w2'
        found = []
        for name in names:
            w = self._find(name)
            if w is None:
                return f"could not find the window {name}. Open now:\n" + "\n".join(self.lines())
            if w not in found:
                found.append(w)
        if what == "read":
            return "\n".join(self._read(w) for w in found[:2])
        try:
            if what == "front":
                self._to_front(found[0].hwnd)
                return f"in front now: {found[0].title}"
            from .instant import do

            if len(found) < 2:
                return "could not put them side by side: name two to four windows"
            r = do("tile", ", ".join(w.id for w in found[:4]), self._desk)
            return r.said if r.ok else f"could not put them side by side: {r.said}"
        except Exception as exc:
            return f"could not move the window: {exc}"

    def _to_front(self, hwnd: int) -> None:
        from .elements import front_window

        (self._bring or front_window)(hwnd)

    def _read(self, w: Window) -> str:
        if w.title.endswith("- Excel"):  # its cells one by one take many seconds this way
            return f"could not read {w.title} here: use window front {w.id}, then excel read"
        snap = self.live.look(w.hwnd) if self.live is not None else None
        if snap is None or not snap.items:
            hint = " It is minimized: bring it to the front first." if w.where == "minimized" else ""
            return f"could not read {w.title}.{hint}"
        text = contents(snap)
        return text if len(text) <= READ_CHARS else text[:READ_CHARS] + "... [cut]"
