"""A local index of the user's folders, saved as JSON, so the planner can
find "my resume" or "the Godot project" without listing folders one by one.

The index is a graph of folders: each folder maps to its subfolders and files.
It lives in data_dir/filetree.json, is rebuilt when older than MAX_AGE_S or on
request, and never leaves the computer except as the few lines a search
returns to the planner."""

from __future__ import annotations

import fnmatch
import json
import os
import time
from pathlib import Path

MAX_AGE_S = 3600.0
MAX_DEPTH = 5
MAX_ENTRIES = 60_000
SKIP_DIRS = {
    "node_modules", ".git", ".hg", ".svn", "__pycache__", ".venv", "venv", "env", ".tox", ".cache",
    "AppData", "Library", "$Recycle.Bin", "System Volume Information", "site-packages", "dist", "build",
    "target", ".gradle", ".idea", ".vscode", ".npm", ".cargo", ".rustup", "OneDrive - Personal Vault",
}
DEFAULT_FOLDERS = ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos", "Movies", "Projects", "OneDrive")


def default_roots() -> list[Path]:
    home = Path.home()
    roots = [home / name for name in DEFAULT_FOLDERS if (home / name).is_dir()]
    return roots or [home]


def build(roots: list[Path], max_depth: int = MAX_DEPTH, max_entries: int = MAX_ENTRIES) -> dict:
    """{"built": t, "roots": [...], "folders": {path: {"dirs": [...], "files": [...]}}}"""
    folders: dict[str, dict[str, list[str]]] = {}
    count = 0
    truncated = False
    for root in roots:
        stack = [(root, 0)]
        while stack:
            folder, depth = stack.pop()
            try:
                entries = list(os.scandir(folder))
            except OSError:
                continue
            dirs, files = [], []
            for e in entries:
                if e.name.startswith(".") and e.name not in {".config"}:
                    continue
                try:
                    is_dir = e.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                if is_dir:
                    if e.name in SKIP_DIRS:
                        continue
                    dirs.append(e.name)
                    if depth < max_depth:
                        stack.append((Path(e.path), depth + 1))
                else:
                    files.append(e.name)
            count += len(dirs) + len(files)
            folders[str(folder)] = {"dirs": sorted(dirs), "files": sorted(files)}
            if count >= max_entries:
                truncated = True
                stack.clear()
        if truncated:
            break
    return {"built": time.time(), "roots": [str(r) for r in roots], "folders": folders, "truncated": truncated}


class FileTree:
    def __init__(self, data_dir: str | Path, roots: list[Path] | None = None):
        self.path = Path(data_dir).expanduser() / "filetree.json"
        self.roots = roots or default_roots()
        self.data: dict = {}

    def load(self, refresh: bool = False) -> dict:
        if not refresh and not self.data and self.path.is_file():
            try:
                self.data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.data = {}
        stale = time.time() - float(self.data.get("built", 0)) > MAX_AGE_S
        same_roots = self.data.get("roots") == [str(r) for r in self.roots]
        if refresh or not self.data or stale or not same_roots:
            self.data = build(self.roots)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)
        return self.data

    def search(self, pattern: str, limit: int = 30) -> list[str]:
        """Paths whose name matches `pattern` (a glob such as *.pdf, or words
        that must all appear in the name, any case). Folders end in a slash."""
        data = self.load()
        pat = pattern.strip().lower()
        glob = any(c in pat for c in "*?[")
        words = pat.split()
        hits: list[str] = []
        for folder, entry in data.get("folders", {}).items():
            for kind in ("dirs", "files"):
                for name in entry[kind]:
                    low = name.lower()
                    ok = fnmatch.fnmatch(low, pat) if glob else all(w in low for w in words)
                    if ok:
                        hits.append(os.path.join(folder, name) + (os.sep if kind == "dirs" else ""))
                        if len(hits) >= limit:
                            return hits
        return hits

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
            for f in entry["files"]:
                if len(lines) >= limit:
                    return
                lines.append("  " * level + f)

        walk(key, 0)
        more = " (more not shown)" if len(lines) >= limit else ""
        return f"{key}:\n" + "\n".join(lines) + more

    def summary(self) -> str:
        """One line per indexed root: how many folders and files it holds."""
        data = self.load()
        folders = data.get("folders", {})
        out = []
        for root in data.get("roots", []):
            n_dirs = n_files = 0
            for path, entry in folders.items():
                if path == root or path.startswith(root + os.sep):
                    n_dirs += len(entry["dirs"])
                    n_files += len(entry["files"])
            out.append(f"- {root} ({n_dirs} folders, {n_files} files)")
        return "\n".join(out)
