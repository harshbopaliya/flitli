"""The screen as one small JSON, kept up to date in the background.

The models read this instead of a screenshot. A thread reads the front
window's controls (elements.py) whenever Windows says something changed, so
the JSON is ready before a task asks for it:

    {"window":"Report - Word","open":["w2: Bills - Excel (right)"],"focus":7,
     "button":{"12":"Save"},"edit":{"7":["Search","hello"]},"text":{"9":"Page 1"}}

The numbers are what a step names ("click 12"). There are no pixel positions:
Flitli keeps those and works out the click itself. The JSON lives in memory
only; nothing on the screen is written to disk.
"""

from __future__ import annotations

import json
import sys
import threading
import time
from typing import Callable

from .elements import ACTIONABLE, CACHE_S, READ_WAIT_S, Element, Snapshot, _same, foreground

POLL_S = 0.5  # how often the front window is checked when no event arrives
DEBOUNCE_S = 0.05  # changes come in bursts: read once for each burst
MIN_GAP_S = 0.25  # between two background reads
DUTY = 8  # a background read that took t is followed by at least t * DUTY of rest
THIN_RETRY_S = 0.35  # browsers and Electron apps fill their list only after someone first reads it
THIN_RETRIES = 3
THIN_WAIT_S = 1.2  # a task waits this long for such a list, once per window
GLANCE_S = 1.0  # a task's first look takes a list this new even while the screen is changing
EVENT_MAX_AGE_S = 60.0  # how long a list stays good while Windows reports every change
_now = time.perf_counter  # time.monotonic is too coarse on Windows to order a read and a change
FIELDS = {"Edit", "ComboBox", "CheckBox", "RadioButton", "Slider", "Document"}  # listed even without a name


