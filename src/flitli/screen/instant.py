"""Instant actions: window moves and everyday settings, done at once with no
model call, on whichever monitor the window is on.

"Make it full screen", "put these four side by side", "move it to the other
screen", "make that bigger", "volume down", "dark mode on" are reversible
moves a person makes with a shortcut, so Flitli makes them in milliseconds
instead of asking a model. Reflex phrases (`reflex.py`) and the talker
(#125, through `TOOL`) both call `do()`.

Planning is plain arithmetic on a `Desktop` (monitors, the front window, the
open windows), so it is tested with made-up monitor layouts; the Windows
desktop below only reads windows and applies the planned steps. No instant
action closes, deletes, types or sends anything: every step is one of
`STEP_KINDS`, and a key step only presses a reflex safe key.
"""

from __future__ import annotations

import os
import re
import sys
import time
from dataclasses import dataclass, field
from typing import Protocol

from . import monitors as mons
from .monitors import Monitor, Rect

# what each action does, for the talker's tool and for `flitli` help text
ACTIONS: dict[str, str] = {
    "open_app": "open an installed app alone or focus its existing window (required target: app name)",
    "new_window": "open one more window of an app, also when it is already open (required target: app name)",
    "web_search": "search Google in the user's browser and show the results (required target: the words to search)",
    "youtube_search": "search YouTube in the user's browser and show the results (required target: the words to search)",
    "open_site": "open a well-known website (YouTube, Gmail, GitHub, LinkedIn, WhatsApp Web, ...) in the browser, "
                 "or bring the window showing it to the front (required target: the site's name)",
    "maximize": "make the front window fill its screen",
    "minimize": "minimize the front window",
    "restore": "bring the front window back to its normal size",
    "snap_left": "put the front window on the left half of its screen",
    "snap_right": "put the front window on the right half of its screen",
    "tile": "put windows side by side (target: 2, 3 or 4 for the front ones, or the names of the windows they "
            "said, left to right, e.g. 'Paint, Excel')",
    "move_to_screen": "move the front window to another monitor (target: next, other, left, right, centre, "
                      "top, bottom, primary or a monitor number)",
    "switch_to": "bring an app that is already open to the front (target: its name)",
    "zoom_in": "make the page or text in the front window bigger",
    "zoom_out": "make the page or text in the front window smaller",
    "zoom_reset": "put the front window's zoom back to normal",
    "go_back": "go back a page in the browser or folder in front",
    "go_forward": "go forward a page in the browser or folder in front",
    "reload": "reload the page in the browser in front",
    "new_tab": "open a new tab in the browser or app in front",
    "next_tab": "switch to the next tab in the front window",
    "previous_tab": "switch to the previous tab in the front window",
    "show_desktop": "show the desktop (all windows out of the way; say it again to bring them back)",
    "undo": "undo the last change in the front window",
    "redo": "redo what was just undone in the front window",
    "save": "save the file in the front window (its own Save, as Ctrl+S)",
    "find": "open the find box in the front window",
    "volume_up": "turn the volume up",
    "volume_down": "turn the volume down",
    "mute": "mute or unmute the sound",
    "screenshot": "save a picture of the whole screen (Windows: Pictures, Screenshots; Mac: the desktop)",
    "play_pause": "play or pause the music or video that is playing (the media key)",
    "next_track": "skip to the next song or video (the media key)",
    "previous_track": "go back to the previous song or video (the media key)",
    "brightness_up": "make the screen brighter (laptop screens)",
    "brightness_down": "make the screen dimmer (laptop screens)",
    "dark_mode_on": "turn on dark mode for Windows and apps",
    "dark_mode_off": "turn on light mode for Windows and apps",
    "open_settings": "open one page of Windows Settings (required target: wifi, bluetooth, display, sound, battery, "
                     "notifications, apps, updates, night light, mouse or storage)",
}
NEEDS_TARGET = {"open_settings", "open_app", "new_window", "web_search", "youtube_search", "open_site", "tile", "move_to_screen", "switch_to"}

