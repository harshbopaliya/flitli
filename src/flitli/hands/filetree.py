"""A local index of the user's folders, saved as JSON, so the planner can
find "my resume" or "photos from yesterday" without listing folders one by one.

The index is a graph of folders: each folder maps to its subfolders and files,
with per-file size, extension and modification time stored alongside folder
stamps so refreshes only re-scan changed directories. It lives in
data_dir/filetree.json and never leaves the computer except as the few lines a
search returns to the planner."""

from __future__ import annotations

import fnmatch
import json
import os
import re
import sys
import stat
import tempfile
import threading
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Callable

MAX_AGE_S = 3600.0
MAX_DEPTH = 5
MAX_ENTRIES = 60_000
WATCH_INTERVAL_S = 30.0
# written by the system and hidden from the person: never listed or counted
SYSTEM_FILES = frozenset({"desktop.ini", "thumbs.db", ".ds_store"})
SKIP_DIRS = {
    "node_modules", ".git", ".hg", ".svn", "__pycache__", ".venv", "venv", "env", ".tox", ".cache",
    "AppData", "Library", "$Recycle.Bin", "System Volume Information", "site-packages", "dist", "build",
    "target", ".gradle", ".idea", ".vscode", ".npm", ".cargo", ".rustup", "OneDrive - Personal Vault",
}
DEFAULT_FOLDERS = ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos", "Movies", "Projects", "OneDrive")

PHOTO_EXTS = {"jpg", "jpeg", "png", "webp", "heic", "heif", "gif", "bmp", "tiff", "tif", "avif"}
VIDEO_EXTS = {"mp4", "mov", "webm", "mkv", "avi"}
DOC_EXTS = {"doc", "docx", "odt", "rtf", "txt", "md"}
AUDIO_EXTS = {"mp3", "wav", "m4a", "flac", "ogg", "aac"}
KIND_ALIASES: dict[str, set[str]] = {
    "image": PHOTO_EXTS,
    "images": PHOTO_EXTS,
    "photo": PHOTO_EXTS,
    "photos": PHOTO_EXTS,
    "picture": PHOTO_EXTS,
    "pictures": PHOTO_EXTS,
    "pdf": {"pdf"},
    "pdfs": {"pdf"},
    "video": VIDEO_EXTS,
    "videos": VIDEO_EXTS,
    "doc": DOC_EXTS,
    "docs": DOC_EXTS,
    "document": DOC_EXTS,
    "documents": DOC_EXTS,
    "audio": AUDIO_EXTS,
}
_DATE_PHRASE = re.compile(r"(.+?)\s+from\s+(today|yesterday|last[- ]week)", re.I)


# Names of these folders in the Windows registry. OneDrive often moves them, so
# C:\\Users\\me\\Desktop can exist and still not be the Desktop the person sees.
WINDOWS_FOLDERS = {
    "Desktop": "Desktop", "Documents": "Personal", "Downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
    "Pictures": "My Pictures", "Music": "My Music", "Videos": "My Video",
}


def _registry_folders() -> dict[str, str]:  # pragma: no cover - Windows only
    if sys.platform != "win32":
        return {}
    import winreg

    found = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
            for name, value in WINDOWS_FOLDERS.items():
                try:
                    found[name] = os.path.expandvars(str(winreg.QueryValueEx(key, value)[0]))
                except OSError:  # never moved: the usual place
                    pass
    except OSError:
        pass
    return found


def user_folders() -> dict[str, Path]:
    """Where the person's Desktop, Documents, Downloads ... really are."""
    moved = _registry_folders()
    places = {name: Path(moved.get(name) or Path.home() / name) for name in WINDOWS_FOLDERS}
    return {name: path for name, path in places.items() if path.is_dir()}


def default_roots() -> list[Path]:
    """The person's real folders first, then same-named ones left in the home
    folder, so files there can still be found."""
    home = Path.home()
    usual = [home / name for name in DEFAULT_FOLDERS if (home / name).is_dir()]
    return list(dict.fromkeys([*user_folders().values(), *usual])) or [home]


