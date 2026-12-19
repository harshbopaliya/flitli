"""Undo the last task (#15): what a task created, moved, renamed, overwrote or
put in the bin, and `flitli undo` to put it back.

Commands can do anything, so Flitli does not guess from them. Before a task
acts, it takes a light listing of the person's folders (Desktop, Documents,
Downloads, ... and the working folder): each file's id, size and time, no
contents. After the task it lists them again. A file with the same id at a
new path was moved or renamed; a new path is a new file. On top of that,
the agent's own actions say exactly what they did: `write` keeps a copy of
a file before replacing it, and `trash` puts a file in Flitli's bin (kept
for 30 days) instead of deleting it.

`flitli undo` (or saying "undo" / "wapas karo") puts moved files back,
moves new files and folders into the bin, restores replaced files and
takes binned files out again, newest first, and says what it could not.
Nothing is ever deleted by undo: what it removes goes to the bin too.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .filetree import SKIP_DIRS, default_roots

FOLDER = "undo"
KEEP_S = 30 * 24 * 3600  # the bin and the journals are kept this long
MAX_ENTRIES = 60_000
MAX_DEPTH = 5

UNDO_WORDS = {
    "undo", "undo that", "undo it", "undo the last task", "undo last task", "revert", "revert that",
    "wapas karo", "wapas kar do", "vapas karo", "vapas kar do", "pehle jaisa karo", "pehle jaisa kar do",
    "jaisa tha waisa karo", "undo karo", "undo kar do",
    "वापस करो", "वापस कर दो", "पहले जैसा करो", "पहले जैसा कर दो", "जैसा था वैसा करो",
    "pachhu karo", "paachhu karo", "pacchu karo", "પાછું કરો", "પહેલા જેવું કરો", "જેવું હતું તેવું કરો",
    "पूर्ववत करा", "আগের মতো করো", "முன்பு போல் செய்", "రద్దు చేయి", "ಹಿಂದಿನಂತೆ ಮಾಡು", "പഴയതുപോലെ ആക്കുക",
    "ਵਾਪਸ ਕਰੋ", "واپس کرو",
}


def is_undo(text: str) -> bool:
    """True when the whole request is "undo" (or the same in another language)."""
    words = re.sub(r"[.!?।,]+", " ", (text or "").lower()).split()
    if words and words[0] in ("please", "plz", "ok", "okay", "flitli"):
        words = words[1:]
    return " ".join(words) in UNDO_WORDS


# ------------------------------------------------------------ listings
def listing(roots, max_entries: int = MAX_ENTRIES, max_depth: int = MAX_DEPTH,
            skip: set[str] | None = None) -> dict[str, tuple]:
    """path -> (kind "f" or "d", file id, size, mtime_ns) under `roots`; no contents read."""
    skip = SKIP_DIRS | (skip or set())
    out: dict[str, tuple] = {}
    stack = [(Path(r), 0) for r in dict.fromkeys(str(Path(r)) for r in roots if Path(r).is_dir())]
    while stack and len(out) < max_entries:
        folder, depth = stack.pop()
        try:
            with os.scandir(folder) as entries:
                for e in entries:
                    if e.name.startswith(".") or e.name in skip:
                        continue
                    try:
                        st = e.stat(follow_symlinks=False)
                        ino = st.st_ino  # 0 on Windows (no extra call per file); diff then matches by size and time
                    except OSError:
                        continue
                    if e.is_dir(follow_symlinks=False):
                        out[e.path] = ("d", ino, 0, st.st_mtime_ns)
                        if depth + 1 < max_depth:
                            stack.append((Path(e.path), depth + 1))
                    elif e.is_file(follow_symlinks=False):
                        out[e.path] = ("f", ino, st.st_size, st.st_mtime_ns)
                    if len(out) >= max_entries:
                        break
        except OSError:
            continue
    return out


@dataclass
class Change:
    kind: str  # created, moved, overwritten, trashed, gone
    path: str  # where it is now (created, overwritten, moved: the new place; trashed, gone: where it was)
    source: str = ""  # moved: where it was; trashed: where Flitli keeps it; overwritten: the copy
    folder: bool = False
    mtime_ns: int = 0  # created or moved: its time right after the task, to see later edits


def diff(before: dict, after: dict) -> list[Change]:
    """What changed between two listings: moved or renamed (same id or same
    name, size and time), created, and gone."""
    gone = {p: v for p, v in before.items() if p not in after}
    new = {p: v for p, v in after.items() if p not in before}
    by_id: dict[tuple, str] = {}
    by_shape: dict[tuple, list[str]] = {}
    by_size: dict[tuple, list[str]] = {}  # a rename keeps the size and time, not the name
    for p, (kind, ino, size, mtime) in gone.items():
        if ino:
            by_id[(kind, ino)] = p
        by_shape.setdefault((kind, Path(p).name, size, mtime), []).append(p)
        by_size.setdefault((kind, size, mtime), []).append(p)
    changes: list[Change] = []
    matched: set[str] = set()
    for p, (kind, ino, size, mtime) in sorted(new.items()):
        src = by_id.get((kind, ino)) if ino else None
        if src is None:
            same = [s for s in by_shape.get((kind, Path(p).name, size, mtime), []) if s not in matched]
            if len(same) != 1:
                same = [s for s in by_size.get((kind, size, mtime), []) if s not in matched]
            src = same[0] if len(same) == 1 else None
        if src is not None and src not in matched:
            matched.add(src)
            changes.append(Change("moved", p, src, kind == "d", mtime))
        else:
            changes.append(Change("created", p, "", kind == "d", mtime))
    # a folder moved with its files: keep only the folder's own move
    folder_moves = [(c.source, c.path) for c in changes if c.kind == "moved" and c.folder]
    changes = [c for c in changes if not (c.kind == "moved" and not c.folder and any(
        c.source.startswith(s + os.sep) and c.path.startswith(d + os.sep) for s, d in folder_moves))]
    for p, (kind, *_rest) in sorted(gone.items()):
        if p not in matched and not any(p.startswith(s + os.sep) for s, _ in folder_moves):
            changes.append(Change("gone", p, "", kind == "d"))
    return changes


# ------------------------------------------------------------ one task's journal
@dataclass
class Journal:
    data_dir: str
    roots: list[str] = field(default_factory=list)
    task: str = ""
    id: str = field(default_factory=lambda: f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}")
    changes: list[Change] = field(default_factory=list)  # from the agent's own actions, in order
    undone: bool = False
    started: float = field(default_factory=time.time)
    _before: dict | None = None
    _thread: threading.Thread | None = None
    _n: int = 0

    @property
    def folder(self) -> Path:
        return Path(self.data_dir) / FOLDER / self.id

    @property
    def path(self) -> Path:
        return Path(self.data_dir) / FOLDER / f"{self.id}.json"

    def begin(self, task: str, cwd: str | None = None) -> None:
        """Start listing the folders now, in the background; the first step waits for it (ready())."""
        self.task = task
        if not self.roots:
            self.roots = [str(p) for p in default_roots()] + ([cwd] if cwd else [])
        self._thread = threading.Thread(target=self._list_before, daemon=True)
        self._thread.start()

    def _list_before(self) -> None:
        try:
            self._before = listing(self.roots)
        except Exception:
            self._before = None

    def ready(self, timeout: float = 30.0) -> None:
        """Before the first step acts: the listing must be finished."""
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None

    def _hold(self, name: str) -> Path:
        """A new place in the bin for `name`, never one already used."""
        self._n += 1
        while (self.folder / "bin" / f"{self._n:03d}").exists():
            self._n += 1
        target = self.folder / "bin" / f"{self._n:03d}" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        return target

    def before_overwrite(self, path: str | Path) -> None:
        """`write` is about to replace a file: keep a copy to restore."""
        path = Path(path)
        if not path.is_file():
            return
        keep = self._hold(path.name)
        shutil.copy2(path, keep)
        self.changes.append(Change("overwritten", str(path), str(keep)))

    def trash(self, path: str | Path) -> str:
        """Put a file or folder in Flitli's bin (kept 30 days) instead of deleting it."""
        path = Path(path)
        if not path.exists():
            return f"{path} does not exist"
        keep = self._hold(path.name)
        shutil.move(str(path), str(keep))
        self.changes.append(Change("trashed", str(path), str(keep), keep.is_dir()))
        return f"moved {path} to Flitli's bin (flitli undo puts it back; kept for 30 days)"

    def finish(self) -> list[Change]:
        """After the task: list again, and save what changed (nothing saved when nothing did)."""
        self.ready()
        found: list[Change] = []
        if self._before is not None:
            after = listing(self.roots)
            held = str(Path(self.data_dir) / FOLDER)
            found = [c for c in diff(self._before, after) if not c.path.startswith(held)]
        own = {c.path for c in self.changes}
        trashed = {c.path for c in self.changes if c.kind == "trashed"}
        # what the listings saw, minus what the agent's own actions already explain
        seen = [c for c in found if not (c.kind == "gone" and c.path in trashed)
                and not (c.kind == "created" and c.path in own and any(x.kind == "overwritten" and x.path == c.path
                                                                      for x in self.changes))]
        self.changes = self.changes + [c for c in seen if not (c.kind != "gone" and c.path in own)]
        if self.changes:
            self.save()
        prune(self.data_dir)
        return self.changes

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {"id": self.id, "task": self.task, "started": self.started, "undone": self.undone,
                "roots": self.roots, "changes": [asdict(c) for c in self.changes]}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    @classmethod
    def read(cls, path: str | Path, data_dir: str) -> "Journal":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        j = cls(str(data_dir), list(data.get("roots", [])), data.get("task", ""), data.get("id", Path(path).stem))
        j.changes = [Change(**c) for c in data.get("changes", [])]
        j.undone, j.started = bool(data.get("undone")), float(data.get("started", 0.0))
        return j