# the only kinds of step an instant action takes; nothing closes, deletes or sends, and the only typing is a
# search in the address bar of a Google tab (web.py)
STEP_KINDS = {"open_app", "new_window", "web_search", "place", "show", "key", "media", "brightness", "theme", "focus", "settings"}
# Windows Settings pages "open wifi settings" goes to: one page opens, nothing in it is changed
SETTINGS_PAGES = {"wifi": "network-wifi", "bluetooth": "bluetooth", "display": "display", "sound": "sound",
                  "battery": "batterysaver", "notifications": "notifications", "apps": "appsfeatures",
                  "updates": "windowsupdate", "night light": "nightlight", "mouse": "mousetouchpad", "storage": "storagesense"}
SETTINGS_NAMES = {"wifi": "Wi-Fi", "night light": "Night light"}
SHOW = {"maximize", "minimize", "restore"}
MEDIA = {"volume_up", "volume_down", "mute", "play_pause", "next_track", "previous_track"}
MEDIA_SAID = {"volume_up": "Volume up", "volume_down": "Volume down", "mute": "Sound muted or unmuted",
              "play_pause": "Played or paused", "next_track": "Next track", "previous_track": "Previous track"}
# play, pause and skip on macOS and Linux: pynput's media keys
PORTABLE_MEDIA = {"play_pause": "media_play_pause", "next_track": "media_next", "previous_track": "media_previous"}
ZOOM_KEYS = {"zoom_in": "ctrl+plus", "zoom_out": "ctrl+minus", "zoom_reset": "ctrl+0"}
# browser and desktop keys said in words ("go back", "new tab"): one key press, nothing closed or sent
NAV_KEYS = {"go_back": "alt+left", "go_forward": "alt+right", "reload": "f5", "new_tab": "ctrl+t",
            "next_tab": "ctrl+tab", "previous_tab": "ctrl+shift+tab", "show_desktop": "win+d",
            # everyday editing keys said in words ("undo", "save"); not copy or paste, whose "it" may mean a file
            "undo": "ctrl+z", "redo": "ctrl+y", "save": "ctrl+s", "find": "ctrl+f",
            "screenshot": "win+printscreen"}  # Windows saves it in Pictures\Screenshots, the screen dims once
MAC_NAV_KEYS = {"go_back": "cmd+[", "go_forward": "cmd+]", "reload": "cmd+r", "new_tab": "cmd+t",
                "next_tab": "ctrl+tab", "previous_tab": "ctrl+shift+tab",  # no one shortcut shows the desktop
                "undo": "cmd+z", "redo": "cmd+shift+z", "save": "cmd+s", "find": "cmd+f",
                "screenshot": "cmd+shift+3"}  # saved on the desktop
LINUX_NAV_KEYS = {"redo": "ctrl+shift+z"}  # GNOME and KDE apps; Ctrl+Y is not redo everywhere there
NAV_SAID = {"go_back": "Went back", "go_forward": "Went forward", "reload": "Reloaded", "new_tab": "Opened a new tab",
            "next_tab": "Next tab", "previous_tab": "Previous tab", "show_desktop": "Showing the desktop",
            "undo": "Undone", "redo": "Redone", "save": "Saved", "find": "Find box open",
            "screenshot": "Screenshot saved"}
VOLUME_PRESSES = 5  # each media key press is 2% on Windows
BRIGHTNESS_STEP = 10


@dataclass(frozen=True)
class Win:
    hwnd: int
    title: str
    rect: Rect  # the visible frame, (left, top, width, height)
    state: str = "normal"  # normal, maximized or minimized


@dataclass(frozen=True)
class Step:
    kind: str  # one of STEP_KINDS
    hwnd: int = 0
    rect: Rect | None = None
    value: str = ""
    amount: int = 0


