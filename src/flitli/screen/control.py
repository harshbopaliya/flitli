"""Mouse and keyboard, the way a person uses them. Windows (through SendInput)
is here; mac.py and linux.py have the same methods. Coordinates are screen
pixels (on a Mac points, which can be two pixels each)."""

from __future__ import annotations

import sys
import time

KEYS = {
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "space": 0x20,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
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


def dpi_aware() -> None:  # pragma: no cover - Windows only
    """Use real screen pixels everywhere (screenshots, clicks and Flitli's own
    windows), not Windows' scaled ones. Call before any window opens."""
    if sys.platform != "win32":
        return
    import ctypes

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass


class Hands:
    """What is the same on every system. Each system adds move, click, scroll,
    press, _type_char, cursor, human_input and open_app."""

    def focus(self, name: str) -> str | None:
        """Bring the window whose title contains `name` to the front."""
        from .elements import bring_to_front

        title = bring_to_front(name)
        time.sleep(0.2)
        return title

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

    def caret(self) -> tuple[int, int] | None:
        return None

    @staticmethod
    def shortcut(combo: str) -> str:
        """A shortcut the person said ("ctrl s"), as this system's own keys."""
        return combo


def make_control() -> Hands:
    """The mouse and keyboard of this computer. Raises RuntimeError with a
    plain reason when they can't be used."""
    if sys.platform == "win32":
        return Windows()
    if sys.platform == "darwin":
        from .mac import Mac

        return Mac()
    if sys.platform.startswith("linux"):
        from .linux import Linux

        return Linux()
    raise RuntimeError(f"it does not work on {sys.platform} yet")


class Windows(Hands):  # pragma: no cover - drives the real mouse and keyboard
    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self.ctypes, self.user32 = ctypes, ctypes.windll.user32
        try:  # screen pixels, not scaled ones, so screenshots and clicks agree
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass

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
        return (info.dwTime - getattr(self, "last_sent", 0)) & 0xFFFFFFFF > 150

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

    def cursor(self) -> tuple[int, int]:
        from ctypes import wintypes

        pt = wintypes.POINT()
        self.user32.GetCursorPos(self.ctypes.byref(pt))
        return pt.x, pt.y

    def click(self, x: int, y: int, button: str = "left", times: int = 1) -> None:
        self.move(x, y)
        time.sleep(0.05)
        down, up = (0x0008, 0x0010) if button == "right" else (0x0002, 0x0004)
        for _ in range(times):
            self._send(self._mouse(down), self._mouse(up))
            time.sleep(0.06)

    def scroll(self, x: int, y: int, amount: int) -> None:
        self.move(x, y)
        self._send(self._mouse(0x0800, (amount * 120) & 0xFFFFFFFF))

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
