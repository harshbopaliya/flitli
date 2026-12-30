"""The front window as data: its buttons, fields and menus, from Windows UI
Automation (the list screen readers use).

The model reads a short numbered list instead of hunting for pixels, and
answers "click #12"; Flitli clicks the centre of #12's box exactly:

    #12 Button "Save" @(840,64)
    #13 Edit "Search" @(270,64) focused value="hello"

One cross-process call (FindAllBuildCache) fetches every element with its
properties, so a snapshot takes tens of milliseconds for most apps. Apps that
draw everything themselves (games, canvases) give an empty or poor list;
then the model gets a screenshot instead.
"""

from __future__ import annotations

import sys
import threading
import time
from dataclasses import dataclass, field, replace
from typing import Callable

MAX_ITEMS = 150
NAME_CHARS = 60
READ_WAIT_S = 3.0  # longest wait for a control list; a hung app then gets a screenshot instead
CACHE_S = 10.0  # reuse a snapshot at most this long while nothing changed

# UI Automation ids
TYPES = {
    50000: "Button", 50002: "CheckBox", 50003: "ComboBox", 50004: "Edit", 50005: "Link",
    50007: "ListItem", 50008: "List", 50009: "Menu", 50010: "MenuBar", 50011: "MenuItem",
    50013: "RadioButton", 50015: "Slider", 50018: "Tab", 50019: "TabItem", 50020: "Text",
    50023: "Tree", 50024: "TreeItem", 50030: "Document", 50031: "SplitButton", 50033: "Pane",
    50025: "Custom", 50026: "Group", 50032: "Window", 50037: "TitleBar", 50021: "ToolBar",
    50034: "Header", 50035: "HeaderItem", 50036: "Table", 50029: "DataItem", 50028: "DataGrid",
}
ACTIONABLE = {"Button", "CheckBox", "ComboBox", "Edit", "Link", "ListItem", "MenuItem", "RadioButton",
              "Slider", "TabItem", "TreeItem", "Document", "SplitButton", "HeaderItem", "DataItem"}
P_RECT, P_FOCUS, P_TYPE, P_NAME, P_ENABLED, P_OFFSCREEN, P_PASSWORD, P_VALUE, P_AUTO_ID = (
    30001, 30008, 30003, 30005, 30010, 30022, 30019, 30045, 30011)
FRAME_IDS = {"Minimize", "Maximize", "Restore", "Close", "Minimize-Restore", "Maximize-Restore"}  # never translated
POPUPS = {"#32768", "ComboLBox", "Xaml_WindowedPopupClass", "Microsoft.UI.Content.PopupWindowSiteBridge",
          "Net UI Tool Window"}  # open menus and lists: windows of their own, not part of the front window


@dataclass
class Element:
    id: int
    kind: str
    name: str
    box: tuple[int, int, int, int]  # left, top, width, height in screen pixels
    focused: bool = False
    enabled: bool = True
    value: str = ""
    password: bool = False
    frame: bool = False  # minimise, maximise or close, on the window's own frame

    @property
    def centre(self) -> tuple[int, int]:
        x, y, w, h = self.box
        return x + w // 2, y + h // 2


@dataclass
class Snapshot:
    title: str
    items: list[Element]
    windows: list[str] = field(default_factory=list)  # other open windows, front first
    hwnd: int = 0  # the front window's handle, 0 when unknown

    def find(self, id_: int) -> Element | None:
        return next((e for e in self.items if e.id == id_), None)

    @property
    def useful(self) -> bool:
        """Enough named controls to act without a picture."""
        return sum(1 for e in self.items if e.kind in ACTIONABLE and e.name) >= 5

    @property
    def usable(self) -> bool:
        """Enough to work from the screen JSON without a picture. A small dialog
        with one real button is; a page or canvas that lists nothing is not."""
        named = [e for e in self.items if e.kind in ACTIONABLE and e.name and not e.frame]
        if sum(e.kind == "MenuItem" for e in named) == 1:  # the frame's own System menu
            named = [e for e in named if e.kind != "MenuItem"]
        page = any(e.kind == "Document" for e in self.items)
        return len(named) >= (5 if page else 1)

    def to_text(self, to_picture=None) -> str:
        """One line per element. `to_picture(x, y)` maps screen pixels to the
        screenshot's pixels, so positions match the picture when one is sent."""
        lines = []
        if self.windows:
            lines.append("Open windows: " + "; ".join(f'"{w}"' for w in self.windows))
        lines.append(f'Front window: "{self.title}"')
        lines.extend(line(e, to_picture) for e in self.items)
        return "\n".join(lines)

    def copy(self) -> "Snapshot":
        return Snapshot(self.title, [replace(e) for e in self.items], list(self.windows), self.hwnd)


