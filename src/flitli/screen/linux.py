"""Linux desktops (X11): mouse and keyboard through XTest, open windows from
the window manager, and the front window's controls from AT-SPI, the list
screen readers use. It calls the libraries a desktop already has (libX11,
libXtst, libXss, libatspi) with ctypes, so there is nothing extra to pip install.

A Wayland session does not let one program click or type in another, so there
`problem()` says how to switch to an X11 ("Xorg") session.
"""

from __future__ import annotations

import ctypes as ct
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from .control import Hands
from .elements import MAX_ITEMS, Snapshot, clip, pick

# AT-SPI role name -> the kind names the model already knows. Newer versions
# renamed a few roles, so both names are here.
ROLES = {
    "push button": "Button", "button": "Button", "toggle button": "Button", "push button menu": "Button",
    "icon": "Button", "switch": "CheckBox", "check box": "CheckBox", "combo box": "ComboBox",
    "entry": "Edit", "text": "Edit", "editbar": "Edit", "password text": "Edit", "spin button": "Edit",
    "autocomplete": "Edit", "date editor": "Edit",
    "link": "Link", "list item": "ListItem", "tree item": "TreeItem",
    "menu": "MenuItem", "menu item": "MenuItem", "check menu item": "MenuItem", "radio menu item": "MenuItem",
    "radio button": "RadioButton", "slider": "Slider", "page tab": "TabItem", "table cell": "DataItem",
    "column header": "HeaderItem", "table column header": "HeaderItem",
    "label": "Text", "static": "Text", "heading": "Text", "paragraph": "Text", "caption": "Text",
    "document text": "Document", "document web": "Document", "document frame": "Document", "terminal": "Document",
}
VALUED = {"Edit", "ComboBox", "Document"}  # kinds whose text is worth reading
S_ACTIVE, S_EDITABLE, S_FOCUSED, S_SENSITIVE, S_SHOWING = 1, 7, 12, 24, 25  # AtspiStateType
MAX_NODES = 2000
READ_S = 2.0  # stop walking after this long; what was found so far is used

KEYSYMS = {
    "enter": 0xFF0D, "return": 0xFF0D, "tab": 0xFF09, "esc": 0xFF1B, "escape": 0xFF1B, "space": 0x20,
    "backspace": 0xFF08, "delete": 0xFFFF, "del": 0xFFFF, "home": 0xFF50, "end": 0xFF57,
    "pageup": 0xFF55, "pagedown": 0xFF56, "up": 0xFF52, "down": 0xFF54, "left": 0xFF51, "right": 0xFF53,
    "ctrl": 0xFFE3, "control": 0xFFE3, "alt": 0xFFE9, "shift": 0xFFE1, "win": 0xFFEB, "windows": 0xFFEB,
    "super": 0xFFEB, "cmd": 0xFFE3, "plus": 0x2B, "minus": 0x2D,
    **{f"f{i}": 0xFFBD + i for i in range(1, 13)},
}
SHIFT = 0xFFE1


def keysym(ch: str) -> int:
    """The X keysym of one character: Latin-1 as it is, the rest as Unicode."""
    if ch == "\t":
        return 0xFF09
    code = ord(ch)
    return code if 0x20 <= code <= 0x7E or 0xA0 <= code <= 0xFF else 0x01000000 + code


def combo_syms(combo: str) -> list[int]:
    """'ctrl+s' -> the keysyms to hold down, in order. Raises ValueError."""
    syms = []
    for part in combo.lower().replace(" ", "").split("+"):
        if not part:
            continue
        if part in KEYSYMS:
            syms.append(KEYSYMS[part])
        elif len(part) == 1 and part.isprintable():
            syms.append(keysym(part))
        else:
            raise ValueError(f"unknown key {part!r}")
    return syms


def problem(env: dict | None = None) -> str:
    """Why the screen agent can't run on this desktop, or ""."""
    env = os.environ if env is None else env
    kind = env.get("XDG_SESSION_TYPE", "").lower()
    if kind == "wayland" or (kind != "x11" and env.get("WAYLAND_DISPLAY")):
        return ("this is a Wayland session, which does not let programs click or type in other apps. "
                'Log out, choose an "Xorg" or "X11" session on the login screen, and try again')
    if not env.get("DISPLAY"):
        return "there is no graphical desktop here (DISPLAY is not set)"
    return ""


