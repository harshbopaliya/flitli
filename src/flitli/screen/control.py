"""Mouse and keyboard, the way a person uses them (Windows, through
SendInput). Coordinates are screen pixels."""

from __future__ import annotations

import sys
import time
from typing import Callable

HUMAN_MS = 50  # input this long after the agent's own is the person's: its own is stamped within a few ms
DRAG_STEPS = 16  # moves between button down and up, so apps see the pointer travel
DRAG_PAUSE_S = 0.02  # between those moves: some apps ignore a drag that is too fast (the drag_pause_ms setting)

KEYS = {
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "space": 0x20,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "printscreen": 0x2C, "prtsc": 0x2C,
    "plus": 0xBB, "minus": 0xBD,  # the =/+ and -/_ keys: Ctrl+plus and Ctrl+minus zoom
    "ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B, "windows": 0x5B,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
}


def key_codes(combo: str) -> list[int]:
    """'ctrl+s' -> [0x11, 0x53]; 'alt+f4' -> [0x12, 0x73]."""
    codes = []
    for part in combo.lower().replace(" ", "").split("+"):
        if not part:
            continue
        if part in KEYS:
            codes.append(KEYS[part])
        elif len(part) == 1 and part.isalnum():
            codes.append(ord(part.upper()))
        else:
            raise ValueError(f"unknown key {part!r}")
    return codes


def path(x1: float, y1: float, x2: float, y2: float, steps: int = DRAG_STEPS) -> list[tuple[int, int]]:
    """Points from just after the start to the end, evenly spaced."""
    steps = max(1, int(steps))
    return [(round(x1 + (x2 - x1) * i / steps), round(y1 + (y2 - y1) * i / steps)) for i in range(1, steps + 1)]


def drag(control, x1: int, y1: int, x2: int, y2: int, steps: int = DRAG_STEPS, pause: float = DRAG_PAUSE_S,
         button: str = "left", sleep: Callable[[float], None] = time.sleep,
         stopped: Callable[[], bool] = lambda: False) -> None:
    """Press at the start, move in small steps so the app sees motion, and
    release at the end. The button is released even if a move fails or the
    task is stopped midway, so it is never left held down.

    `control` needs glide(x, y) (a real pointer move) and button(down, which)."""
    control.glide(x1, y1)
    sleep(pause)
    control.button(True, button)
    try:
        sleep(pause)
        for x, y in path(x1, y1, x2, y2, steps):
            if stopped():
                break
            control.glide(x, y)
            sleep(pause)
    finally:
        control.button(False, button)


