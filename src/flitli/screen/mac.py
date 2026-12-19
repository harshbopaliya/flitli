"""macOS: mouse and keyboard through Quartz events, and the front window's
controls from the Accessibility API, the list VoiceOver uses. Needs pyobjc
(part of the `screen` extra on a Mac).

The person must allow it once, in System Settings > Privacy & Security:
Accessibility (to click, type and read controls) and Screen Recording (for
screenshots). `problem()` says so in plain words when it is missing.
Places are in points, which is what both events and Accessibility use.
"""

from __future__ import annotations

import os
import subprocess
import time

from .control import Hands
from .elements import MAX_ITEMS, Snapshot, clip, pick

# Accessibility role -> the kind names the model already knows
ROLES = {
    "AXButton": "Button", "AXPopUpButton": "ComboBox", "AXMenuButton": "Button", "AXDisclosureTriangle": "Button",
    "AXCheckBox": "CheckBox", "AXRadioButton": "RadioButton", "AXComboBox": "ComboBox", "AXTextField": "Edit",
    "AXTextArea": "Edit", "AXSearchField": "Edit", "AXLink": "Link", "AXMenuItem": "MenuItem",
    "AXMenuBarItem": "MenuItem", "AXSlider": "Slider", "AXIncrementor": "Slider", "AXCell": "DataItem",
    "AXRow": "ListItem", "AXImage": "Image", "AXStaticText": "Text", "AXHeading": "Text", "AXWebArea": "Document",
}
ATTRIBUTES = ("AXRole", "AXSubrole", "AXTitle", "AXDescription", "AXValue", "AXPosition", "AXSize", "AXEnabled",
              "AXFocused", "AXChildren", "AXHelp", "AXPlaceholderValue")
VALUED = {"Edit", "ComboBox", "Slider", "CheckBox"}
MAX_NODES = 2000
READ_S = 2.0  # stop walking after this long; what was found so far is used

# Virtual key codes of a Mac keyboard (they name places on the US layout)
KEYS = {
    "enter": 36, "return": 36, "tab": 48, "space": 49, "backspace": 51, "esc": 53, "escape": 53,
    "delete": 117, "del": 117, "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
    "left": 123, "right": 124, "down": 125, "up": 126, "minus": 27, "plus": 24, "-": 27, "=": 24, ",": 43, ".": 47,
    "/": 44, ";": 41, "'": 39, "[": 33, "]": 30, "\\": 42, "`": 50,
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12, "w": 13,
    "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "9": 25, "7": 26,
    "8": 28, "0": 29, "o": 31, "u": 32, "i": 34, "p": 35, "l": 37, "j": 38, "k": 40, "n": 45, "m": 46,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100, "f9": 101, "f10": 109,
    "f11": 103, "f12": 111,
}
# name -> (key code, the flag it sets on the keys pressed with it)
MODIFIERS = {
    "cmd": (55, 0x100000), "command": (55, 0x100000), "win": (55, 0x100000), "super": (55, 0x100000),
    "shift": (56, 0x20000), "alt": (58, 0x80000), "option": (58, 0x80000), "opt": (58, 0x80000),
    "ctrl": (59, 0x40000), "control": (59, 0x40000),
}


def combo(text: str) -> tuple[list[int], int, list[int]]:
    """'cmd+shift+s' -> (modifier key codes, their flags, other key codes). Raises ValueError."""
    held, flags, keys = [], 0, []
    for part in text.lower().replace(" ", "").split("+"):
        if not part:
            continue
        if part in MODIFIERS:
            code, flag = MODIFIERS[part]
            held.append(code)
            flags |= flag
        elif part in KEYS:
            keys.append(KEYS[part])
            if part == "plus":
                flags |= 0x20000  # "+" is Shift and "="
        else:
            raise ValueError(f"unknown key {part!r}")
    return held, flags, keys


def _quartz():  # pragma: no cover - needs a Mac
    try:
        import Quartz
    except ImportError:
        raise RuntimeError('the screen agent needs pyobjc: pip install -e ".[screen]"') from None
    return Quartz


def _ax():  # pragma: no cover - needs a Mac
    try:
        import ApplicationServices
    except ImportError:
        raise RuntimeError('the screen agent needs pyobjc: pip install -e ".[screen]"') from None
    return ApplicationServices