# ------------------------------------------------------------ the JSON
def _dump(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def shown(snap: Snapshot, unnamed: bool = False) -> list[Element]:
    """The controls worth telling the model about: those it can name. A label
    that only repeats the button or list item around it is left out."""
    named: dict[str, list[tuple]] = {}
    for e in snap.items:
        if e.kind in ACTIONABLE and e.name:
            named.setdefault(e.name, []).append(e.box)

    def repeats(e: Element) -> bool:
        x, y = e.centre
        return any(l <= x <= l + w and t <= y <= t + h for l, t, w, h in named.get(e.name, ()))

    return [e for e in snap.items
            if (e.kind != "Text" or not repeats(e)) and (e.name or e.value or e.focused or unnamed or e.kind in FIELDS)]


def _groups(items: list[Element]) -> dict:
    out: dict[str, dict] = {}
    for e in items:
        out.setdefault(e.kind.lower(), {})[str(e.id)] = [e.name, e.value] if e.value and e.value != e.name else e.name
    return out


def encode(snap: Snapshot, unnamed: bool = False) -> str:
    """The whole window. `unnamed` also lists controls without a name (useful
    only next to a picture)."""
    items = shown(snap, unnamed)
    data: dict = {"window": snap.title}
    if snap.windows:
        data["open"] = snap.windows
    focus = next((e.id for e in items if e.focused), None)
    if focus is not None:
        data["focus"] = focus
    data.update(_groups(items))
    off = [e.id for e in items if not e.enabled]
    if off:
        data["disabled"] = off
    return _dump(data)


def encode_changes(before: Snapshot, after: Snapshot) -> str:
    """What changed between two numbered snapshots of one window."""
    def state(e: Element) -> tuple:
        return e.kind, e.name, e.value

    old, new = {e.id: e for e in shown(before)}, {e.id: e for e in shown(after)}
    data: dict = {}
    if after.title != before.title:
        data["window"] = after.title
    if after.windows != before.windows:
        data["open"] = after.windows
    focus = next((i for i, e in new.items() if e.focused), None)
    if focus != next((i for i, e in old.items() if e.focused), None):
        data["focus"] = focus
    for key, items in (("new", [e for i, e in new.items() if i not in old]),
                       ("changed", [e for i, e in new.items() if i in old and state(e) != state(old[i])])):
        if items:
            data[key] = _groups(items)
    gone = [i for i in old if i not in new]
    if gone:
        data["gone"] = gone
    for key, on in (("disabled", False), ("enabled", True)):
        ids = [i for i, e in new.items() if e.enabled is on and (old[i].enabled is not on if i in old else not on)]
        if ids:
            data[key] = ids
    return _dump(data)


# ------------------------------------------------------------ keeping it up to date
class LiveScreen:
    """Keeps the newest snapshot of the front window. One per Flitli; every
    screen task reads from it through view()."""

    def __init__(self, factory: Callable, window: Callable[[], int] = foreground, events: Callable | None = None,
                 wait_s: float = READ_WAIT_S, on_change: Callable[[Snapshot, float], None] | None = None) -> None:
        self.factory, self.window, self.wait_s, self.on_change = factory, window, wait_s, on_change
        self._events = events  # (on_change) -> a function that stops them; None: only the front window is checked
        self._cond = threading.Condition()
        self._ok: bool | None = None  # None until the reader is made (or failed)
        self._snap: Snapshot | None = None
        self._began = 0.0  # when the newest finished read began
        self._dirty_at = _now()  # when something last changed
        self._want_at = 0.0  # a task asked for a read begun at or after this
        self._filling = False  # the list is nearly empty and is being read again
        self._ask: tuple | None = None  # (what to call on the reader, answers): something to look up now
        self._stop = False
        self._has_events = False
        self._thread: threading.Thread | None = None
        self.reads = 0
        self.read_ms = 0.0  # the last read

    def start(self) -> "LiveScreen":
        with self._cond:
            if self._thread is None:
                self._thread = threading.Thread(target=self._loop, name="flitli-screen-json", daemon=True)
                self._thread.start()
        return self

    def close(self) -> None:
        """Never waits: a read may be stuck in a hung app."""
        with self._cond:
            self._stop = True
            self._cond.notify_all()

    @property
    def alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and not self._stop and self._ok is not False

    def mark_dirty(self) -> None:
        """Something on the screen changed. Safe from any thread."""
        with self._cond:
            self._dirty_at = _now()
            self._cond.notify_all()

    def json(self) -> str:
        """The newest JSON, "" before the first read."""
        with self._cond:
            return encode(self._snap) if self._snap is not None else ""

    def titles(self) -> tuple[str, list[str]]:
        """The front window's title and the other open windows'."""
        with self._cond:
            return (self._snap.title, list(self._snap.windows)) if self._snap is not None else ("", [])

    def _clean(self) -> bool:
        """The newest read began after the last change, in the window still in front."""
        snap = self._snap
        if snap is None or self._began <= self._dirty_at:
            return False
        if _now() - self._began > (EVENT_MAX_AGE_S if self._has_events else CACHE_S):
            return False
        return not snap.hwnd or snap.hwnd == self.window()

    def want(self, after: float) -> None:
        """Start a read now, unless one begun at or after `after` is there."""
        with self._cond:
            self._want_at = max(self._want_at, after)
            self._cond.notify_all()

    def read(self, after: float = 0.0, glance_s: float = 0.0) -> tuple[Snapshot | None, str]:
        """The controls, from a read begun at or after `after` (_now()
        time), and how they were got, as in Perception.get. A screen that
        never stops changing gives the newest read rather than waiting."""
        asked = _now()
        end = asked + self.wait_s
        with self._cond:
            snap = self._snap
            if snap is not None and snap.usable and self._began >= max(after, asked - glance_s) \
                    and snap.hwnd == self.window():
                return snap.copy(), "hit"
        with self._cond:
            pending = after > 0 and self._want_at >= after
            waited = False
            while True:
                if self._ok is False or self._stop:
                    return None, "none"
                ready = self._snap is not None and self._began >= after and (self._clean() or self._began >= asked)
                filling = ready and self._filling and _now() < asked + THIN_WAIT_S
                if ready and not filling:
                    return self._snap.copy(), "hit" if not waited else "early" if pending else "miss"
                waited = True
                if not filling:
                    self._want_at = max(self._want_at, asked if after <= self._began else after)
                    self._cond.notify_all()
                left = (asked + THIN_WAIT_S if filling else end) - _now()
                if left <= 0 and not filling:
                    return None, "slow"
                self._cond.wait(max(0.001, left))

    def at(self, x: int, y: int, wait_s: float = 0.4) -> list[Element]:
        """The controls at one place, read now; [] when that can't be told in time."""
        return self._answer(lambda reader: reader.at(x, y), wait_s) or []

    def look(self, hwnd: int, wait_s: float = 6.0) -> Snapshot | None:
        """The controls of any open window, also one that is not in front; None when that can't be told."""
        snap = self._answer(lambda reader: reader.snapshot(of=hwnd), wait_s)
        if snap is not None and not snap.usable:  # browsers fill their list only after someone first reads it
            time.sleep(THIN_RETRY_S)
            snap = self._answer(lambda reader: reader.snapshot(of=hwnd), wait_s) or snap
        return snap

    def controls(self, hwnd: int, wait_s: float = 6.0) -> list[dict] | None:
        """Every control of a window with its place, unsorted; None when that can't be told."""
        return self._answer(lambda reader: reader._controls(hwnd), wait_s)

    def _answer(self, call: Callable, wait_s: float):
        """What `call(reader)` gives on the reading thread, or None."""
        answers: list = []
        end = _now() + wait_s
        with self._cond:
            while (self._ask is not None or self._ok is None) and not self._stop and _now() < end:  # its turn, or just started
                self._cond.wait(max(0.001, end - _now()))
            if self._ok is not True or self._stop or _now() >= end:
                return None
            self._ask = (call, answers)
            self._cond.notify_all()
            while not answers and _now() < end:
                self._cond.wait(max(0.001, end - _now()))
            return answers[0] if answers else None

    def view(self) -> "View":
        return View(self)

    def _loop(self) -> None:
        stop_events = None
        try:
            reader = self.factory()
        except Exception:  # no control list on this computer
            reader = None
        if reader is not None and self._events is not None:
            try:
                stop_events = self._events(self.mark_dirty)
            except Exception:  # without events the front window is still checked
                stop_events = None
        with self._cond:
            self._ok, self._has_events = reader is not None, stop_events is not None
            self._cond.notify_all()
        try:
            if reader is not None:
                self._read_on(reader)
        finally:
            if stop_events is not None:
                stop_events()

    def _read_on(self, reader) -> None:
        rest_until = 0.0
        thin_at, thin_left, thin_for = 0.0, 0, None
        while True:
            with self._cond:
                while not self._stop and self._ask is None:
                    now = _now()
                    if self._want_at > self._began:
                        break  # a task is waiting: no debounce, no rest
                    front = self.window()
                    if self._snap is not None and self._snap.hwnd and front and front != self._snap.hwnd \
                            and self._began > self._dirty_at:
                        self._dirty_at = now
                    if thin_at and now >= thin_at:
                        self._dirty_at, thin_at = now, 0.0
                        rest_until = 0.0
                    due = max(rest_until, self._dirty_at + DEBOUNCE_S) if self._began <= self._dirty_at else now + POLL_S
                    if now >= due:
                        break
                    if thin_at:
                        due = min(due, thin_at)
                    self._cond.wait(max(0.001, min(due - now, POLL_S)))
                if self._stop:
                    return
                ask, self._ask = self._ask, None
                began = _now()
            if ask is not None:
                try:
                    found = ask[0](reader)
                except Exception:
                    found = None
                with self._cond:
                    ask[1].append(found)
                    self._cond.notify_all()
                continue
            try:
                snap = reader.snapshot()
            except Exception:
                snap = None
            took = _now() - began
            rest_until = began + took + max(MIN_GAP_S, took * DUTY)
            if snap is not None:
                if snap.hwnd != thin_for:
                    thin_for, thin_left = snap.hwnd, THIN_RETRIES
                thin_at = 0.0
                if not snap.usable and thin_left:
                    thin_left -= 1
                    thin_at = began + took + THIN_RETRY_S
            with self._cond:
                fresh = snap is not None and (self._snap is None or _differs(self._snap, snap))
                self._snap, self._began, self._filling = snap, began, bool(thin_at)
                self.reads += 1
                self.read_ms = took * 1000
                self._cond.notify_all()
            if fresh and self.on_change is not None:
                try:
                    self.on_change(snap, self.read_ms)
                except Exception:
                    pass


def _differs(a: Snapshot, b: Snapshot) -> bool:
    return a.hwnd != b.hwnd or a.title != b.title or a.items != b.items


class View:
    """One screen task's use of the LiveScreen, with Perception's methods. The
    first look takes the JSON that is already there; after a step, or a
    visible change, only a read begun since then will do."""

    def __init__(self, live: LiveScreen) -> None:
        self.live = live
        self._key: tuple | None = None
        self._first = True
        self._after = 0.0

    def start(self) -> None:
        self.live.start()

    def close(self) -> None:  # the LiveScreen goes on for the next task
        pass

    def window(self) -> int:
        return self.live.window()

    def mark_dirty(self) -> None:
        self.live.mark_dirty()

    def _since(self, key: tuple) -> float:
        if self._key is None:
            self._key = key
        elif not _same(self._key, key):
            self._key, self._after = key, _now()
        return self._after

    def still_there(self, e: Element) -> bool:
        """The same control, unchanged, is what a click at its place would hit."""
        def same(o: Element) -> bool:
            return (o.kind, o.name, o.box, o.enabled, o.password, o.value) == (
                e.kind, e.name, e.box, e.enabled, e.password, e.value)

        return any(same(o) for o in self.live.at(*e.centre))

    def prefetch(self, key: tuple) -> None:
        self.live.want(self._since(key))

    def get(self, key: tuple) -> tuple[Snapshot | None, str]:
        first, self._first = self._first, False
        return self.live.read(self._since(key), GLANCE_S if first else 0.0)


# ------------------------------------------------------------ Windows' own change events
EVENTS = ((0x0003, 0x0007), (0x8000, 0x800C), (0x800E, 0x800E))  # front window, menus; objects shown, moved, renamed; values
OBJ_CARET, OBJ_CURSOR = -8, -9


def win_events(changed: Callable[[], None]) -> Callable[[], None]:  # pragma: no cover - needs Windows
    """Call `changed` when Windows reports a change in the front window's
    program (SetWinEventHook, what screen readers use). Returns a function
    that stops it."""
    if sys.platform != "win32":
        raise RuntimeError("window events need Windows")
    import ctypes
    from ctypes import wintypes

    user32, kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    proc = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG, wintypes.LONG,
                              wintypes.DWORD, wintypes.DWORD)
    user32.SetWinEventHook.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, proc, wintypes.DWORD,
                                       wintypes.DWORD, wintypes.DWORD)
    user32.SetWinEventHook.restype = wintypes.HANDLE
    user32.UnhookWinEvent.argtypes = (wintypes.HANDLE,)
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user32.PostThreadMessageW.argtypes = (wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    def pid(hwnd) -> int:
        out = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(out))
        return out.value

    @proc
    def on_event(_hook, event, hwnd, obj, _child, _thread, _time):
        try:
            if obj in (OBJ_CARET, OBJ_CURSOR) or not hwnd:
                return
            if event == 0x0003 or pid(hwnd) == pid(user32.GetForegroundWindow()):
                changed()
        except Exception:
            pass

    ready, ids, hooked = threading.Event(), [], []

    def pump() -> None:
        ids.append(kernel32.GetCurrentThreadId())
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)  # makes this thread's message queue
        hooked.extend(h for h in (user32.SetWinEventHook(a, b, None, on_event, 0, 0, 2) for a, b in EVENTS) if h)
        ready.set()
        while hooked and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass
        for h in hooked:
            user32.UnhookWinEvent(h)

    threading.Thread(target=pump, name="flitli-screen-events", daemon=True).start()
    ready.wait(2)
    if len(hooked) != len(EVENTS):
        if ids:
            user32.PostThreadMessageW(ids[0], 0x0012, 0, 0)
        raise RuntimeError("Windows gave no window events")
    return lambda: user32.PostThreadMessageW(ids[0], 0x0012, 0, 0)  # WM_QUIT
