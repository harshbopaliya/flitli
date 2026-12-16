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
from dataclasses import dataclass, field

MAX_ITEMS = 150
NAME_CHARS = 60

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
P_RECT, P_FOCUS, P_TYPE, P_NAME, P_ENABLED, P_OFFSCREEN, P_PASSWORD, P_VALUE = (
    30001, 30008, 30003, 30005, 30010, 30022, 30019, 30045)


@dataclass
class Element:
    id: int
    kind: str
    name: str
    box: tuple[int, int, int, int]  # left, top, width, height in screen pixels
    focused: bool = False
    enabled: bool = True
    value: str = ""

    @property
    def centre(self) -> tuple[int, int]:
        x, y, w, h = self.box
        return x + w // 2, y + h // 2


@dataclass
class Snapshot:
    title: str
    items: list[Element]
    windows: list[str] = field(default_factory=list)  # other open windows, front first

    def find(self, id_: int) -> Element | None:
        return next((e for e in self.items if e.id == id_), None)

    @property
    def useful(self) -> bool:
        """Enough named controls to act without a picture."""
        return sum(1 for e in self.items if e.kind in ACTIONABLE and e.name) >= 5

    def to_text(self, to_picture=None) -> str:
        """One line per element. `to_picture(x, y)` maps screen pixels to the
        screenshot's pixels, so positions match the picture when one is sent."""
        lines = []
        if self.windows:
            lines.append("Open windows: " + "; ".join(f'"{w}"' for w in self.windows))
        lines.append(f'Front window: "{self.title}"')
        for e in self.items:
            x, y = e.centre
            if to_picture:
                x, y = to_picture(x, y)
            line = f'#{e.id} {e.kind} "{e.name}" @({x:.0f},{y:.0f})'
            if e.focused:
                line += " focused"
            if not e.enabled:
                line += " disabled"
            if e.value:
                line += f' value="{e.value}"'
            lines.append(line)
        return "\n".join(lines)


def clip(text: str, n: int = NAME_CHARS) -> str:
    text = " ".join(str(text or "").split()).replace('"', "'")
    return text if len(text) <= n else text[: n - 1] + "…"


def pick(raw: list[dict], most: int = MAX_ITEMS) -> list[Element]:
    """Keep what is worth showing: visible, sized, and either actionable or
    named text; actionable and focused ones first, then in screen order.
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
        value = "" if r.get("password") else clip(r.get("value", ""), 40)
        out.append(Element(i, r["kind"], clip(r.get("name", "")), tuple(int(v) for v in r["box"]),
                           bool(r.get("focused")), r.get("enabled", True) is not False, value))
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
        for prop in (P_RECT, P_FOCUS, P_TYPE, P_NAME, P_ENABLED, P_OFFSCREEN, P_PASSWORD, P_VALUE):
            cache.AddProperty(prop)
        self.cache = cache
        self.condition = self.uia.ControlViewCondition

    def snapshot(self, most: int = MAX_ITEMS) -> Snapshot:
        import ctypes

        hwnd = ctypes.windll.user32.GetForegroundWindow()
        others = [t for h, t in open_windows() if h != hwnd][:12]
        if not hwnd:
            return Snapshot("", [], others)
        title = ctypes.create_unicode_buffer(256)
        ctypes.windll.user32.GetWindowTextW(hwnd, title, 256)
        try:
            root = self.uia.ElementFromHandle(hwnd)
            found = root.FindAllBuildCache(4, self.condition, self.cache)  # 4 = descendants
        except Exception:
            return Snapshot(title.value, [], others)
        raw = []
        for i in range(min(found.Length, 2000)):
            el = found.GetElement(i)
            try:
                kind = TYPES.get(el.GetCachedPropertyValue(P_TYPE), "")
                rect = el.GetCachedPropertyValue(P_RECT)  # (left, top, width, height)
                raw.append({
                    "kind": kind, "name": el.GetCachedPropertyValue(P_NAME) or "",
                    "box": tuple(rect) if rect else (0, 0, 0, 0),
                    "focused": el.GetCachedPropertyValue(P_FOCUS),
                    "enabled": el.GetCachedPropertyValue(P_ENABLED),
                    "offscreen": el.GetCachedPropertyValue(P_OFFSCREEN),
                    "password": el.GetCachedPropertyValue(P_PASSWORD),
                    "value": el.GetCachedPropertyValue(P_VALUE) or "",
                })
            except Exception:
                continue
        return Snapshot(clip(title.value, 80), pick(raw, most), others)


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


def bring_to_front(name: str) -> str | None:  # pragma: no cover - needs Windows
    """Bring the first window whose title contains `name` to the front;
    returns its title, or None when no window matches."""
    import ctypes

    user32 = ctypes.windll.user32
    want = name.lower().strip()
    for hwnd, title in open_windows():
        if want and want in title.lower():
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, 9)  # restore
            user32.keybd_event(0x12, 0, 0, 0)  # a tap of Alt lets this process change the front window
            user32.keybd_event(0x12, 0, 2, 0)
            user32.SetForegroundWindow(hwnd)
            return title
    return None
