"""The folder the person is working in: the one open in the front window (#160).

"Make a Demo 2 folder" with no place named should land where they are
looking, not one level out. The front window gives it:
  - File Explorer: the folder it shows;
  - VS Code: the workspace folder, by its name in the window title, found in
    VS Code's own list of opened folders (its storage.json);
  - anything else, or the Desktop itself: none, and Flitli uses the Desktop.
Flitli's own windows (the butterfly, the typing box) are skipped: the window
behind them counts. Only the title parsing and the VS Code lookup are pure;
reading windows needs Windows.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse

VSCODE_SUFFIXES = (" - Visual Studio Code", " - Visual Studio Code - Insiders", " - Cursor")
EXPLORER_CLASSES = ("CabinetWClass", "ExploreWClass")
DESKTOP_CLASSES = ("Progman", "WorkerW")


def vscode_name(title: str) -> str:
    """The workspace name in a VS Code title ("main.py - site - Visual Studio
    Code" -> "site"), or "" when the title has none."""
    title = title.strip().removeprefix("● ").strip()
    for suffix in VSCODE_SUFFIXES:
        if title.endswith(suffix):
            parts = [p.strip() for p in title[: -len(suffix)].split(" - ") if p.strip()]
            if not parts:
                return ""
            name = parts[-1]
            for tag in (" [Administrator]", " (Workspace)", " [WSL]", " [SSH]"):
                name = name.removesuffix(tag)
            return name.strip()
    return ""


def uri_path(uri: str) -> Path | None:
    """file:///c%3A/Users/me/site -> C:/Users/me/site (None for other schemes)."""
    parsed = urlparse(uri)
    if parsed.scheme != "file":
        return None
    path = unquote(parsed.path)
    if len(path) > 2 and path[0] == "/" and path[2] == ":":  # /c:/Users -> c:/Users
        path = path[1:]
    return Path(path)


def _folder_uris(data, found: list[str]) -> None:
    if isinstance(data, dict):
        for key, value in data.items():
            if key in ("folder", "folderUri") and isinstance(value, str) and value.startswith("file:"):
                found.append(value)
            else:
                _folder_uris(value, found)
    elif isinstance(data, list):
        for value in data:
            _folder_uris(value, found)


def vscode_folder(title: str, storage: str) -> str:
    """The folder a VS Code window has open: its title's workspace name,
    matched against the folders in VS Code's storage.json text. "" when the
    name matches no folder, or more than one."""
    name = vscode_name(title)
    if not name:
        return ""
    try:
        data = json.loads(storage)
    except ValueError:
        return ""
    uris: list[str] = []
    _folder_uris(data, uris)
    hits = {str(p) for p in (uri_path(u) for u in uris) if p is not None and p.name.lower() == name.lower()}
    if len(hits) != 1:
        return ""
    folder = hits.pop()
    return folder if Path(folder).is_dir() else ""


def vscode_storage() -> str:
    """VS Code's own storage.json, which lists the folders it has open ("" when missing)."""
    roots = [os.environ.get("APPDATA", ""), str(Path.home() / "Library" / "Application Support"),
             str(Path.home() / ".config")]
    for root in roots:
        if not root:
            continue
        for app in ("Code", "Code - Insiders", "Cursor"):
            path = Path(root) / app / "User" / "globalStorage" / "storage.json"
            try:
                return path.read_text(encoding="utf-8")
            except OSError:
                continue
    return ""


def folder_of(cls: str, title: str, explorer=None, storage=None) -> str:
    """The folder a window shows, from its class and title. `explorer()`
    gives an Explorer window's folder; `storage()` VS Code's storage.json."""
    if cls in EXPLORER_CLASSES and explorer is not None:
        folder = explorer() or ""
        return folder if folder and Path(folder).is_dir() else ""
    if vscode_name(title):
        return vscode_folder(title, (storage or vscode_storage)())
    return ""


def front_folder() -> str:  # pragma: no cover - needs Windows
    """The folder open in the front window that isn't Flitli's own, or ""."""
    if sys.platform != "win32":
        return ""
    try:
        import ctypes

        user32 = ctypes.windll.user32
        me = os.getpid()
        hwnd = user32.GetForegroundWindow()
        for _ in range(200):  # Flitli's own windows: look at the one behind
            if not hwnd:
                return ""
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            visible = user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd)
            if (pid.value != me and visible and user32.GetWindowTextLengthW(hwnd)) or _cls(hwnd) in DESKTOP_CLASSES:
                break
            hwnd = user32.GetWindow(hwnd, 2)  # GW_HWNDNEXT: the next window down
        cls = _cls(hwnd)
        if cls in DESKTOP_CLASSES:
            return ""
        title = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(hwnd, title, 512)
        from .pointing import _folder_of

        return folder_of(cls, title.value, explorer=lambda: _folder_of(hwnd, cls))
    except Exception:
        return ""


def _cls(hwnd: int) -> str:  # pragma: no cover - needs Windows
    import ctypes

    buf = ctypes.create_unicode_buffer(64)
    ctypes.windll.user32.GetClassNameW(hwnd, buf, 64)
    return buf.value