class Desktop(Protocol):
    def monitors(self) -> list[Monitor]: ...
    def front(self) -> Win | None: ...
    def windows(self) -> list[Win]: ...  # visible, not minimized, front to back
    def find(self, name: str) -> Win | None: ...
    def apply(self, step: Step) -> None: ...


class NotNow(Exception):
    """The action can't be done here (no window, no other screen, app not
    open); the reason is a short line for the person."""


@dataclass
class Result:
    ok: bool
    said: str  # one short line on what happened (or why not)
    steps: list[Step] = field(default_factory=list)
    ms: float = 0.0


# ------------------------------------------------------------ rectangle arithmetic
def half(work: Rect, side: str) -> Rect:
    """The left or right half of a work area."""
    left, top, w, h = work
    first = w // 2
    return (left, top, first, h) if side == "left" else (left + first, top, w - first, h)


def tile(work: Rect, n: int) -> list[Rect]:
    """n windows side by side: 2 halves; 3 as a left half and two right
    quarters; 4 as quarters, in reading order."""
    left, top, w, h = work
    w1, h1 = w // 2, h // 2
    if n <= 1:
        return [work]
    if n == 2:
        return [half(work, "left"), half(work, "right")]
    right = (left + w1, top, w - w1, h)
    if n == 3:
        return [(left, top, w1, h), (right[0], top, right[2], h1), (right[0], top + h1, right[2], h - h1)]
    return [(left, top, w1, h1), (left + w1, top, w - w1, h1),
            (left, top + h1, w1, h - h1), (left + w1, top + h1, w - w1, h - h1)]


def carry(rect: Rect, src: Monitor, dst: Monitor) -> Rect:
    """Where a window lands on another monitor: the same share of the screen
    at the same place, so it looks the same whatever the size and scaling,
    kept inside the new monitor's work area."""
    sl, st, sw, sh = src.work
    dl, dt, dw, dh = dst.work
    fx, fy = dw / max(1, sw), dh / max(1, sh)
    w = max(1, min(dw, round(rect[2] * fx)))
    h = max(1, min(dh, round(rect[3] * fy)))
    left = dl + round((rect[0] - sl) * fx)
    top = dt + round((rect[1] - st) * fy)
    left = max(dl, min(left, dl + dw - w))
    top = max(dt, min(top, dt + dh - h))
    return left, top, w, h


# ------------------------------------------------------------ planning
def _front(desk: Desktop) -> tuple[Win, Monitor]:
    win = desk.front()
    if win is None:
        raise NotNow("No window is in front")
    screen = mons.monitor_for(desk.monitors(), win.rect)
    if screen is None:
        raise NotNow("I can't see your screens")
    return win, screen