def _scan_dir(folder: Path, remaining: int | None = None) -> tuple[list[str], list[str], dict[str, dict], bool]:
    """List one folder, collecting regular-file metadata without failing on single bad entries."""
    dirs: list[str] = []
    files: list[str] = []
    meta: dict[str, dict] = {}
    hit_cap = False
    count = 0
    with os.scandir(folder) as entries:
        for e in entries:
            if e.name.startswith(".") and e.name not in {".config"} or e.name.lower() in SYSTEM_FILES:
                continue
            try:
                is_dir = e.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if is_dir:
                if e.name in SKIP_DIRS:
                    continue
                dirs.append(e.name)
            else:
                files.append(e.name)
                try:
                    st = e.stat(follow_symlinks=False)
                    if stat.S_ISREG(st.st_mode):
                        meta[e.name] = {
                            "size": st.st_size,
                            "type": Path(e.name).suffix.lower()[1:],
                            "modified_ns": st.st_mtime_ns,
                        }
                except OSError:
                    pass
            count += 1
            if remaining is not None and count >= remaining:
                hit_cap = True
                break
    return sorted(dirs), sorted(files), meta, hit_cap


def _shown(files: list[str]) -> list[str]:
    """Without the system's own files (an index from before they were skipped has them)."""
    return [f for f in files if f.lower() not in SYSTEM_FILES]


def _stat_files(folder: Path, files: list[str]) -> dict[str, dict]:
    """Refresh file metadata for an unchanged directory listing (edits may leave folder mtime unchanged)."""
    meta: dict[str, dict] = {}
    for name in files:
        path = folder / name
        try:
            st = path.lstat()
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode):
            meta[name] = {
                "size": st.st_size,
                "type": path.suffix.lower()[1:],
                "modified_ns": st.st_mtime_ns,
            }
    return meta


def _valid_names(names: object) -> bool:
    return isinstance(names, list) and all(
        isinstance(n, str) and n not in ("", ".", "..") and Path(n).name == n for n in names
    )


def _sync(
    roots: list[Path],
    previous: dict | None = None,
    max_depth: int = MAX_DEPTH,
    max_entries: int = MAX_ENTRIES,
) -> dict:
    """Walk roots respecting depth and entry limits, reusing unchanged directory listings."""
    prev = previous if isinstance(previous, dict) else {}
    old_folders = prev.get("folders") if isinstance(prev.get("folders"), dict) else {}
    old_stamps = prev.get("stamps") if isinstance(prev.get("stamps"), dict) else {}

    folders: dict[str, dict[str, list[str]]] = {}
    meta: dict[str, dict[str, dict]] = {}
    stamps: dict[str, list[int]] = {}
    budget = max_entries
    truncated = max_entries <= 0 and bool(roots)

    for root_idx, root in enumerate(roots):
        if budget <= 0:
            truncated = True
            break
        stack = [(root, 0)]
        while stack and budget > 0:
            folder, depth = stack.pop()
            key = str(folder)
            try:
                info = folder.stat() if depth == 0 else folder.lstat()
                if not stat.S_ISDIR(info.st_mode):
                    continue
                stamp = [info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns]
                cached = old_folders.get(key)
                can_reuse = (
                    isinstance(cached, dict)
                    and old_stamps.get(key) == stamp
                    and _valid_names(cached.get("dirs"))
                    and _valid_names(cached.get("files"))
                )
                if can_reuse:
                    dirs = list(cached["dirs"])
                    files = _shown(cached["files"])
                    hit_cap = len(dirs) + len(files) >= budget and (len(dirs) + len(files) > budget)
                    if len(dirs) + len(files) > budget:
                        dirs = dirs[:budget]
                        files = files[:budget - len(dirs)]
                        hit_cap = True
                    file_meta = _stat_files(folder, files)
                else:
                    dirs, files, file_meta, hit_cap = _scan_dir(folder, budget)
            except OSError:
                continue

            budget -= len(dirs) + len(files)
            folders[key] = {"dirs": dirs, "files": files}
            meta[key] = file_meta
            if not hit_cap:
                stamps[key] = stamp
            if depth < max_depth and not hit_cap:
                stack.extend((folder / name, depth + 1) for name in reversed(dirs))
            if hit_cap or (budget <= 0 and (stack or root_idx + 1 < len(roots))):
                truncated = True
                stack.clear()
        if truncated:
            break

    return {
        "built": time.time(),
        "roots": [str(r) for r in roots],
        "folders": folders,
        "meta": meta,
        "stamps": stamps,
        "truncated": truncated,
    }