# library -> the package that has it (Debian/Ubuntu, Fedora, Arch), for the install steps
PACKAGES = {
    "libX11.so.6": ("libx11-6", "libX11", "libx11"),
    "libXtst.so.6": ("libxtst6", "libXtst", "libxtst"),
    "libatspi.so.0": ("at-spi2-core", "at-spi2-core", "at-spi2-core"),
}
NEEDED = ("libX11.so.6", "libXtst.so.6", "libatspi.so.0")


def install_hint(libs) -> str:
    """The command that installs these libraries, for the common package managers."""
    pick_ = [PACKAGES[lib] for lib in libs if lib in PACKAGES]
    apt, dnf, pacman = (" ".join(sorted({p[i] for p in pick_})) for i in range(3))
    return f"sudo apt install {apt} (Ubuntu, Debian), sudo dnf install {dnf} (Fedora) or sudo pacman -S {pacman} (Arch)"


def _loads(name: str) -> bool:
    try:
        ct.CDLL(name)
        return True
    except OSError:
        return False


def missing(have=_loads) -> str:
    """Which of the system libraries Flitli needs are missing, with how to
    install them, or "". Without AT-SPI there is no list of the app's controls,
    and Flitli does not send pictures it can't check for passwords."""
    gone = [lib for lib in NEEDED if not have(lib)]
    if not gone:
        return ""
    return f"the system {'libraries' if len(gone) > 1 else 'library'} {', '.join(gone)} {'are' if len(gone) > 1 else 'is'} missing. Install with: {install_hint(gone)}"


def _lib(*names: str):
    for name in names:
        try:
            return ct.CDLL(name)
        except OSError:
            continue
    raise RuntimeError(f"the system library {names[0]} is missing. Install with: {install_hint(names[:1])}")


# ------------------------------------------------------------------------ X11
class _XErrorEvent(ct.Structure):
    _fields_ = [("type", ct.c_int), ("display", ct.c_void_p), ("resourceid", ct.c_ulong), ("serial", ct.c_ulong),
                ("error_code", ct.c_ubyte), ("request_code", ct.c_ubyte), ("minor_code", ct.c_ubyte)]


class _ClientMessage(ct.Structure):
    _fields_ = [("type", ct.c_int), ("serial", ct.c_ulong), ("send_event", ct.c_int), ("display", ct.c_void_p),
                ("window", ct.c_ulong), ("message_type", ct.c_ulong), ("format", ct.c_int), ("data", ct.c_long * 5)]


class _Event(ct.Union):
    _fields_ = [("client", _ClientMessage), ("pad", ct.c_long * 24)]


class _Idle(ct.Structure):
    _fields_ = [("window", ct.c_ulong), ("state", ct.c_int), ("kind", ct.c_int), ("til_or_since", ct.c_ulong),
                ("idle", ct.c_ulong), ("eventMask", ct.c_ulong)]


@ct.CFUNCTYPE(ct.c_int, ct.c_void_p, ct.POINTER(_XErrorEvent))
def _ignore(_display, _event):  # pragma: no cover
    """A window that closed meanwhile is no reason to end the program, which
    is what Xlib does by default."""
    return 0