def plan(action: str, target: str | None, desk: Desktop) -> tuple[list[Step], str]:
    """The steps for an action and a short line saying what they do.
    Raises NotNow when it can't be done here, ValueError for an unknown action."""
    if action not in ACTIONS:
        raise ValueError(f"unknown instant action {action!r}")
    target = (target or "").strip()
    if action == "web_search":
        if not target:
            raise NotNow("Search for what?")
        return [Step("web_search", value=target)], f"Searched Google for {target}"
    if action in ("open_app", "new_window"):
        from . import open_app

        app = open_app.resolve(target)
        if app is None:
            raise NotNow("App not confidently identified")
        return [Step(action, value=app.name)], (f"Opened {app.display_name}" if action == "open_app" else
                                                f"Opened a new {app.display_name} window")
    if action in ZOOM_KEYS:
        return [Step("key", value=ZOOM_KEYS[action])], {"zoom_in": "Zoomed in", "zoom_out": "Zoomed out",
                                                         "zoom_reset": "Zoom back to normal"}[action]
    if action in NAV_KEYS:
        return [Step("key", value=NAV_KEYS[action])], NAV_SAID[action]
    if action in MEDIA:
        presses = VOLUME_PRESSES if action in ("volume_up", "volume_down") else 1
        return [Step("media", value=action, amount=presses)], MEDIA_SAID[action]
    if action in ("brightness_up", "brightness_down"):
        step = BRIGHTNESS_STEP if action == "brightness_up" else -BRIGHTNESS_STEP
        return [Step("brightness", amount=step)], "Brighter" if step > 0 else "Dimmer"
    if action == "open_settings":
        page = SETTINGS_PAGES.get(target.lower())
        if page is None:
            raise NotNow("Which settings?")
        return [Step("settings", value=page)], f"Opened {SETTINGS_NAMES.get(target.lower(), target.capitalize())} settings"
    if action in ("dark_mode_on", "dark_mode_off"):
        dark = action == "dark_mode_on"
        return [Step("theme", value="dark" if dark else "light")], "Dark mode on" if dark else "Light mode on"
    if action == "switch_to":
        if not target:
            raise NotNow("Which app?")
        win = desk.find(target)
        if win is None:
            raise NotNow(f"{target} isn't open")
        return [Step("focus", hwnd=win.hwnd)], f"Switched to {win.title}"
    if action == "tile":
        return _plan_tile(target, desk)

    win, screen = _front(desk)
    if action == "maximize":
        return [Step("show", win.hwnd, value="maximize")], "Full screen"
    if action == "minimize":
        return [Step("show", win.hwnd, value="minimize")], "Minimized"
    if action == "restore":
        return [Step("show", win.hwnd, value="restore")], "Back to normal size"
    if action in ("snap_left", "snap_right"):
        side = action.split("_")[1]
        return _unmax(win) + [Step("place", win.hwnd, half(screen.work, side))], f"On the {side} half"
    # move_to_screen
    dest = mons.pick(desk.monitors(), screen, target or "next")
    if dest is None:
        raise NotNow("There's no other screen" if len(desk.monitors()) < 2 else "It's on that screen already")
    if win.state == "maximized":  # keep it full screen on the new monitor
        return ([Step("show", win.hwnd, value="restore"), Step("place", win.hwnd, carry(win.rect, screen, dest)),
                 Step("show", win.hwnd, value="maximize")], f"Moved to screen {dest.index}")
    return [Step("place", win.hwnd, carry(win.rect, screen, dest))], f"Moved to screen {dest.index}"


def _unmax(win: Win) -> list[Step]:
    return [Step("show", win.hwnd, value="restore")] if win.state != "normal" else []


def _plan_tile(target: str, desk: Desktop) -> tuple[list[Step], str]:
    try:
        n = int(target or 2)
    except ValueError:
        return _plan_named(target, desk)
    if not 2 <= n <= 4:
        raise NotNow("Tile into 2, 3 or 4 windows")
    win, screen = _front(desk)
    order = [win] + [w for w in desk.windows() if w.hwnd != win.hwnd and w.state != "minimized"]
    chosen = order[:n]
    if len(chosen) < 2:
        raise NotNow("Only one window is open")
    steps: list[Step] = []
    for w, rect in zip(chosen, tile(screen.work, len(chosen))):
        steps += _unmax(w) + [Step("place", w.hwnd, rect)]
    return steps, f"{len(chosen)} windows side by side"


def _plan_named(target: str, desk: Desktop) -> tuple[list[Step], str]:
    """The windows they named, side by side in that order; the first one ends in front."""
    from .windows import meant

    names = [n for n in re.split(r"\s*(?:[,;&+]|\band\b)\s*", target) if n]
    if not 2 <= len(names) <= 4:
        raise NotNow("Name two to four windows")
    every = getattr(desk, "every", desk.windows)()  # also the minimized ones
    chosen: list[Win] = []
    for name in names:
        win = meant(name, every, [w.hwnd for w in chosen])
        if win is None or win in chosen:
            raise NotNow(f"No open window called {name}")
        chosen.append(win)
    seen = next((w for w in chosen if w.state != "minimized"), chosen[0])
    screen = mons.monitor_for(desk.monitors(), seen.rect) or mons.primary(desk.monitors())
    if screen is None:
        raise NotNow("No screen found")
    steps: list[Step] = []
    for w, rect in reversed(list(zip(chosen, tile(screen.work, len(chosen))))):
        steps += _unmax(w) + [Step("place", w.hwnd, rect), Step("focus", w.hwnd)]
    return steps, "Side by side: " + ", ".join(w.title for w in chosen)