def build(roots: list[Path], max_depth: int = MAX_DEPTH, max_entries: int = MAX_ENTRIES) -> dict:
    """Build a folder index while respecting depth and entry limits."""
    return _sync(roots, previous=None, max_depth=max_depth, max_entries=max_entries)


def _date_bounds(when: str, today: date) -> tuple[date, date]:
    if when == "last-week":
        monday = today - timedelta(days=today.weekday())
        return monday - timedelta(days=7), monday
    start = today - timedelta(days=int(when == "yesterday"))
    return start, start + timedelta(days=1)


def parse_find_query(pattern: str, kind: str = "", modified: str = "") -> tuple[str, str, str]:
    """Extract natural-language date/type hints like 'photos from yesterday'."""
    text = pattern.strip()
    match = _DATE_PHRASE.fullmatch(text)
    if match and not modified:
        head = match[1].strip()
        modified = match[2].lower().replace(" ", "-")
        low = head.lower()
        if low in KIND_ALIASES and not kind:
            kind, text = low, "*"
        elif low in ("file", "files", "all", "everything"):
            text = "*"
        else:
            text = head
    return text or "*", kind, modified


class FileTree:
    def __init__(self, data_dir: str | Path, roots: list[Path] | None = None):
        self.path = Path(data_dir).expanduser() / "filetree.json"
        self.roots = roots or default_roots()
        self.data: dict = {}

    def _read_disk(self) -> dict:
        if not self.path.is_file():
            return {}
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            return loaded if isinstance(loaded, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write_disk(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        out = tempfile.NamedTemporaryFile(dir=self.path.parent, mode="w", encoding="utf-8", delete=False)
        tmp = Path(out.name)
        try:
            with out:
                json.dump(data, out, ensure_ascii=False)
            tmp.replace(self.path)
        finally:
            tmp.unlink(missing_ok=True)

    def sync(self, max_depth: int = MAX_DEPTH, max_entries: int = MAX_ENTRIES) -> dict:
        """Incrementally update the index by reusing unchanged folder listings."""
        prev = self.data or self._read_disk()
        data = _sync(self.roots, previous=prev, max_depth=max_depth, max_entries=max_entries)
        unchanged = (
            self.path.is_file()
            and prev.get("roots") == data["roots"]
            and prev.get("folders") == data["folders"]
            and prev.get("meta") == data["meta"]
            and prev.get("stamps") == data["stamps"]
            and prev.get("truncated") == data["truncated"]
            and not isinstance(prev.get("built"), bool)
            and isinstance(prev.get("built"), (int, float))
            and time.time() - float(prev["built"]) < MAX_AGE_S
        )
        if unchanged:
            self.data = prev
            return self.data
        self._write_disk(data)
        self.data = data
        return data

    def load(self, refresh: bool = False) -> dict:
        if not refresh and not self.data:
            self.data = self._read_disk()
        try:
            built = float(self.data.get("built", 0))
        except (TypeError, ValueError):
            built = 0.0
        stale = time.time() - built > MAX_AGE_S
        same_roots = self.data.get("roots") == [str(r) for r in self.roots]
        if refresh or not self.data or stale or not same_roots:
            return self.sync()
        return self.data

    @staticmethod
    def _matcher(pattern: str) -> Callable[[str], bool]:
        pat = pattern.strip().lower()
        if any(c in pat for c in "*?["):
            return lambda name: fnmatch.fnmatchcase(name.lower(), pat)
        words = pat.split()
        return lambda name: all(w in name.lower() for w in words)

    def _match_entries(self, data: dict, pattern: str, limit: int) -> list[str]:
        if limit < 1:
            return []
        matches = self._matcher(pattern)
        hits: list[str] = []
        for folder, entry in data.get("folders", {}).items():
            for kind in ("dirs", "files"):
                for name in entry.get(kind, ()):
                    if matches(name):
                        hits.append(os.path.join(folder, name) + (os.sep if kind == "dirs" else ""))
                        if len(hits) >= limit:
                            return hits
        return hits

    def search(self, pattern: str, limit: int = 30) -> list[str]:
        """Paths whose name matches `pattern` (a glob such as *.pdf, or words
        that must all appear in the name, any case). Folders end in a slash."""
        return self._match_entries(self.load(), pattern, limit)

    def find(
        self,
        pattern: str = "*",
        limit: int = 30,
        *,
        kind: str = "",
        modified: str = "",
        min_bytes: int = 0,
        refresh: bool = False,
    ) -> list[str]:
        """Search the index with incremental refresh and optional type, date and size filters."""
        if limit < 1:
            return []
        pattern, kind, modified = parse_find_query(pattern, kind=kind, modified=modified)
        data = self.load(refresh=bool(refresh or kind or modified or min_bytes))
        if not (kind or modified or min_bytes):
            return self._match_entries(data, pattern, limit)

        norm_kind = kind.lower().lstrip(".")
        types = KIND_ALIASES.get(norm_kind, {norm_kind}) if norm_kind else None
        start, end = _date_bounds(modified, date.today()) if modified else (None, None)
        matches = self._matcher(pattern)
        all_meta = data.get("meta", {})
        hits: list[str] = []
        for folder, record in data.get("folders", {}).items():
            folder_meta = all_meta.get(folder, {})
            for name in record.get("files", ()):
                info = folder_meta.get(name)
                if not isinstance(info, dict):
                    continue
                if types is not None and info.get("type", "") not in types:
                    continue
                if info.get("size", 0) < min_bytes:
                    continue
                if start is not None and end is not None:
                    try:
                        day = date.fromtimestamp(info["modified_ns"] // 1_000_000_000)
                    except (KeyError, TypeError, OSError, ValueError, OverflowError):
                        continue
                    if not start <= day < end:
                        continue
                if matches(name):
                    hits.append(os.path.join(folder, name))
                    if len(hits) >= limit:
                        return hits
        return hits

    def watch(
        self,
        pattern: str = "*",
        limit: int = 30,
        *,
        kind: str = "",
        modified: str = "",
        min_bytes: int = 0,
        interval: float = WATCH_INTERVAL_S,
        on_change: Callable[[list[str]], None] | None = None,
        sleep: Callable[[float], None] | None = None,
        stop_event: threading.Event | None = None,
    ) -> None:
        """Poll incrementally for folder changes and emit updated match lists."""
        wait = sleep or time.sleep
        previous: list[str] | None = None
        while stop_event is None or not stop_event.is_set():
            hits = self.find(pattern, limit=limit, kind=kind, modified=modified, min_bytes=min_bytes, refresh=True)
            if hits != previous:
                if on_change is not None:
                    on_change(hits)
                previous = hits
            if stop_event is not None and stop_event.is_set():
                break
            wait(interval)

    def listing(self, folder: str, depth: int = 1, limit: int = 80) -> str:
        data = self.load()
        folders = data.get("folders", {})
        key = str(Path(folder).expanduser())
        if key not in folders:
            return f"{folder}: not in the index (outside {', '.join(data.get('roots', []))} or too deep); use run to list it"
        lines: list[str] = []

        def walk(path: str, level: int) -> None:
            entry = folders.get(path)
            if entry is None:
                return
            for d in entry["dirs"]:
                if len(lines) >= limit:
                    return
                lines.append("  " * level + d + "/")
                if level + 1 < depth:
                    walk(os.path.join(path, d), level + 1)
            for f in _shown(entry["files"]):
                if len(lines) >= limit:
                    return
                lines.append("  " * level + f)

        walk(key, 0)
        more = " (more not shown)" if len(lines) >= limit else ""
        n_dirs, n_files = len(folders[key]["dirs"]), len(_shown(folders[key]["files"]))  # small models miscount
        return f"{key}: {n_dirs} folders, {n_files} files\n" + "\n".join(lines) + more

    def summary(self, counts: bool = True) -> str:
        """One line per indexed root: how many folders and files it holds, with
        everything inside its folders. counts=False for the model, which took
        that total for what is in the folder itself and said it."""
        data = self.load()
        folders = data.get("folders", {})
        out = []
        for root in data.get("roots", []):
            if not counts:
                out.append(f"- {root}")
                continue
            n_dirs = n_files = 0
            for path, entry in folders.items():
                if path == root or path.startswith(root + os.sep):
                    n_dirs += len(entry["dirs"])
                    n_files += len(entry["files"])
            out.append(f"- {root} ({n_dirs} folders, {n_files} files)")
        return "\n".join(out)