class RealMouse:  # pragma: no cover - needs Windows
    """Watches the person's own mouse while Flitli draws. While `held` is on
    (one line, a few hundredths of a second) their movement is left out, so it
    can't bend the line; `moved` counts how far they moved since it was reset."""

    def __init__(self) -> None:
        self.held, self.moved = False, 0.0
        self._thread_id, self._thread = 0, None

    def __enter__(self) -> "RealMouse":
        import threading

        ready = threading.Event()
        self._thread = threading.Thread(target=self._pump, args=(ready,), name="flitli-real-mouse", daemon=True)
        self._thread.start()
        ready.wait(1)
        return self

    def __exit__(self, *_exc) -> None:
        import ctypes

        self.held = False
        if self._thread_id:
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, 0x0012, 0, 0)  # WM_QUIT
            self._thread.join(1)

    def _pump(self, ready) -> None:
        import ctypes
        from ctypes import wintypes

        class Info(ctypes.Structure):
            _fields_ = [("pt", wintypes.POINT), ("data", wintypes.DWORD), ("flags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]

        user32 = ctypes.WinDLL("user32")
        proc = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        user32.SetWindowsHookExW.argtypes = (ctypes.c_int, proc, wintypes.HINSTANCE, wintypes.DWORD)
        user32.SetWindowsHookExW.restype = wintypes.HHOOK
        user32.CallNextHookEx.argtypes = (wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        user32.CallNextHookEx.restype = ctypes.c_ssize_t
        user32.UnhookWindowsHookEx.argtypes = (wintypes.HHOOK,)
        here = wintypes.POINT()

        @proc
        def on_mouse(code, what, where):
            if code == 0:
                info = ctypes.cast(where, ctypes.POINTER(Info)).contents
                if not info.flags & 1:  # 1: sent by a program, so by Flitli
                    user32.GetCursorPos(ctypes.byref(here))
                    self.moved += abs(info.pt.x - here.x) + abs(info.pt.y - here.y) if what == 0x0200 else 100
                    if self.held:
                        return 1
            return user32.CallNextHookEx(None, code, what, where)

        hook = user32.SetWindowsHookExW(14, on_mouse, None, 0)
        self._thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
        ready.set()
        while hook and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass
        if hook:
            user32.UnhookWindowsHookEx(hook)


def dpi_aware() -> None:  # pragma: no cover - Windows only
    """Use real screen pixels everywhere (screenshots, clicks and Flitli's own
    windows), not Windows' scaled ones. Call before any window opens."""
    if sys.platform != "win32":
        return
    import ctypes

    try:  # per-monitor v2: right on every monitor, also when a window moves between scalings
        if ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass


class Windows:  # pragma: no cover - drives the real mouse and keyboard
    def __init__(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("the screen agent works on Windows for now")
        import ctypes
        from ctypes import wintypes

        self.ctypes, self.user32 = ctypes, ctypes.windll.user32
        dpi_aware()  # screen pixels, not scaled ones, so screenshots and clicks agree

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

        class _U(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("pad", ctypes.c_byte * 32)]

        class INPUT(ctypes.Structure):
            _fields_ = [("type", wintypes.DWORD), ("u", _U)]

        self.KEYBDINPUT, self.MOUSEINPUT, self.INPUT = KEYBDINPUT, MOUSEINPUT, INPUT

    def _send(self, *inputs) -> None:
        arr = (self.INPUT * len(inputs))(*inputs)
        self.user32.SendInput(len(inputs), arr, self.ctypes.sizeof(self.INPUT))
        self.last_sent = self.ctypes.windll.kernel32.GetTickCount()

    def human_input(self) -> bool:
        """True when the person pressed a key or moved the mouse after the
        agent's own last input (Windows' last-input clock, in ms)."""
        from ctypes import wintypes

        class LASTINPUTINFO(self.ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

        info = LASTINPUTINFO(self.ctypes.sizeof(LASTINPUTINFO), 0)
        if not self.user32.GetLastInputInfo(self.ctypes.byref(info)):
            return True
        return HUMAN_MS < (info.dwTime - getattr(self, "last_sent", 0)) & 0xFFFFFFFF < 0x80000000

    def _key(self, vk: int = 0, scan: int = 0, flags: int = 0):
        inp = self.INPUT(type=1)
        inp.u.ki = self.KEYBDINPUT(vk, scan, flags, 0, 0)
        return inp

    def _mouse(self, flags: int, data: int = 0):
        inp = self.INPUT(type=0)
        inp.u.mi = self.MOUSEINPUT(0, 0, data, flags, 0, 0)
        return inp

    def move(self, x: int, y: int) -> None:
        self.user32.SetCursorPos(int(x), int(y))
        self.last_sent = self.ctypes.windll.kernel32.GetTickCount()

    def open_app(self, name: str) -> None:
        """Start a program by name (as the Run box would) and give it a moment."""
        import os

        os.startfile(name)
        time.sleep(1.2)

    def focus(self, name: str) -> str | None:
        """Bring the window whose title contains `name` to the front."""
        from .elements import bring_to_front

        title = bring_to_front(name)
        time.sleep(0.2)
        return title

    def cursor(self) -> tuple[int, int]:
        from ctypes import wintypes

        pt = wintypes.POINT()
        self.user32.GetCursorPos(self.ctypes.byref(pt))
        return pt.x, pt.y

    def click(self, x: int, y: int, button: str = "left", times: int = 1) -> None:
        self.move(x, y)
        time.sleep(0.05)
        down, up = (0x0008, 0x0010) if button == "right" else (0x0002, 0x0004)
        for _ in range(times):  # the place goes with the click: a hand may have moved the pointer meanwhile
            self._send(self._to(x, y), self._mouse(down), self._mouse(up))
            time.sleep(0.06)

    def glide(self, x: int, y: int) -> None:
        """Move the pointer with a real mouse-move input (apps follow it during a drag)."""
        self._send(self._to(x, y))

    def stroke(self, points) -> None:
        """Press at the first point, go through the others and release, sent as
        one: a hand on the real mouse can't get in between."""
        first, *rest = points
        self._send(self._to(*first), self._mouse(0x0002), *[self._to(*p) for p in rest], self._mouse(0x0004))

    def _to(self, x: int, y: int):
        left, top = self.user32.GetSystemMetrics(76), self.user32.GetSystemMetrics(77)  # the virtual desktop
        width = max(1, self.user32.GetSystemMetrics(78) - 1)
        height = max(1, self.user32.GetSystemMetrics(79) - 1)
        inp = self.INPUT(type=0)
        inp.u.mi = self.MOUSEINPUT(round((int(x) - left) * 65535 / width), round((int(y) - top) * 65535 / height),
                                   0, 0x0001 | 0x2000 | 0x4000 | 0x8000, 0, 0)  # move, each one kept, whole desktop, absolute
        return inp

    def button(self, down: bool, which: str = "left") -> None:
        """Press or release a mouse button where the pointer is."""
        flags = (0x0008, 0x0010) if which == "right" else (0x0002, 0x0004)
        self._send(self._mouse(flags[0] if down else flags[1]))

    def drag(self, x1: int, y1: int, x2: int, y2: int, steps: int = DRAG_STEPS, pause: float = DRAG_PAUSE_S,
             stopped=lambda: False) -> None:
        drag(self, x1, y1, x2, y2, steps, pause, stopped=stopped)

    def scroll(self, x: int, y: int, amount: int) -> None:
        self.move(x, y)
        self._send(self._to(x, y), self._mouse(0x0800, (amount * 120) & 0xFFFFFFFF))

    def type_text(self, text: str, on_progress=None, cps: float = 45.0, stopped=None) -> None:
        """Type visibly: one character at a time (1/cps apart); long text goes
        in chunks so it still takes under about 2.5 s. on_progress(n) gets the
        count of characters typed after each chunk; `stopped()` ends it early."""
        chars = list(text)
        total = len(chars)
        chunk = 1 if total <= 80 else -(-total // max(1, int(2.5 * cps)))
        delay = 1.0 / cps if total <= 80 else 2.5 / (-(-total // chunk))
        done = 0
        while done < total:
            if stopped is not None and stopped():
                return
            for ch in chars[done:done + chunk]:
                self._type_char(ch)
            done = min(total, done + chunk)
            if on_progress:
                on_progress(done)
            time.sleep(delay)

    def _type_char(self, ch: str) -> None:
        if ch == "\n":
            self.press("enter")
            return
        units = ch.encode("utf-16-le")
        for i in range(0, len(units), 2):  # letters outside the basic plane come as two units
            code = int.from_bytes(units[i:i + 2], "little")
            self._send(self._key(scan=code, flags=0x0004), self._key(scan=code, flags=0x0004 | 0x0002))

    def caret(self) -> tuple[int, int] | None:
        """Screen position of the text caret in the focused window, or None."""
        try:
            ct, wt = self.ctypes, __import__("ctypes.wintypes", fromlist=["x"])

            class GUITHREADINFO(ct.Structure):
                _fields_ = [("cbSize", wt.DWORD), ("flags", wt.DWORD), ("hwndActive", wt.HWND),
                            ("hwndFocus", wt.HWND), ("hwndCapture", wt.HWND), ("hwndMenuOwner", wt.HWND),
                            ("hwndMoveSize", wt.HWND), ("hwndCaret", wt.HWND), ("rcCaret", wt.RECT)]

            info = GUITHREADINFO()
            info.cbSize = ct.sizeof(GUITHREADINFO)
            if not self.user32.GetGUIThreadInfo(0, ct.byref(info)) or not info.hwndCaret:
                return None
            pt = wt.POINT(info.rcCaret.left, (info.rcCaret.top + info.rcCaret.bottom) // 2)
            if not self.user32.ClientToScreen(info.hwndCaret, ct.byref(pt)):
                return None
            return pt.x, pt.y
        except Exception:
            return None

    def press(self, combo: str) -> None:
        codes = key_codes(combo)
        self._send(*[self._key(vk=c) for c in codes])
        self._send(*[self._key(vk=c, flags=0x0002) for c in reversed(codes)])