def do(action: str, target: str | None = None, desk: Desktop | None = None) -> Result:
    """Plan and run an instant action. Never raises for "can't do it here":
    the Result says so, and the caller hands the task to the agent instead."""
    t0 = time.perf_counter()
    if action == "web_search":
        from . import web

        try:
            where = web.search(target or "")
        except (OSError, RuntimeError, ValueError) as exc:
            return Result(False, f"Could not search: {exc}")
        return Result(True, f"Searched Google for {target}, {where}", [Step("web_search", value=target or "")],
                      (time.perf_counter() - t0) * 1000)
    if action == "youtube_search":
        from . import web

        try:
            where = web.youtube(target or "")
        except (OSError, RuntimeError, ValueError) as exc:
            return Result(False, f"Could not search: {exc}")
        return Result(True, f"Searched YouTube for {target}, {where}", [Step("youtube_search", value=target or "")],
                      (time.perf_counter() - t0) * 1000)
    if action == "open_site":
        from . import web

        key = web.site(target or "")
        if not key:
            return Result(False, "Not a site I know")
        try:
            where = web.open_site(key)
        except (OSError, RuntimeError) as exc:
            return Result(False, f"Could not open {web.SITES[key][1]}: {exc}")
        return Result(True, f"Opened {web.SITES[key][1]} in {where}", [Step("open_site", value=key)],
                      (time.perf_counter() - t0) * 1000)
    if action in ("open_app", "new_window"):
        from . import open_app

        app = open_app.resolve(target or "")
        if app is None:
            return Result(False, "App not confidently identified")
        try:
            (open_app.launch if action == "open_app" else open_app.new_window)(app)
        except (OSError, RuntimeError) as exc:
            return Result(False, f"Could not open {app.display_name}: {exc}")
        said = f"Opened {app.display_name}" if action == "open_app" else f"Opened a new {app.display_name} window"
        return Result(True, said, [Step(action, value=app.name)],
                      (time.perf_counter() - t0) * 1000)
    if desk is None and sys.platform != "win32":
        from .portable import Input

        if action in {"tile", "snap_left", "snap_right", "move_to_screen"}:
            import subprocess
            from .layout import current

            try:
                return do(action, target, current())
            except (ImportError, OSError, RuntimeError, ValueError, NotNow, subprocess.SubprocessError):
                return Result(False, "Could not arrange windows. Check desktop permissions and window tools.")

        keys = dict(ZOOM_KEYS)
        if sys.platform == "darwin":
            keys = {name: key.replace("ctrl+", "cmd+") for name, key in keys.items()}
            keys["minimize"] = "cmd+m"
            keys.update(MAC_NAV_KEYS)
        else:  # Linux desktops differ on showing the desktop, so that one is left to the agent
            # Linux desktops differ on showing the desktop and on Print Screen, so those are left to the agent
            keys.update({name: key for name, key in NAV_KEYS.items() if name not in ("show_desktop", "screenshot")})
            keys.update(LINUX_NAV_KEYS)
        keys.update(PORTABLE_MEDIA)
        if action not in keys:
            return Result(False, "No native shortcut here. Use do_task instead.")
        try:
            Input().press(keys[action])
        except (ImportError, RuntimeError, ValueError) as exc:
            return Result(False, str(exc))
        return Result(True, NAV_SAID.get(action) or MEDIA_SAID.get(action) or f"Sent {keys[action]}", ms=(time.perf_counter() - t0) * 1000)
    if desk is None:
        try:
            desk = WindowsDesktop()
        except RuntimeError as exc:
            return Result(False, str(exc))
    try:
        steps, said = plan(action, target, desk)
    except (NotNow, ValueError) as exc:
        return Result(False, str(exc), ms=(time.perf_counter() - t0) * 1000)
    for step in steps:
        desk.apply(step)
    return Result(True, said, steps, (time.perf_counter() - t0) * 1000)