class XDesk:  # pragma: no cover - needs an X server
    """One connection to the X server, safe to use from any thread."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        x = self.x = _lib("libX11.so.6", "libX11.so")
        P, W, N, U, L = ct.c_void_p, ct.c_ulong, ct.c_int, ct.c_uint, ct.c_long
        to = ct.POINTER
        for name, res, args in (
            ("XInitThreads", N, []), ("XOpenDisplay", P, [ct.c_char_p]), ("XDefaultRootWindow", W, [P]),
            ("XInternAtom", W, [P, ct.c_char_p, N]), ("XFree", N, [P]), ("XFlush", N, [P]), ("XSync", N, [P, N]),
            ("XGetWindowProperty", N, [P, W, W, L, L, N, W, to(W), to(N), to(W), to(W), to(P)]),
            ("XQueryPointer", N, [P, W, to(W), to(W), to(N), to(N), to(N), to(N), to(U)]),
            ("XTranslateCoordinates", N, [P, W, W, N, N, to(N), to(N), to(W)]),
            ("XSendEvent", N, [P, W, N, L, to(_Event)]), ("XQueryKeymap", N, [P, to(ct.c_ubyte)]),
            ("XKeysymToKeycode", ct.c_ubyte, [P, W]), ("XDisplayKeycodes", N, [P, to(N), to(N)]),
            ("XGetKeyboardMapping", to(W), [P, ct.c_ubyte, N, to(N)]),
            ("XChangeKeyboardMapping", N, [P, N, N, to(W), N]), ("XkbGetIndicatorState", N, [P, U, to(U)]),
            ("XSetErrorHandler", P, [P]), ("XkbKeycodeToKeysym", W, [P, ct.c_ubyte, N, N]),
            ("XGetGeometry", N, [P, W, to(W), to(N), to(N), to(U), to(U), to(U), to(U)]),
        ):
            fn = getattr(x, name)
            fn.restype, fn.argtypes = res, args
        x.XInitThreads()
        self.d = x.XOpenDisplay(None)
        if not self.d:
            raise RuntimeError("could not connect to the X server")
        x.XSetErrorHandler(ct.cast(_ignore, P))
        self.root = x.XDefaultRootWindow(self.d)
        self.atoms: dict[str, int] = {}

    def atom(self, name: str) -> int:
        if name not in self.atoms:
            with self.lock:
                self.atoms[name] = self.x.XInternAtom(self.d, name.encode(), 0)
        return self.atoms[name]

    def prop(self, window: int, name: str):
        """A window property: a list of numbers (32-bit ones) or bytes; None when absent."""
        kind, fmt, n, left, data = ct.c_ulong(), ct.c_int(), ct.c_ulong(), ct.c_ulong(), ct.c_void_p()
        with self.lock:
            bad = self.x.XGetWindowProperty(self.d, window, self.atom(name), 0, 65536, 0, 0, ct.byref(kind),
                                            ct.byref(fmt), ct.byref(n), ct.byref(left), ct.byref(data))
            if bad or not data.value:
                return None
            try:
                if fmt.value == 32:  # Xlib hands 32-bit items over as C longs
                    return list(ct.cast(data, ct.POINTER(ct.c_ulong))[: n.value])
                return ct.string_at(data, n.value * fmt.value // 8)
            finally:
                self.x.XFree(data)

    def title(self, window: int) -> str:
        raw = self.prop(window, "_NET_WM_NAME") or self.prop(window, "WM_NAME") or b""
        return raw.decode("utf-8", "replace") if isinstance(raw, bytes) else ""

    def pid(self, window: int) -> int:
        return int((self.prop(window, "_NET_WM_PID") or [0])[0])

    def front(self) -> int:
        return int((self.prop(self.root, "_NET_ACTIVE_WINDOW") or [0])[0])

    def windows(self) -> list[int]:
        """The window manager's windows, front first."""
        ids = self.prop(self.root, "_NET_CLIENT_LIST_STACKING") or self.prop(self.root, "_NET_CLIENT_LIST") or []
        return [int(w) for w in reversed(ids)]

    def is_tool(self, window: int) -> bool:
        kinds = self.prop(window, "_NET_WM_WINDOW_TYPE") or []
        return any(self.atom(f"_NET_WM_WINDOW_TYPE_{k}") in kinds for k in ("DESKTOP", "DOCK", "TOOLBAR", "SPLASH"))

    def origin(self, window: int) -> tuple[int, int]:
        x, y, child = ct.c_int(), ct.c_int(), ct.c_ulong()
        with self.lock:
            self.x.XTranslateCoordinates(self.d, window, self.root, 0, 0, ct.byref(x), ct.byref(y), ct.byref(child))
        return x.value, y.value

    def size(self, window: int) -> tuple[int, int]:
        root, x, y = ct.c_ulong(), ct.c_int(), ct.c_int()
        w, h, border, depth = ct.c_uint(), ct.c_uint(), ct.c_uint(), ct.c_uint()
        with self.lock:
            if not self.x.XGetGeometry(self.d, window, ct.byref(root), ct.byref(x), ct.byref(y), ct.byref(w),
                                       ct.byref(h), ct.byref(border), ct.byref(depth)):
                return 0, 0
        return w.value, h.value

    def box(self, window: int) -> tuple[int, int, int, int]:
        """(left, top, width, height) of the window on the screen, without a GTK window's invisible shadow."""
        return frame_box(self.origin(window), self.size(window), self.prop(window, "_GTK_FRAME_EXTENTS"))

    def shifted(self, sym: int, code: int) -> bool:
        """Whether this key gives `sym` only with Shift ("+" on the "=" key)."""
        with self.lock:
            return self.x.XkbKeycodeToKeysym(self.d, code, 0, 0) != sym and self.x.XkbKeycodeToKeysym(self.d, code, 0, 1) == sym

    def activate(self, window: int) -> None:
        ev = _Event()
        ev.client.type, ev.client.window = 33, window  # ClientMessage
        ev.client.message_type, ev.client.format = self.atom("_NET_ACTIVE_WINDOW"), 32
        ev.client.data[0] = 2  # asked for by the person (a pager), so it is not refused
        with self.lock:
            self.x.XSendEvent(self.d, self.root, 0, 0x180000, ct.byref(ev))  # substructure redirect and notify
            self.x.XFlush(self.d)

    def cursor(self) -> tuple[int, int]:
        a, b, x, y = ct.c_ulong(), ct.c_ulong(), ct.c_int(), ct.c_int()
        i, j, mask = ct.c_int(), ct.c_int(), ct.c_uint()
        with self.lock:
            self.x.XQueryPointer(self.d, self.root, ct.byref(a), ct.byref(b), ct.byref(x), ct.byref(y),
                                 ct.byref(i), ct.byref(j), ct.byref(mask))
        return x.value, y.value

    def keys_down(self, syms: list[int]) -> bool:
        """True while all these keys are held, in any app."""
        state = (ct.c_ubyte * 32)()
        with self.lock:
            self.x.XQueryKeymap(self.d, state)
            codes = [self.x.XKeysymToKeycode(self.d, s) for s in syms]
        return all(c and state[c // 8] >> (c % 8) & 1 for c in codes)


def frame_box(origin: tuple[int, int], size: tuple[int, int], frame) -> tuple[int, int, int, int]:
    """A window's box from its origin, its size and its _GTK_FRAME_EXTENTS
    (left, right, top, bottom: the invisible shadow drawn around a GTK window)."""
    (x, y), (w, h) = origin, size
    if frame and len(frame) == 4:
        left, right, top, bottom = (int(v) for v in frame)
        x, y, w, h = x + left, y + top, w - left - right, h - top - bottom
    return x, y, max(0, w), max(0, h)


_desk: XDesk | None = None
_desk_lock = threading.Lock()


def desk() -> XDesk:  # pragma: no cover - needs an X server
    global _desk
    with _desk_lock:
        if _desk is None:
            _desk = XDesk()
        return _desk


def foreground() -> int:  # pragma: no cover - needs an X server
    return desk().front()


def foreground_title() -> str:  # pragma: no cover - needs an X server
    window = desk().front()
    return desk().title(window) if window else ""


def foreground_rect() -> tuple[int, int, int, int] | None:  # pragma: no cover - needs an X server
    window = desk().front()
    if not window or desk().pid(window) == os.getpid():
        return None
    box = desk().box(window)
    return box if box[2] > 0 and box[3] > 0 else None


def open_windows() -> list[tuple[int, str]]:  # pragma: no cover - needs an X server
    d, mine, found = desk(), os.getpid(), []
    for window in d.windows():
        title = clip(d.title(window), 60)
        if title and not title.startswith("Flitli") and not d.is_tool(window) and d.pid(window) != mine:
            found.append((window, title))
    return found


def bring_to_front(name: str) -> str | None:  # pragma: no cover - needs an X server
    want = name.lower().strip()
    for window, title in open_windows():
        if want and want in title.lower():
            desk().activate(window)
            return title
    return None


def keys_down(*names: str) -> bool:  # pragma: no cover - needs an X server
    return desk().keys_down([s for n in names for s in combo_syms(n)])


# --------------------------------------------------------- mouse and keyboard
class Linux(Hands):  # pragma: no cover - drives the real mouse and keyboard
    def __init__(self) -> None:
        why = problem()
        if why:
            raise RuntimeError(why)
        self.desk = desk()
        self.t = _lib("libXtst.so.6", "libXtst.so")
        P, N, U, W = ct.c_void_p, ct.c_int, ct.c_uint, ct.c_ulong
        self.t.XTestFakeMotionEvent.argtypes = [P, N, N, N, W]
        self.t.XTestFakeButtonEvent.argtypes = [P, U, N, W]
        self.t.XTestFakeKeyEvent.argtypes = [P, U, N, W]
        try:
            self.ss = _lib("libXss.so.1", "libXss.so")
            self.ss.XScreenSaverQueryInfo.argtypes = [P, W, ct.POINTER(_Idle)]
        except RuntimeError:  # optional: only tells the person's input from an app moving the pointer
            self.ss = None
        self.last_sent = 0.0
        self._borrowed: dict[int, int] = {}  # keysym -> the spare key it was put on

    def _sent(self) -> None:
        self.desk.x.XFlush(self.desk.d)
        self.last_sent = time.monotonic()

    def human_input(self) -> bool:
        if self.ss is None:
            return True
        info = _Idle()
        with self.desk.lock:
            if not self.ss.XScreenSaverQueryInfo(self.desk.d, self.desk.root, ct.byref(info)):
                return True
        return time.monotonic() - info.idle / 1000 - self.last_sent > 0.15

    def cursor(self) -> tuple[int, int]:
        return self.desk.cursor()

    def move(self, x: int, y: int) -> None:
        with self.desk.lock:
            self.t.XTestFakeMotionEvent(self.desk.d, -1, int(x), int(y), 0)
            self._sent()

    def _button(self, button: int) -> None:
        with self.desk.lock:
            self.t.XTestFakeButtonEvent(self.desk.d, button, 1, 0)
            self.t.XTestFakeButtonEvent(self.desk.d, button, 0, 0)
            self._sent()

    def click(self, x: int, y: int, button: str = "left", times: int = 1) -> None:
        self.move(x, y)
        time.sleep(0.05)
        for _ in range(times):
            self._button(3 if button == "right" else 1)
            time.sleep(0.06)

    def scroll(self, x: int, y: int, amount: int) -> None:
        self.move(x, y)
        for _ in range(min(50, abs(amount))):
            self._button(4 if amount > 0 else 5)
            time.sleep(0.01)

    def open_app(self, name: str) -> None:
        command = launch_command(name)
        if command is None:
            raise RuntimeError(f"there is no program called {name!r} on this computer")
        subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
        time.sleep(1.2)

    # A usual keyboard layout has no key for Indian letters, so each letter is
    # put on an unused key for as long as it is needed.
    def _layout(self) -> tuple[dict[int, tuple[int, bool]], list[int], int]:
        """({keysym: (key code, needs Shift)}, unused key codes, keysyms per key)."""
        x, d = self.desk.x, self.desk.d
        low, high, per = ct.c_int(), ct.c_int(), ct.c_int()
        x.XDisplayKeycodes(d, ct.byref(low), ct.byref(high))
        count = high.value - low.value + 1
        table = x.XGetKeyboardMapping(d, low.value, count, ct.byref(per))
        keys: dict[int, tuple[int, bool]] = {}
        spare = []
        for i in range(count):
            row = table[i * per.value:(i + 1) * per.value]
            if not any(row):
                spare.append(low.value + i)
            for level in (0, 1):
                if level < len(row) and row[level]:
                    keys.setdefault(int(row[level]), (low.value + i, level == 1))
        x.XFree(ct.cast(table, ct.c_void_p))
        return keys, spare, per.value

    def _put(self, code: int, sym: int) -> None:
        row = (ct.c_ulong * self._per)(*([sym] * min(2, self._per)))  # the same letter with and without Shift
        self.desk.x.XChangeKeyboardMapping(self.desk.d, code, self._per, row, 1)

    def _tap(self, sym: int) -> None:
        if sym in self._borrowed:
            code, shift = self._borrowed[sym], False
        else:
            code, shift = self._keys[sym]
            lights = ct.c_uint()
            self.desk.x.XkbGetIndicatorState(self.desk.d, 0x100, ct.byref(lights))
            if lights.value & 1 and sym < 0x100 and chr(sym).isalpha():  # Caps Lock is on
                shift = not shift
        hold = self._keys.get(SHIFT, (0, False))[0] if shift else 0
        t, d = self.t, self.desk.d
        if hold:
            t.XTestFakeKeyEvent(d, hold, 1, 0)
        t.XTestFakeKeyEvent(d, code, 1, 0)
        t.XTestFakeKeyEvent(d, code, 0, 0)
        if hold:
            t.XTestFakeKeyEvent(d, hold, 0, 0)
        self._sent()

    def type_text(self, text: str, on_progress=None, cps: float = 45.0, stopped=None) -> None:
        with self.desk.lock:
            self._keys, self._spare, self._per = self._layout()
        try:
            super().type_text(text, on_progress, cps, stopped)
        finally:
            if self._borrowed:
                time.sleep(0.2)  # let the app read the last keys before their letters go away
                with self.desk.lock:
                    for code in self._borrowed.values():
                        self._put(code, 0)
                    self.desk.x.XSync(self.desk.d, 0)
                self._borrowed.clear()

    def _type_char(self, ch: str) -> None:
        if ch == "\n":
            self.press("enter")
            return
        if ch == "\r":
            return
        sym = keysym(ch)
        with self.desk.lock:
            if sym not in self._keys and sym not in self._borrowed:
                if len(self._borrowed) < len(self._spare):
                    code = self._spare[len(self._borrowed)]
                elif self._borrowed:  # all in use: take back the one borrowed longest ago
                    time.sleep(0.1)
                    code = self._borrowed.pop(next(iter(self._borrowed)))
                else:
                    raise RuntimeError(f"the keyboard layout can't type {ch!r}")
                self._put(code, sym)
                self.desk.x.XSync(self.desk.d, 0)
                self._borrowed[sym] = code
                time.sleep(0.03)  # apps need a moment to learn the new key
            self._tap(sym)

    def press(self, combo: str) -> None:
        with self.desk.lock:
            syms = combo_syms(combo)
            codes = [self.desk.x.XKeysymToKeycode(self.desk.d, s) for s in syms]
            if not codes or not all(codes):
                raise ValueError(f"this keyboard layout has no key for {combo!r}")
            shift = self.desk.x.XKeysymToKeycode(self.desk.d, SHIFT)
            if shift not in codes and any(self.desk.shifted(s, c) for s, c in zip(syms, codes)):
                codes.insert(0, shift)  # "ctrl+plus": "+" is Shift and "="
            for c in codes:
                self.t.XTestFakeKeyEvent(self.desk.d, c, 1, 0)
            for c in reversed(codes):
                self.t.XTestFakeKeyEvent(self.desk.d, c, 0, 0)
            self._sent()


def launch_command(name: str, folders: list[Path] | None = None) -> list[str] | None:
    """How to start a program: by its command, or by its name in the app menu
    ("Text Editor" -> the .desktop file with that name)."""
    exe = shutil.which(name) or shutil.which(name.lower().replace(" ", "-"))
    if exe:
        return [exe]
    if folders is None:
        data = [os.environ.get("XDG_DATA_HOME") or "~/.local/share",
                *(os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":"),
                "/var/lib/snapd/desktop", "/var/lib/flatpak/exports/share"]
        folders = [Path(d).expanduser() / "applications" for d in data if d]
    want, partial = name.lower().strip(), None
    for folder in folders:
        for file in sorted(folder.glob("*.desktop")) if folder.is_dir() else []:
            try:
                entry = file.read_text(encoding="utf-8", errors="replace").split("\n[")[0]
            except OSError:
                continue
            title = re.search(r"^Name=(.*)$", entry, re.M)
            if not title or re.search(r"^(NoDisplay|Hidden)=true", entry, re.M | re.I):
                continue
            if title[1].lower().strip() == want:
                return ["gtk-launch", file.name]
            if want in title[1].lower() and partial is None:
                partial = ["gtk-launch", file.name]
    return partial


# ------------------------------------------------------------- controls list
class _Rect(ct.Structure):
    _fields_ = [("x", ct.c_int), ("y", ct.c_int), ("width", ct.c_int), ("height", ct.c_int)]


def raw_item(role: str, name: str, box: tuple[int, int, int, int], states: set[int], value: str = "") -> dict | None:
    """One AT-SPI element in the shape `elements.pick` takes; None when it is
    neither a control nor text."""
    kind = ROLES.get(role)
    if kind is None:
        return None
    secret = role == "password text"
    if role == "text" and S_EDITABLE not in states:
        kind, name, value = "Text", name or value, ""  # a read-only text view
    return {"kind": kind, "name": name, "box": box, "focused": S_FOCUSED in states,
            "enabled": S_SENSITIVE in states, "offscreen": S_SHOWING not in states,
            "password": secret, "value": "" if secret else value}


class Reader:  # pragma: no cover - needs a Linux desktop
    """Reads the active window through libatspi. Use it on the thread that made it."""

    def __init__(self) -> None:
        why = problem()
        if why:
            raise RuntimeError(why)
        self.desk = desk()
        a = self.a = _lib("libatspi.so.0", "libatspi.so")
        self.g = _lib("libgobject-2.0.so.0")
        self.glib = _lib("libglib-2.0.so.0")
        P, N = ct.c_void_p, ct.c_int
        for name, res, args in (
            ("atspi_init", N, []), ("atspi_set_timeout", None, [N, N]), ("atspi_get_desktop", P, [N]),
            ("atspi_accessible_get_child_count", N, [P, P]), ("atspi_accessible_get_child_at_index", P, [P, N, P]),
            ("atspi_accessible_get_process_id", ct.c_uint, [P, P]), ("atspi_accessible_get_name", P, [P, P]),
            ("atspi_accessible_get_role_name", P, [P, P]), ("atspi_accessible_get_state_set", P, [P]),
            ("atspi_state_set_contains", N, [P, N]), ("atspi_accessible_get_component_iface", P, [P]),
            ("atspi_component_get_extents", ct.POINTER(_Rect), [P, N, P]),
            ("atspi_accessible_get_text_iface", P, [P]), ("atspi_text_get_character_count", N, [P, P]),
            ("atspi_text_get_text", P, [P, N, N, P]), ("atspi_accessible_clear_cache", None, [P]),
        ):
            fn = getattr(a, name)
            fn.restype, fn.argtypes = res, args
        for lib, name in ((self.g, "g_object_unref"), (self.glib, "g_free"), (self.glib, "g_error_free")):
            getattr(lib, name).argtypes, getattr(lib, name).restype = [P], None
        if a.atspi_init() not in (0, 1):
            raise RuntimeError("the accessibility service (AT-SPI) did not start; install at-spi2-core")
        a.atspi_set_timeout(800, 2000)  # an app that hangs must not hang Flitli

    def _call(self, fn, *args):
        """Call an AT-SPI function that takes a GError** last; None on an error."""
        err = ct.c_void_p()
        out = fn(*args, ct.byref(err))
        if err.value:
            self.glib.g_error_free(err)
            return None
        return out

    def _text(self, fn, *args) -> str:
        p = self._call(fn, *args)
        if not p:
            return ""
        try:
            return ct.string_at(p).decode("utf-8", "replace")
        finally:
            self.glib.g_free(p)

    def _children(self, node):
        for i in range(min(self._call(self.a.atspi_accessible_get_child_count, node) or 0, 500)):
            child = self._call(self.a.atspi_accessible_get_child_at_index, node, i)
            if child:
                yield child

    def _states(self, node) -> set[int]:
        s = self.a.atspi_accessible_get_state_set(node)
        if not s:
            return set()
        try:
            return {n for n in (S_ACTIVE, S_EDITABLE, S_FOCUSED, S_SENSITIVE, S_SHOWING)
                    if self.a.atspi_state_set_contains(s, n)}
        finally:
            self.g.g_object_unref(s)

    def _box(self, node) -> tuple[int, int, int, int]:
        comp = self.a.atspi_accessible_get_component_iface(node)
        if not comp:
            return 0, 0, 0, 0
        try:
            r = self._call(self.a.atspi_component_get_extents, comp, 0)  # 0: screen coordinates
            if not r:
                return 0, 0, 0, 0
            box = r.contents.x, r.contents.y, r.contents.width, r.contents.height
            self.glib.g_free(ct.cast(r, ct.c_void_p))
            return box
        finally:
            self.g.g_object_unref(comp)

    def _value(self, node) -> str:
        text = self.a.atspi_accessible_get_text_iface(node)
        if not text:
            return ""
        try:
            n = self._call(self.a.atspi_text_get_character_count, text) or 0
            return self._text(self.a.atspi_text_get_text, text, 0, min(n, 200)) if n > 0 else ""
        finally:
            self.g.g_object_unref(text)

    def _window(self, pid: int, title: str):
        """The active window's AT-SPI element (the caller unrefs it), or None.
        It must belong to the same program, and be active or have the same title."""
        root = self.a.atspi_get_desktop(0)
        if not root:
            return None
        best, score = None, 0
        self.a.atspi_accessible_clear_cache(root)
        for app in self._children(root):
            if not pid or self._call(self.a.atspi_accessible_get_process_id, app) == pid:
                for top in self._children(app):
                    same = bool(title) and self._text(self.a.atspi_accessible_get_name, top) == title
                    points = 2 * same + (S_ACTIVE in self._states(top))
                    if points > score and (pid or same):
                        if best:
                            self.g.g_object_unref(best)
                        best, score = top, points
                    else:
                        self.g.g_object_unref(top)
            self.g.g_object_unref(app)
        self.g.g_object_unref(root)
        return best

    def snapshot(self, most: int = MAX_ITEMS) -> Snapshot:
        window = self.desk.front()
        others = [t for w, t in open_windows() if w != window][:12]
        if not window:
            return Snapshot("", [], others)
        title = self.desk.title(window)
        top = self._window(self.desk.pid(window), title)
        if top is None:  # the app has no accessibility support: the model gets a picture
            return Snapshot(clip(title, 80), [], others, window)
        self.a.atspi_accessible_clear_cache(top)  # read it as it is now
        dx = dy = 0
        if self._box(top)[:2] == (0, 0):  # GTK 4 gives places inside the window, not on the screen
            dx, dy = self.desk.origin(window)
            frame = self.desk.prop(window, "_GTK_FRAME_EXTENTS")  # the invisible shadow around the window
            if frame and len(frame) == 4:
                dx, dy = dx + frame[0], dy + frame[2]
        raw: list[dict] = []
        end, seen, todo = time.monotonic() + READ_S, 0, [top]
        while todo:
            node = todo.pop()
            seen += 1
            try:
                if seen > MAX_NODES or time.monotonic() > end:
                    continue  # only give back what is left
                role = self._text(self.a.atspi_accessible_get_role_name, node)
                states = self._states(node)
                if node != top and S_SHOWING not in states:
                    continue  # a hidden page or a closed menu, with everything in it
                if role in ROLES:
                    x, y, w, h = self._box(node)
                    wants = ROLES[role] in VALUED and role != "password text"
                    raw.append(raw_item(role, self._text(self.a.atspi_accessible_get_name, node),
                                        (x + dx, y + dy, w, h), states, self._value(node) if wants else ""))
                if role != "terminal":
                    todo.extend(self._children(node))
            finally:
                self.g.g_object_unref(node)
        return Snapshot(clip(title, 80), pick(raw, most), others, window)


if __name__ == "__main__":  # python -m flitli.screen.linux: the controls Flitli sees in front
    print(problem() or Reader().snapshot().to_text())