def problem(ask: bool = False) -> str:  # pragma: no cover - needs a Mac
    """Why the screen agent can't run on this Mac, or "". With `ask`, macOS
    also shows its own window that opens the right settings page."""
    try:
        ax = _ax()
    except RuntimeError as exc:
        return str(exc)
    allowed = ax.AXIsProcessTrustedWithOptions({"AXTrustedCheckOptionPrompt": True}) if ask else ax.AXIsProcessTrusted()
    if not allowed:
        return ("macOS has not allowed it to click and read apps yet. Open System Settings > Privacy & Security > "
                "Accessibility, turn on the app you run Flitli from (for example Terminal), and start Flitli again")
    return ""


def can_record(ask: bool = False) -> bool:  # pragma: no cover - needs a Mac
    """Whether screenshots show other apps' windows (Screen Recording permission)."""
    q = _quartz()
    return bool(q.CGRequestScreenCaptureAccess() if ask else q.CGPreflightScreenCaptureAccess())


# ------------------------------------------------------------------- windows
def app_windows(info, mine: int) -> list[dict]:
    """The normal windows in a CGWindowList answer, front first: id, pid, app,
    title ("" without Screen Recording permission) and box."""
    found = []
    for w in info or []:
        if int(w.get("kCGWindowLayer", 0)) != 0 or int(w.get("kCGWindowOwnerPID", 0)) == mine:
            continue  # menus, the Dock, floating bars, Flitli itself
        b = w.get("kCGWindowBounds") or {}
        box = tuple(int(b.get(k, 0)) for k in ("X", "Y", "Width", "Height"))
        if box[2] < 40 or box[3] < 40 or float(w.get("kCGWindowAlpha", 1)) == 0:
            continue
        found.append({"id": int(w.get("kCGWindowNumber", 0)), "pid": int(w.get("kCGWindowOwnerPID", 0)),
                      "app": str(w.get("kCGWindowOwnerName") or ""), "title": str(w.get("kCGWindowName") or ""),
                      "box": box})
    return found


def label(app: str, title: str) -> str:
    """One window title with the app's name in it, as on Windows ("Notes - Shopping")."""
    if not title or title == app:
        return app
    return title if app.lower() in title.lower() else f"{app} - {title}"


def _windows() -> list[dict]:  # pragma: no cover - needs a Mac
    q = _quartz()
    options = q.kCGWindowListOptionOnScreenOnly | q.kCGWindowListExcludeDesktopElements
    return app_windows(q.CGWindowListCopyWindowInfo(options, q.kCGNullWindowID), os.getpid())


def foreground() -> int:  # pragma: no cover - needs a Mac
    front = _windows()[:1]
    return front[0]["id"] if front else 0


def foreground_title() -> str:  # pragma: no cover - needs a Mac
    front = _windows()[:1]
    return label(front[0]["app"], front[0]["title"]) if front else ""


def foreground_rect() -> tuple[int, int, int, int] | None:  # pragma: no cover - needs a Mac
    front = _windows()[:1]
    return front[0]["box"] if front else None


def open_windows() -> list[tuple[int, str]]:  # pragma: no cover - needs a Mac
    return [(w["id"], clip(label(w["app"], w["title"]), 60)) for w in _windows()]


def bring_to_front(name: str) -> str | None:  # pragma: no cover - needs a Mac
    from AppKit import NSRunningApplication

    want = name.lower().strip()
    for w in _windows():
        title = clip(label(w["app"], w["title"]), 60)
        if not want or want not in title.lower():
            continue
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(w["pid"])
        if app is None:
            continue
        if w["title"]:  # an app can have many windows: raise the right one
            ax = _ax()
            err, windows = ax.AXUIElementCopyAttributeValue(ax.AXUIElementCreateApplication(w["pid"]), "AXWindows", None)
            for one in (windows or []) if not err else []:
                err, found = ax.AXUIElementCopyAttributeValue(one, "AXTitle", None)
                if not err and str(found or "") == w["title"]:
                    ax.AXUIElementPerformAction(one, "AXRaise")
                    break
        app.activateWithOptions_(2)  # even while another app is in front
        return title
    return None