def last(data_dir: str | Path) -> Journal | None:
    """The newest task with changes that were not undone yet."""
    folder = Path(data_dir) / FOLDER
    if not folder.is_dir():
        return None
    for path in sorted(folder.glob("*.json"), reverse=True):
        try:
            j = Journal.read(path, str(data_dir))
        except (OSError, ValueError, TypeError, KeyError):
            continue
        if not j.undone and j.changes:
            return j
    return None


def prune(data_dir: str | Path, keep_s: float = KEEP_S, now: float | None = None) -> None:
    """Drop journals and bins older than keep_s."""
    folder = Path(data_dir) / FOLDER
    if not folder.is_dir():
        return
    cutoff = (time.time() if now is None else now) - keep_s
    for p in folder.iterdir():
        try:
            if p.stat().st_mtime < cutoff:
                shutil.rmtree(p) if p.is_dir() else p.unlink()
        except OSError:
            continue


def describe(c: Change) -> str:
    what = "folder" if c.folder else "file"
    if c.kind == "moved":
        same_dir = Path(c.source).parent == Path(c.path).parent
        verb = "renamed" if same_dir else "moved"
        return f"{verb} {c.source} -> {c.path if not same_dir else Path(c.path).name}"
    return {"created": f"made the {what} {c.path}", "overwritten": f"replaced {c.path}",
            "trashed": f"put {c.path} in Flitli's bin", "gone": f"deleted {c.path}"}.get(c.kind, f"{c.kind} {c.path}")