# ------------------------------------------------------------ the talker's tool (#125)
TOOL = {
    "name": "instant_action",
    "description": "Do a window move or an everyday setting at once, with no screen steps: "
                   + "; ".join(f"{k}: {v}" for k, v in ACTIONS.items()) + ". Safe and reversible.",
    "parameters": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(ACTIONS)},
            "target": {"type": "string", "description": "tile: 2, 3 or 4, or window names; move_to_screen: next, other, left, "
                                                         "right, centre, top, bottom, primary or a number; "
                                                         "switch_to, open_app or new_window: the app's name; "
                                                         "open_site: the site's name; "
                                                         "open_settings: wifi, bluetooth, display, sound, battery, "
                                                         "notifications, apps, updates, night light, mouse or storage; "
                                                         "youtube_search: the words to search; "
                                                         "web_search: the words to search, as the user said them"},
        },
        "required": ["action"],
    },
}


def call_tool(args: dict, desk: Desktop | None = None) -> str:
    """Run the talker's `instant_action` call; returns one line for it to say."""
    action = str(args.get("action", ""))
    if action not in ACTIONS:
        return f"error: unknown action {action!r}"
    r = do(action, args.get("target"), desk)
    return r.said if r.ok else f"not done: {r.said}"


# ------------------------------------------------------------ Windows
VK_VOLUME = {"mute": 0xAD, "volume_down": 0xAE, "volume_up": 0xAF,
             "next_track": 0xB0, "previous_track": 0xB1, "play_pause": 0xB3}
SW = {"maximize": 3, "minimize": 6, "restore": 9}