def keys_down(*names: str) -> bool:  # pragma: no cover - needs a Mac
    """True while all these keys are held, in any app."""
    q = _quartz()
    codes = [MODIFIERS[n][0] if n in MODIFIERS else KEYS[n] for n in names]
    return all(q.CGEventSourceKeyState(0, c) for c in codes)  # 0: this login session


# --------------------------------------------------------- mouse and keyboard
class Mac(Hands):  # pragma: no cover - drives the real mouse and keyboard
    def __init__(self) -> None:
        self.q = _quartz()
        why = problem(ask=True)
        if why:
            raise RuntimeError(why)
        can_record(ask=True)  # asks once; without it the model still has the controls list
        self.last_sent = 0.0

    def _post(self, event) -> None:
        self.q.CGEventPost(self.q.kCGHIDEventTap, event)
        self.last_sent = time.monotonic()

    def human_input(self) -> bool:
        since = self.q.CGEventSourceSecondsSinceLastEventType(0, 0xFFFFFFFF)  # any kind of input
        return time.monotonic() - since - self.last_sent > 0.15

    def cursor(self) -> tuple[int, int]:
        p = self.q.CGEventGetLocation(self.q.CGEventCreate(None))
        return int(p.x), int(p.y)

    def move(self, x: int, y: int) -> None:
        q = self.q
        self._post(q.CGEventCreateMouseEvent(None, q.kCGEventMouseMoved, (float(x), float(y)), q.kCGMouseButtonLeft))

    def click(self, x: int, y: int, button: str = "left", times: int = 1) -> None:
        q = self.q
        self.move(x, y)
        time.sleep(0.05)
        which, down, up = ((q.kCGMouseButtonRight, q.kCGEventRightMouseDown, q.kCGEventRightMouseUp)
                           if button == "right" else (q.kCGMouseButtonLeft, q.kCGEventLeftMouseDown, q.kCGEventLeftMouseUp))
        for n in range(1, times + 1):
            for kind in (down, up):
                event = q.CGEventCreateMouseEvent(None, kind, (float(x), float(y)), which)
                q.CGEventSetIntegerValueField(event, q.kCGMouseEventClickState, n)  # 2 makes it a double click
                self._post(event)
            time.sleep(0.06)

    def scroll(self, x: int, y: int, amount: int) -> None:
        q = self.q
        self.move(x, y)
        self._post(q.CGEventCreateScrollWheelEvent(None, q.kCGScrollEventUnitLine, 1, int(amount) * 3))

    def open_app(self, name: str) -> None:
        done = subprocess.run(["open", "-a", name], capture_output=True, text=True, timeout=20, check=False)
        if done.returncode:
            raise RuntimeError(f"there is no app called {name!r} on this Mac")
        time.sleep(1.2)

    def _key(self, code: int, down: bool, flags: int = 0) -> None:
        event = self.q.CGEventCreateKeyboardEvent(None, code, down)
        self.q.CGEventSetFlags(event, flags)
        self._post(event)

    def _type_char(self, ch: str) -> None:
        if ch in "\n\t":
            self.press("enter" if ch == "\n" else "tab")
            return
        for down in (True, False):  # the letter itself, whatever the keyboard layout
            event = self.q.CGEventCreateKeyboardEvent(None, 0, down)
            self.q.CGEventSetFlags(event, 0)
            self.q.CGEventKeyboardSetUnicodeString(event, len(ch.encode("utf-16-le")) // 2, ch)
            self._post(event)

    def press(self, text: str) -> None:
        held, flags, keys = combo(text)
        for code in held:
            self._key(code, True, flags)
        for code in keys:
            self._key(code, True, flags)
        for code in reversed(keys):
            self._key(code, False, flags)
        for code in reversed(held):
            self._key(code, False)

    @staticmethod
    def shortcut(text: str) -> str:
        """People say "ctrl s"; on a Mac that is Command and S."""
        return text.replace("ctrl+", "cmd+")


# ------------------------------------------------------------- controls list
def raw_item(a: dict, box: tuple[int, int, int, int]) -> dict | None:
    """One Accessibility element in the shape `elements.pick` takes; None when
    it is neither a control nor text. `a`: its attributes by name."""
    kind = ROLES.get(str(a.get("AXRole") or ""))
    if kind is None:
        return None
    secret = a.get("AXSubrole") == "AXSecureTextField"
    if a.get("AXSubrole") == "AXTabButton":
        kind = "TabItem"
    value = a.get("AXValue")
    value = "" if secret or value is None or isinstance(value, (list, tuple, dict)) else str(value)
    name = next((str(a[k]) for k in ("AXTitle", "AXDescription", "AXPlaceholderValue", "AXHelp") if a.get(k)), "")
    if kind == "Text":
        name, value = name or value, ""
    if kind == "Image" and not name:
        return None
    return {"kind": "Button" if kind == "Image" else kind, "name": name, "box": box, "focused": bool(a.get("AXFocused")),
            "enabled": a.get("AXEnabled") is not False, "offscreen": False, "password": secret,
            "value": value if kind in VALUED else ""}


def inside(box: tuple[int, int, int, int], window: tuple[int, int, int, int]) -> bool:
    """Whether the middle of `box` is in the window: a list also has the rows
    that are scrolled out of sight."""
    x, y = box[0] + box[2] / 2, box[1] + box[3] / 2
    return window[0] <= x <= window[0] + window[2] and window[1] <= y <= window[1] + window[3]


class Reader:  # pragma: no cover - needs a Mac
    """Reads the front window through the Accessibility API."""

    def __init__(self) -> None:
        self.ax = _ax()
        why = problem()
        if why:
            raise RuntimeError(why)

    def _attributes(self, element) -> dict:
        """All the attributes we use, in one call to the app."""
        err, values = self.ax.AXUIElementCopyMultipleAttributeValues(element, ATTRIBUTES, 0, None)
        if err or values is None:
            return {}
        out = {}
        for name, value in zip(ATTRIBUTES, values):
            if name in ("AXPosition", "AXSize"):
                kind = self.ax.kAXValueCGPointType if name == "AXPosition" else self.ax.kAXValueCGSizeType
                try:
                    ok, pair = self.ax.AXValueGetValue(value, kind, None)
                    out[name] = tuple(int(v) for v in pair) if ok else None
                except Exception:
                    out[name] = None
            elif type(value).__name__ != "AXValueRef":  # an AXValue here means "no such attribute"
                out[name] = value
        return out

    def snapshot(self, most: int = MAX_ITEMS) -> Snapshot:
        windows = _windows()
        if not windows:
            return Snapshot("", [])
        front, others = windows[0], [clip(label(w["app"], w["title"]), 60) for w in windows[1:13]]
        ax = self.ax
        app = ax.AXUIElementCreateApplication(front["pid"])
        ax.AXUIElementSetMessagingTimeout(app, 0.8)  # an app that hangs must not hang Flitli
        ax.AXUIElementSetAttributeValue(app, "AXManualAccessibility", True)  # Electron apps list nothing without it
        err, window = ax.AXUIElementCopyAttributeValue(app, "AXFocusedWindow", None)
        if err or window is None:
            return Snapshot(clip(label(front["app"], front["title"]), 80), [], others, front["id"])
        err, title = ax.AXUIElementCopyAttributeValue(window, "AXTitle", None)
        title = label(front["app"], front["title"] or ("" if err else str(title or "")))
        todo, raw = [(window, True)], []
        err, menus = ax.AXUIElementCopyAttributeValue(app, "AXMenuBar", None)
        if not err and menus is not None:
            todo.append((menus, False))
        end, seen = time.monotonic() + READ_S, 0
        while todo and seen < MAX_NODES and time.monotonic() < end:
            element, in_window = todo.pop()
            seen += 1
            a = self._attributes(element)
            if a.get("AXPosition") and a.get("AXSize"):
                box = (*a["AXPosition"], *a["AXSize"])
                item = raw_item(a, box)
                if item and (not in_window or inside(box, front["box"])):
                    raw.append(item)
            if a.get("AXRole") == "AXMenuBarItem":
                continue  # a closed menu: its items are not on screen
            todo.extend((c, in_window) for c in list(a.get("AXChildren") or [])[:500])
        return Snapshot(clip(title, 80), pick(raw, most), others, front["id"])


if __name__ == "__main__":  # python -m flitli.screen.mac: the controls Flitli sees in front
    print(problem() or Reader().snapshot().to_text())
