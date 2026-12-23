"""The doer's `start` action: run a program the user asked for, show it to
them, and tell the model what really happened.

A game or window program (tkinter, pygame, ...) starts on its own and its
window is brought to the front. A program that prints runs in a console window
that stays open, and what it printed also comes back as text, so Flitli can say
it aloud. A crash comes back as the error, so the model can fix the file and
start it again; the earlier copy is closed first.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable

WINDOW_S = 8.0  # a window program must show its window within this
SETTLE_S = 0.8  # and still be running, without an error, this long after
PRINT_S = 4.0  # a printing program that needs longer is left running
KEEP_FRONT_S = 6.0  # VS Code, opened just before, may still come up over the program
KEEP_CHARS = 2500
PRINTED = "it ran and printed:"  # hands/agent.py: these words go to the user before "done"
WINDOW_LIBS = re.compile(
    r"^\s*(?:import|from)\s+(?:tkinter|turtle|pygame|customtkinter|PyQt\d|PySide\d|wx|kivy|arcade|pyglet|ursina)\b", re.M)
KINDS = {".py", ".pyw", ".html", ".htm"}

# Runs inside the program's own console: shows what it prints, keeps a copy, and waits before closing.
RUNNER = r'''
import os, runpy, sys, traceback
log, script = sys.argv[1], sys.argv[2]
sys.argv = [script]
sys.path[0:1] = [os.path.dirname(script)]
if os.name == "nt":
    import ctypes
    ctypes.windll.kernel32.SetConsoleTitleW(os.path.basename(script))
class Both:
    def __init__(self, a, b): self.a, self.b = a, b
    def write(self, s): self.b.write(s); self.b.flush(); return self.a.write(s)
    def flush(self): self.a.flush()
    def __getattr__(self, name): return getattr(self.a, name)
copy = open(log, "w", encoding="utf-8", errors="replace")
for s in (sys.stdout, sys.stderr):
    s.reconfigure(encoding="utf-8", errors="replace")
sys.stdout, sys.stderr = Both(sys.stdout, copy), Both(sys.stderr, copy)
code = 0
try:
    runpy.run_path(script, run_name="__main__")
except SystemExit as e:
    code = e.code if isinstance(e.code, int) else int(e.code is not None)
    if e.code is not None and not isinstance(e.code, int):
        print(e.code, file=sys.stderr)  # sys.exit("why"): say why, as Python does
except BaseException:
    traceback.print_exc()
    code = 1
copy.flush()
open(log + ".exit", "w").write(str(code))
try:
    sys.__stdin__.readline()
except BaseException:
    pass
'''

_running: dict[str, subprocess.Popen] = {}  # started here, by script: closed before a new start of the same one


def python_for(script: Path) -> str:
    """The Python to run it with: the project's own, else the installed one."""
    names = ("Scripts/python.exe",) if sys.platform == "win32" else ("bin/python",)
    for env in (".venv", "venv"):
        for name in names:
            own = script.parent / env / name
            if own.is_file():
                return str(own)
    for name in ("python", "python3", "py"):
        found = shutil.which(name)
        if found and "windowsapps" not in found.lower():  # there it may only be a link to the Store
            return found
    return "" if getattr(sys, "frozen", False) else sys.executable


def has_window(source: str) -> bool:
    return bool(WINDOW_LIBS.search(source))


def _env() -> dict:
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME", "TCL_LIBRARY", "TK_LIBRARY")}
    env["PYTHONIOENCODING"], env["PYTHONUNBUFFERED"] = "utf-8", "1"
    return env


def _windows() -> dict[int, str]:
    try:
        from ..screen.elements import open_windows

        return dict(open_windows())
    except Exception:  # not Windows, or no desktop
        return {}


def _owner(hwnd: int) -> str:
    try:
        from ..screen.open_app import process_of

        return process_of(hwnd).lower()
    except Exception:
        return ""


def _to_front(hwnd: int) -> None:
    from ..screen.elements import front_window

    front_window(hwnd)