class WindowsDesktop:  # pragma: no cover - reads and moves real windows
    """The real desktop on Windows."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("instant window actions work on Windows for now")
        import ctypes
        from ctypes import wintypes

        self.ctypes, self.wintypes = ctypes, wintypes
        self.user32 = ctypes.windll.user32
        self._monitors: list[Monitor] | None = None

    def monitors(self) -> list[Monitor]:
        if self._monitors is None:
            self._monitors = mons.list_monitors()
        return self._monitors

    def _frames(self, hwnd: int) -> tuple[Rect, Rect]:
        """(window rect, visible frame): Windows 10 and 11 add invisible
        borders, so a window placed by its window rect leaves gaps."""
        ct, wt = self.ctypes, self.wintypes
        r = wt.RECT()
        self.user32.GetWindowRect(hwnd, ct.byref(r))
        outer = (r.left, r.top, r.right - r.left, r.bottom - r.top)
        f = wt.RECT()
        try:
            if ct.windll.dwmapi.DwmGetWindowAttribute(hwnd, 9, ct.byref(f), ct.sizeof(f)) == 0:  # extended frame bounds
                return outer, (f.left, f.top, f.right - f.left, f.bottom - f.top)
        except Exception:
            pass
        return outer, outer

    def _cloaked(self, hwnd: int) -> bool:
        ct, wt = self.ctypes, self.wintypes
        v = wt.DWORD()
        try:
            return ct.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, ct.byref(v), ct.sizeof(v)) == 0 and bool(v.value)
        except Exception:
            return False

    def _win(self, hwnd: int, title: str) -> Win:
        state = "minimized" if self.user32.IsIconic(hwnd) else "maximized" if self.user32.IsZoomed(hwnd) else "normal"
        return Win(int(hwnd), title, self._frames(hwnd)[1], state)

    def front(self) -> Win | None:
        import os

        hwnd = self.user32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = self.wintypes.DWORD()
        self.user32.GetWindowThreadProcessId(hwnd, self.ctypes.byref(pid))
        if pid.value == os.getpid():  # Flitli's own bar: act on the window behind it
            ws = self.windows()
            return ws[0] if ws else None
        n = self.user32.GetWindowTextLengthW(hwnd)
        buf = self.ctypes.create_unicode_buffer(n + 1)
        self.user32.GetWindowTextW(hwnd, buf, n + 1)
        return self._win(hwnd, buf.value)

    def windows(self) -> list[Win]:
        from .elements import open_windows

        out = []
        for hwnd, title in open_windows():
            if self._cloaked(hwnd) or self.user32.IsIconic(hwnd):
                continue
            out.append(self._win(hwnd, title))
        return out

    def every(self) -> list[Win]:
        """The minimized ones too, front to back."""
        from .elements import open_windows

        return [self._win(hwnd, title) for hwnd, title in open_windows() if not self._cloaked(hwnd)]

    def find(self, name: str) -> Win | None:
        from .windows import meant

        return meant(name, self.every())

    def apply(self, step: Step) -> None:
        u = self.user32
        if step.kind == "open_app":
            from . import open_app

            app = open_app.resolve(step.value)
            if app is None:
                raise NotNow("App not confidently identified")
            open_app.launch(app)
        elif step.kind == "show":
            u.ShowWindow(step.hwnd, SW[step.value])
        elif step.kind == "place" and step.rect is not None:
            outer, seen = self._frames(step.hwnd)
            # grow by the invisible borders so the visible frame lands on the rectangle
            dl, dt = seen[0] - outer[0], seen[1] - outer[1]
            dr = (outer[0] + outer[2]) - (seen[0] + seen[2])
            db = (outer[1] + outer[3]) - (seen[1] + seen[3])
            x, y, w, h = step.rect
            for _ in range(2):  # twice: a window that changed monitor DPI resizes itself after the first move
                u.SetWindowPos(step.hwnd, 0, x - dl, y - dt, w + dl + dr, h + dt + db, 0x0004 | 0x0010)
        elif step.kind == "key":
            from .control import Windows

            Windows().press(step.value)
        elif step.kind == "media":
            vk = VK_VOLUME[step.value]
            for _ in range(max(1, step.amount)):
                u.keybd_event(vk, 0, 0, 0)
                u.keybd_event(vk, 0, 2, 0)
        elif step.kind == "focus":
            if u.IsIconic(step.hwnd):
                u.ShowWindow(step.hwnd, 9)
            u.keybd_event(0x12, 0, 0, 0)  # a tap of Alt lets this process change the front window
            u.keybd_event(0x12, 0, 2, 0)
            u.SetForegroundWindow(step.hwnd)
        elif step.kind == "brightness":
            _set_brightness(step.amount)
        elif step.kind == "settings":
            if step.value not in SETTINGS_PAGES.values():
                raise NotNow("Unknown settings page")
            os.startfile(f"ms-settings:{step.value}")  # noqa: S606 - a fixed Settings page, never a path
        elif step.kind == "theme":
            _set_theme(step.value == "dark")


def _set_brightness(delta: int) -> None:  # pragma: no cover - Windows laptops only
    """Change a laptop screen's brightness through WMI, in the background so
    the action returns at once (PowerShell takes about a second to start)."""
    import subprocess

    script = ("$b=(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness).CurrentBrightness;"
              f"$n=[math]::Max(0,[math]::Min(100,$b+({int(delta)})));"
              "Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods | "
              "Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{Timeout=1;Brightness=[byte]$n}")
    subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _set_theme(dark: bool) -> None:  # pragma: no cover - Windows only
    """Dark or light mode for Windows and apps, as the Settings switch does."""
    import ctypes
    import winreg

    key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                         r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", 0, winreg.KEY_SET_VALUE)
    with key:
        for name in ("AppsUseLightTheme", "SystemUsesLightTheme"):
            winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, 0 if dark else 1)
    result = ctypes.c_size_t()
    # tell open windows the colours changed (HWND_BROADCAST, WM_SETTINGCHANGE), waiting at most 200 ms
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "ImmersiveColorSet", 0x0002, 200,
                                             ctypes.byref(result))