def line(e: Element, to_picture=None) -> str:
    x, y = e.centre
    if to_picture:
        x, y = to_picture(x, y)
    text = f'#{e.id} {e.kind} "{e.name}" @({x:.0f},{y:.0f})'
    if e.focused:
        text += " focused"
    if not e.enabled:
        text += " disabled"
    if e.value:
        text += f' value="{e.value}"'
    return text


class Numbering:
    """Keeps each control's #number from turn to turn while the front window
    stays the same, so the model can be sent only what changed. A control
    keeps its number when it is found again with the same kind, name and box;
    the same kind and box (renamed); or the same kind and name (moved).
    New controls get new numbers; numbers of gone controls are not reused."""

    def __init__(self) -> None:
        self.window: object = None
        self.last: Snapshot | None = None
        self.next = 1

    def apply(self, snap: Snapshot) -> Snapshot | None:
        """Renumber `snap` in place; returns the previous turn's snapshot when
        the window is the same (its numbers still hold), else None."""
        window = snap.hwnd or snap.title
        before = self.last if window == self.window else None
        if before is None:
            self.window = window
            for i, e in enumerate(snap.items, 1):
                e.id = i
            self.next = len(snap.items) + 1
        else:
            ids: list[int | None] = [None] * len(snap.items)
            used: set[int] = set()
            for key in (lambda e: (e.kind, e.name, e.box), lambda e: (e.kind, e.box),
                        lambda e: (e.kind, e.name) if e.name else None):
                old: dict = {}
                for o in before.items:
                    if o.id not in used and key(o) is not None:
                        old.setdefault(key(o), []).append(o)
                for i, e in enumerate(snap.items):
                    found = old.get(key(e)) if ids[i] is None and key(e) is not None else None
                    if found:
                        o = found.pop(0)
                        ids[i] = o.id
                        used.add(o.id)
            for i, e in enumerate(snap.items):
                if ids[i] is None:
                    ids[i] = self.next
                    self.next += 1
                e.id = ids[i]
        self.last = snap.copy()
        return before


def changes(before: Snapshot, after: Snapshot, to_picture=None) -> str:
    """What changed between two numbered snapshots of one window, one line each:
    + a new control, ~ a changed one (shown in full), - the numbers now gone."""
    old = {e.id: line(e, to_picture) for e in before.items}
    lines = []
    if after.title != before.title:
        lines.append(f'Front window now: "{after.title}"')
    if after.windows != before.windows:
        lines.append("Open windows now: " + ("; ".join(f'"{w}"' for w in after.windows) or "none"))
    now = set()
    for e in after.items:
        now.add(e.id)
        text = line(e, to_picture)
        if e.id not in old:
            lines.append("+ " + text)
        elif old[e.id] != text:
            lines.append("~ " + text)
    gone = [f"#{e.id}" for e in before.items if e.id not in now]
    if gone:
        lines.append("- gone: " + " ".join(gone))
    return "\n".join(lines) or "(no change)"


def patch(snap: Snapshot, updated: list[Element]) -> Snapshot | None:
    """Apply controls that changed (a UI Automation property event: a new
    name, value, focus or enabled state) to a numbered snapshot, without
    reading the window again. Each keeps its #number; the others are
    untouched. A control is found by kind and box, else by kind and name.
    None when one can't be found or anything moved: then read afresh."""
    out = snap.copy()
    for new in updated:
        match = next((e for e in out.items if e.kind == new.kind and e.box == new.box), None)
        if match is None and new.name:
            match = next((e for e in out.items if e.kind == new.kind and e.name == new.name), None)
        if match is None or match.box != new.box:
            return None
        match.name, match.value = clip(new.name), "" if new.password else clip(new.value, 40)
        match.focused, match.enabled, match.password = new.focused, new.enabled, new.password
        if new.focused:  # one control has the focus
            for e in out.items:
                if e is not match:
                    e.focused = False
    return out


def clip(text: str, n: int = NAME_CHARS) -> str:
    text = " ".join(str(text or "").split()).replace('"', "'")
    return text if len(text) <= n else text[: n - 1] + "…"