def _tail(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""
    return text if len(text) <= KEEP_CHARS else "...\n" + text[-KEEP_CHARS:]


def _keep_front(hwnd: int, before: set[int], stop_at: float) -> None:
    """Once more to the front when a window that opened just now comes up over
    it. Windows that were there before are the user's own choice."""
    try:
        from ..screen.elements import foreground

        while time.monotonic() < stop_at:
            time.sleep(0.25)
            front = foreground()
            if front and front != hwnd and front not in before and front in _windows():
                time.sleep(0.4)
                _to_front(hwnd)
                return
    except Exception:
        pass


def _close(script: str) -> None:
    old = _running.pop(script, None)
    if old is not None and old.poll() is None:
        if sys.platform == "win32":  # a virtual environment's python.exe has the real one as its child
            subprocess.run(["taskkill", "/PID", str(old.pid), "/T", "/F"], capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            old.kill()


def start(path: str | Path, before: set[int] | None = None, stopped: Callable[[], bool] = lambda: False) -> str:
    """Run a program file and show it. `before`: the windows open when the task began."""
    script = Path(path)
    if not script.is_file():
        return f"could not start it: there is no file {script}"
    kind = script.suffix.lower()
    if kind not in KINDS:
        return f"could not start it: start runs Python (.py) and web page (.html) files, not {kind or 'this'}; use run"
    if kind in (".html", ".htm"):
        import webbrowser

        webbrowser.open(script.resolve().as_uri())
        return f"{script.name} is open in the web browser"
    script = script.resolve()  # it runs in its own folder, so no path may be relative
    python = python_for(script)
    if not python:
        return "could not start it: Python is not installed. Tell the user, or make it a web page (.html) instead"
    try:
        source = script.read_text(encoding="utf-8-sig", errors="replace")  # Windows editors add a BOM
    except OSError as exc:
        return f"could not start it: {exc}"
    try:
        compile(source, script.name, "exec", dont_inherit=True)
    except (SyntaxError, ValueError) as exc:
        return f"could not start it: {type(exc).__name__}: {exc}"
    _close(str(script))
    log = Path(tempfile.mkdtemp(prefix="flitli-run-")) / "output.txt"
    try:
        if has_window(source):
            return _start_window(script, python, log, before, stopped)
        return _start_console(script, python, log, stopped)
    except OSError as exc:  # e.g. a broken .venv next to the file
        return f"could not start it with {python}: {exc}"


def _start_window(script: Path, python: str, log: Path, before: set[int] | None, stopped) -> str:
    there = _windows()
    with log.open("w", encoding="utf-8") as out:
        proc = subprocess.Popen([python, str(script)], cwd=script.parent, env=_env(), stdin=subprocess.DEVNULL,
                                stdout=out, stderr=subprocess.STDOUT,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    _running[str(script)] = proc
    end = time.monotonic() + WINDOW_S
    hwnd, title = 0, ""
    while time.monotonic() < end and proc.poll() is None and not hwnd and not stopped():
        time.sleep(0.05)
        for h, t in _windows().items():
            if h not in there and _owner(h) in ("python", "pythonw", "py", "python3"):
                hwnd, title = h, t
                break
    if hwnd:
        _to_front(hwnd)
        settled = time.monotonic() + SETTLE_S
        while time.monotonic() < settled and proc.poll() is None:
            time.sleep(0.05)
    said = _tail(log)
    code = proc.poll()
    if code not in (None, 0) or "Traceback (most recent call last)" in said:
        _close(str(script))
        return f"could not run it, it stopped with an error. Fix the file and start it again:\n{said or f'exit code {code}'}"
    if code == 0:
        return "could not keep it open: it ended by itself at once" + (f"\n{said}" if said else "")
    if hwnd:
        title = _windows().get(hwnd, title)
        threading.Thread(target=_keep_front, args=(hwnd, before if before is not None else set(there),
                                                   time.monotonic() + KEEP_FRONT_S), daemon=True).start()
        return f'it is running: its window "{title}" is in front of the user'
    if sys.platform == "win32":
        return f"it is running, but no window of it showed in {WINDOW_S:.0f} s"
    return "it is running"


def _start_console(script: Path, python: str, log: Path, stopped) -> str:
    there = _windows()
    proc = subprocess.Popen([python, "-c", RUNNER, str(log), str(script)], cwd=script.parent, env=_env(),
                            stdin=None if sys.platform == "win32" else subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
    _running[str(script)] = proc
    ended = Path(f"{log}.exit")
    end = time.monotonic() + PRINT_S
    hwnd = 0
    while time.monotonic() < end and proc.poll() is None and not ended.exists() and not stopped():
        time.sleep(0.05)
        hwnd = hwnd or next((h for h, t in _windows().items() if h not in there and script.name in t), 0)
    if not hwnd and proc.poll() is None:
        time.sleep(0.3)
        hwnd = next((h for h, t in _windows().items() if h not in there and script.name in t), 0)
    if hwnd:
        _to_front(hwnd)
    said = _tail(log)
    try:
        code = int(ended.read_text() or 0) if ended.exists() else proc.poll()
    except (OSError, ValueError):
        code = None
    if code:
        _close(str(script))
        return f"could not run it, it stopped with an error. Fix the file and start it again:\n{said or f'exit code {code}'}"
    if code is None:
        return ("it is running in its own window, in front of the user, and may be waiting for them to type"
                + (f". So far it printed:\n{said}" if said else ""))
    return f"{PRINTED}\n{said or '(nothing)'}\n(the user sees this in its window)"