def undo(journal: Journal) -> list[tuple[Change, str, str]]:
    """Put back what can be put back, newest first. Returns (change, "undone"
    or "skipped", why). New files go to the bin, never deleted."""
    report: list[tuple[Change, str, str]] = []
    for c in reversed(journal.changes):
        try:
            report.append((c, *_undo_one(journal, c)))
        except OSError as exc:
            report.append((c, "skipped", f"it failed: {exc.strerror or exc}"))
    journal.undone = True
    journal.save()
    return report


def _undo_one(journal: Journal, c: Change) -> tuple[str, str]:
    path = Path(c.path)
    if c.kind == "moved":
        src = Path(c.source)
        if not path.exists():
            return "skipped", "it is not there any more"
        if src.exists():
            return "skipped", f"something else is at {src} now"
        src.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), str(src))
        return "undone", ""
    if c.kind == "created":
        if not path.exists():
            return "skipped", "it is not there any more"
        if c.folder:
            if any(path.iterdir()):
                return "skipped", "the folder is not empty"
            path.rmdir()  # an empty folder holds nothing to keep
            return "undone", ""
        if c.mtime_ns and path.stat().st_mtime_ns != c.mtime_ns:
            return "skipped", "it was changed after the task"
        shutil.move(str(path), str(journal._hold(path.name)))
        return "undone", ""
    if c.kind == "overwritten":
        keep = Path(c.source)
        if not keep.exists():
            return "skipped", "the saved copy is gone"
        if path.exists():
            shutil.move(str(path), str(journal._hold(path.name)))
        shutil.copy2(keep, path)
        return "undone", ""
    if c.kind == "trashed":
        keep = Path(c.source)
        if not keep.exists():
            return "skipped", "it is not in the bin any more"
        if path.exists():
            return "skipped", f"something else is at {path} now"
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(keep), str(path))
        return "undone", ""
    if c.kind == "gone":
        return "skipped", "a command deleted it and Flitli has no copy; look in the Recycle Bin"
    return "skipped", "unknown change"