def pick(raw: list[dict], most: int = MAX_ITEMS, chars: int = 0) -> list[Element]:
    """Keep what is worth showing: visible, sized, and either actionable or
    named text; actionable and focused ones first, then in screen order.
    `chars`: keep this much of each name and value, for reading a window's text.
    `raw` items: kind, name, box, focused, enabled, offscreen, password, value."""
    keep = []
    for r in raw:
        x, y, w, h = r["box"]
        if r.get("offscreen") or w < 3 or h < 3:
            continue
        kind = r["kind"]
        if kind not in ACTIONABLE and not (kind == "Text" and r.get("name")):
            continue
        keep.append(r)
    keep.sort(key=lambda r: (not r.get("focused"), r["kind"] not in ACTIONABLE, r["box"][1] // 20, r["box"][0]))
    out = []
    for i, r in enumerate(keep[:most], 1):
        value = "" if r.get("password") else clip(r.get("value", ""), chars or 40)
        out.append(Element(i, r["kind"], clip(r.get("name", ""), chars or NAME_CHARS), tuple(int(v) for v in r["box"]),
                           bool(r.get("focused")), r.get("enabled", True) is not False, value,
                           bool(r.get("password")), bool(r.get("frame"))))
    out.sort(key=lambda e: (e.box[1] // 20, e.box[0]))
    for i, e in enumerate(out, 1):  # numbers follow reading order: top to bottom, left to right
        e.id = i
    return out


class Reader:  # pragma: no cover - needs Windows
    """Reads the foreground window's elements. Create it on the thread that
    uses it (COM objects belong to one thread)."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("reading app controls works on Windows")
        import comtypes
        import comtypes.client

        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        except OSError:  # this thread already set up COM (comtypes does it on import)
            pass
        self.uia_mod = comtypes.client.GetModule("UIAutomationCore.dll")
        self.uia = comtypes.client.CreateObject(self.uia_mod.CUIAutomation, interface=self.uia_mod.IUIAutomation)
        cache = self.uia.CreateCacheRequest()
        for prop in (P_RECT, P_FOCUS, P_TYPE, P_NAME, P_ENABLED, P_OFFSCREEN, P_PASSWORD, P_VALUE, P_AUTO_ID):
            cache.AddProperty(prop)
        self.cache = cache
        self.condition = self.uia.ControlViewCondition
        self.walker = self.uia.ControlViewWalker

    def snapshot(self, most: int = MAX_ITEMS, of: int = 0) -> Snapshot:
        """The front window's controls, or those of the window `of`."""
        import ctypes

        from .windows import listing

        hwnd = of or ctypes.windll.user32.GetForegroundWindow()
        others = [] if of else [w.line for w in listing() if w.hwnd != hwnd]
        if not hwnd:
            return Snapshot("", [], others)
        title = ctypes.create_unicode_buffer(256)
        ctypes.windll.user32.GetWindowTextW(hwnd, title, 256)
        try:
            raw = self._controls(hwnd)
        except Exception:
            return Snapshot(title.value, [], others)
        for popup in open_popups(hwnd):  # an open menu or drop-down list
            try:
                raw.extend(self._controls(popup))
            except Exception:
                continue
        return Snapshot(clip(title.value, 80), pick(raw, 400, 300) if of else pick(raw, most), others, int(hwnd))


    def _controls(self, hwnd: int) -> list[dict]:
        root = self.uia.ElementFromHandle(hwnd)
        found = root.FindAllBuildCache(4, self.condition, self.cache)  # 4 = descendants
        raw = []
        for i in range(min(found.Length, 2000)):
            el = found.GetElement(i)
            try:
                raw.append(self._raw(el))
            except Exception:
                continue
        return raw

    @staticmethod
    def _raw(el) -> dict:
        kind = TYPES.get(el.GetCachedPropertyValue(P_TYPE), "")
        rect = el.GetCachedPropertyValue(P_RECT)  # (left, top, width, height)
        return {
            "kind": kind, "name": el.GetCachedPropertyValue(P_NAME) or "",
            "box": tuple(rect) if rect else (0, 0, 0, 0),
            "focused": el.GetCachedPropertyValue(P_FOCUS),
            "enabled": el.GetCachedPropertyValue(P_ENABLED),
            "offscreen": el.GetCachedPropertyValue(P_OFFSCREEN),
            "password": el.GetCachedPropertyValue(P_PASSWORD),
            "value": el.GetCachedPropertyValue(P_VALUE) or "",
            "frame": kind == "Button" and el.GetCachedPropertyValue(P_AUTO_ID) in FRAME_IDS,
        }

    def at(self, x: int, y: int, up: int = 6) -> list[Element]:
        """The control at a place on the screen and those around it, innermost
        first: a few milliseconds, where a whole window can take a second."""
        from ctypes import wintypes

        el = self.uia.ElementFromPointBuildCache(wintypes.POINT(int(x), int(y)), self.cache)
        found = []
        while el and len(found) < up:
            found.extend(pick([self._raw(el)], 1))
            el = self.walker.GetParentElementBuildCache(el, self.cache)
        return found


def open_popups(hwnd: int) -> list[int]:  # pragma: no cover - needs Windows
    """Open menus and drop-down lists of the program that owns `hwnd`."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32

    def pid(h) -> int:
        out = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(h), ctypes.byref(out))
        return out.value

    mine, found = pid(hwnd), []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(h, _):
        if user32.IsWindowVisible(h):
            name = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(h, name, 64)
            if name.value in POPUPS and h != hwnd and pid(h) == mine:
                found.append(h)
        return True

    user32.EnumWindows(each, 0)
    return found


def foreground() -> int:
    """The front window's handle (0 when unknown or not on Windows). Cheap,
    and safe from any thread: no COM."""
    if sys.platform != "win32":
        return 0
    import ctypes

    try:
        return int(ctypes.windll.user32.GetForegroundWindow() or 0)
    except Exception:  # pragma: no cover
        return 0


def foreground_title() -> str:  # pragma: no cover - needs Windows
    """Title of the current foreground window, or "" if unavailable."""
    hwnd = foreground()
    if not hwnd or sys.platform != "win32":
        return ""
    import ctypes

    try:
        user32 = ctypes.windll.user32
        n = user32.GetWindowTextLengthW(hwnd)
        if not n:
            return ""
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        return buf.value or ""
    except Exception:
        return ""


def _same(a: tuple, b: tuple) -> bool:
    """Two (step count, screen fingerprint) keys describe the same screen."""
    from .watch import changed

    if a[0] != b[0]:
        return False
    if a[1] == b[1]:
        return True
    return bool(a[1]) and bool(b[1]) and changed(a[1], b[1]) == 0


class Perception:
    """Reads the front window's controls on a thread of its own, so the next
    snapshot is usually ready before the agent asks for it, and keeps the last
    one while nothing has changed.

    Snapshots are keyed by (steps done, screen fingerprint) and the front
    window's handle: any step, any visible change or another front window
    means a fresh read. The reader is made on the worker thread (COM objects
    belong to the thread that made them) and only ever used there."""

    def __init__(self, factory: Callable, window: Callable[[], int] = foreground,
                 wait_s: float = READ_WAIT_S, max_age: float = CACHE_S) -> None:
        self.factory, self.window, self.wait_s, self.max_age = factory, window, wait_s, max_age
        self._cond = threading.Condition()
        self._ok: bool | None = None  # None until the reader is made (or failed)
        self._want: tuple | None = None  # the key to read next
        self._busy: tuple | None = None  # the key being read now
        self._have: tuple | None = None  # (key, snapshot, read at)
        self._dirty = False
        self._stop = False
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="flitli-controls", daemon=True)
            self._thread.start()

    def close(self) -> None:
        """Stop the worker; never waits for a read that is stuck in a hung app."""
        with self._cond:
            self._stop = True
            self._cond.notify_all()

    def patch(self, updated: list[Element]) -> bool:
        """A UI Automation property event: update the cached controls in
        place, so the next turn needs no re-read and only those controls show
        as changed. Falls back to a full re-read (mark_dirty) when they can't
        be matched. Safe from any thread; True when patched."""
        with self._cond:
            if self._have is None or self._have[1] is None:
                return False
            key, snap, at = self._have
            fixed = patch(snap, updated)
            if fixed is None:
                self._dirty = True
                return False
            self._have = (key, fixed, at)
            return True

    def mark_dirty(self) -> None:
        """The screen changed in a way the fingerprint may miss: read afresh next time.
        Safe to call from any thread (for example a UI Automation event)."""
        with self._cond:
            self._dirty = True

    def _loop(self) -> None:
        try:
            reader = self.factory()
        except Exception:  # no control list: the agent works from screenshots
            reader = None
        with self._cond:
            self._ok = reader is not None
            self._cond.notify_all()
        if reader is None:
            return
        while True:
            with self._cond:
                while self._want is None and not self._stop:
                    self._cond.wait()
                if self._stop:
                    return
                key, self._want, self._busy = self._want, None, self._want
                self._dirty = False
            try:
                snap = reader.snapshot()
            except Exception:
                snap = None
            with self._cond:
                self._have, self._busy = (key, snap, time.monotonic()), None
                self._cond.notify_all()

    def _fresh(self, key: tuple) -> bool:
        if self._have is None or self._dirty:
            return False
        have, snap, at = self._have
        if snap is None or not _same(have, key) or time.monotonic() - at > self.max_age:
            return False
        return not snap.hwnd or snap.hwnd == self.window()

    def prefetch(self, key: tuple) -> None:
        """Start reading for `key` now, unless that read is done or under way."""
        with self._cond:
            if self._stop or self._ok is False or self._fresh(key):
                return
            if self._busy is not None and _same(self._busy, key):
                return
            self._want = key
            self._cond.notify_all()

    def get(self, key: tuple) -> tuple[Snapshot | None, str]:
        """The controls for `key` and how they were got: "hit" (ready before
        asked), "early" (the read had started before asked), "miss" (read now),
        "slow" (no answer in time) or "none" (no control list here)."""
        end = time.monotonic() + self.wait_s
        with self._cond:
            while self._ok is None and time.monotonic() < end:
                self._cond.wait(end - time.monotonic())
            if not self._ok:
                return None, "none"
            if self._fresh(key):
                return self._have[1], "hit"
            busy = self._busy is not None and _same(self._busy, key)
            started = busy or (self._want is not None and _same(self._want, key))
            if not busy:
                self._want = key
                self._cond.notify_all()
            while self._want is not None or self._busy is not None:  # until our read is done
                left = end - time.monotonic()
                if left <= 0:
                    return None, "slow"
                self._cond.wait(left)
            return self._have[1] if self._have else None, "early" if started else "miss"


def open_windows() -> list[tuple[int, str]]:  # pragma: no cover - needs Windows
    """Visible top-level windows with a title, front to back (Flitli's own left out)."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found: list[tuple[int, str]] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, 4):  # 4 = owner: skip dialogs' owners' tools
            return True
        if user32.GetWindowLongW(hwnd, -20) & 0x80:  # tool windows (floating bars, Flitli's own)
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n:
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            title = clip(buf.value, 60)
            if title and title not in ("Program Manager", "Flitli") and not title.startswith("Flitli"):
                found.append((hwnd, title))
        return True

    user32.EnumWindows(each, 0)
    return found


def front_window(hwnd: int) -> None:  # pragma: no cover - needs Windows
    import ctypes

    user32 = ctypes.windll.user32
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # restore
    if user32.GetForegroundWindow() == hwnd:
        return
    user32.keybd_event(0x12, 0, 0, 0)  # a tap of Alt lets this process change the front window
    user32.keybd_event(0x12, 0, 2, 0)
    user32.SetForegroundWindow(hwnd)


def bring_to_front(name: str) -> str | None:  # pragma: no cover - needs Windows
    """Bring a window to the front: the one with this number ("w2", or its
    whole line from "open"), else the first whose title contains `name`.
    Returns its title, or None when no window matches."""
    from .windows import hwnd_of

    want, meant = name.lower().strip(), hwnd_of(name)
    for hwnd, title in open_windows():
        if hwnd == meant if meant else want and want in title.lower():
            front_window(hwnd)
            return title
    return None


def find_named(snap: Snapshot | None, name: str) -> Element | None:
    """The one control whose name is `name` ("where is Save?"), or that holds
    it; None when no control or more than one fits, so the agent decides. A
    name in Devanagari or Gujarati script is also tried in Latin letters."""
    if snap is None or not name.strip():
        return None
    from .open_app import _latin

    wanted = [name.casefold().strip()]
    latin = _latin(wanted[0])
    if latin and latin != wanted[0] and len(latin) >= 3:
        wanted.append(latin)
    for word in (" button", " option", " menu", " icon", " tab", " box"):
        if wanted[0].endswith(word):
            wanted.append(wanted[0][: -len(word)].strip())
    items = [e for e in snap.items if e.name and not e.password and not e.frame]
    for want in wanted:
        exact = [e for e in items if e.name.casefold().strip() == want]
        if len(exact) == 1:
            return exact[0]
        if exact:
            return None
        holding = [e for e in items if want in e.name.casefold()]
        if len(holding) == 1:
            return holding[0]
        if holding:
            return None
    return None
