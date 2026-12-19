"""A local log of screen steps, with "undo what you can" (#56).

Each screen step adds one JSON line to data_dir/audit.jsonl: the time, the
task, the app (its window title), the action, the target and the result,
and whether it can be reversed and how. Never stored: screenshots, and the
text that was typed (only its length). `flitli audit` lists the last task's
steps; `flitli audit --undo` runs the reversible ones in reverse order and
says, for every step, whether it was undone or skipped and why.

Undo is best effort: Ctrl+Z for typed text, scrolling back, toggling a
format key again, and closing an app Flitli opened (after asking). A click,
a drop, a sent message or a deleted file is not reversed here; #15 undoes
file changes for a whole task.
"""

from __future__ import annotations

import json
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

FILE = "audit.jsonl"
MAX_LINES = 5000  # older lines are dropped, so the file stays small
TOGGLES = {"ctrl+b", "ctrl+i", "ctrl+u"}  # pressing again turns the format back off


def reversible(act, result: str, risky: bool = False) -> tuple[bool, dict | None, str]:
    """(can it be undone, how, why not) for one screen step that ran."""
    kind = act.action
    if result != "done":
        return False, None, "it did not run"
    if risky:
        return False, None, "it sent, deleted or confirmed something, which cannot be taken back here"
    if kind == "type":
        return True, {"keys": "ctrl+z"}, ""
    if kind == "scroll":
        return True, {"scroll": [act.sx, act.sy, -int(act.amount or 0)]}, ""
    if kind == "key":
        keys = (act.keys or "").strip().lower().replace(" ", "")
        if keys in TOGGLES:
            return True, {"keys": keys}, ""
        return False, None, f"{act.keys} has no known opposite"
    if kind == "open":
        return True, {"close": act.app}, ""
    if kind in ("focus", "press", "release"):
        return False, None, "nothing to undo"
    if kind == "drag":
        return False, None, "a drop cannot be safely reversed yet"
    return False, None, "what a click changed cannot be known"


@dataclass
class AuditLog:
    data_dir: str | Path
    enabled: bool = True
    task: str = field(default_factory=lambda: f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}")
    clock: Callable[[], float] = time.time

    @property
    def path(self) -> Path:
        return Path(self.data_dir) / FILE

    def step(self, act, app: str, result: str, risky: bool = False) -> None:
        """One screen step: what it did, where, and how it came out."""
        if not self.enabled:
            return
        ok, how, why = reversible(act, result, risky)
        target = act.control_label or ""
        if act.target is not None:
            target = f"#{act.target} {target}".strip()
        elif act.sx is not None:
            target = target or f"({act.sx}, {act.sy})"
        if act.action == "drag" and act.ex is not None:
            target = f"{target} -> {act.to_label or f'({act.ex}, {act.ey})'}"
        line = {
            "time": round(self.clock(), 3), "task": self.task, "app": (app or "")[:120], "action": act.action,
            "target": target[:120], "result": result[:200], "reversible": ok, "undo": how, "why_not": why,
        }
        if act.action == "type":
            line["typed_chars"] = len(act.text or "")  # the text itself is never stored
        elif act.action == "key":
            line["keys"] = act.keys
        elif act.action == "open":
            line["app_opened"] = act.app
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
        self._trim()

    def _trim(self) -> None:
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return
        if len(lines) > MAX_LINES:
            self.path.write_text("\n".join(lines[-MAX_LINES:]) + "\n", encoding="utf-8")


def read(data_dir: str | Path) -> list[dict]:
    path = Path(data_dir) / FILE
    if not path.is_file():
        return []
    out = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(raw))
        except ValueError:
            continue
    return out


def last_task(data_dir: str | Path) -> list[dict]:
    """The steps of the most recent task in the log, oldest first."""
    entries = read(data_dir)
    if not entries:
        return []
    task = entries[-1].get("task")
    return [e for e in entries if e.get("task") == task]


def describe(entry: dict) -> str:
    """One line for a person: "type 12 characters in Notepad (can undo)"."""
    what = entry.get("action", "")
    if what == "type":
        what = f"type {entry.get('typed_chars', 0)} characters"
    elif what == "key":
        what = f"press {entry.get('keys', '')}"
    elif what == "open":
        what = f"open {entry.get('app_opened', '')}"
    target = entry.get("target") or ""
    if target and entry.get("action") not in ("type", "key", "open"):
        what += f" {target}"
    app = f" in {entry['app']}" if entry.get("app") else ""
    tail = "can undo" if entry.get("reversible") else f"can't undo: {entry.get('why_not') or 'unknown'}"
    result = "" if entry.get("result") == "done" else f", {entry.get('result')}"
    return f"{what}{app}{result} ({tail})"


def undo(entries: list[dict], control, confirm: Callable[[str], bool] = lambda q: False,
         focus: Callable[[str], object] | None = None) -> list[tuple[dict, str, str]]:
    """Reverse what can be reversed, newest first. Returns (entry, "undone" or
    "skipped", why) for every step, so the person sees what stayed."""
    out: list[tuple[dict, str, str]] = []
    for entry in reversed(entries):
        how = entry.get("undo")
        if not entry.get("reversible") or not how:
            out.append((entry, "skipped", entry.get("why_not") or "it cannot be undone"))
            continue
        try:
            if "close" in how:
                name = how["close"]
                if not confirm(f"Close {name}? If it has unsaved work, it asks you first."):
                    out.append((entry, "skipped", "you said no"))
                    continue
                if focus is not None and not focus(name):
                    out.append((entry, "skipped", f"no window called {name} is open"))
                    continue
                control.press("alt+f4")
            elif "keys" in how:
                if focus is not None and entry.get("app") and not focus(entry["app"]):
                    out.append((entry, "skipped", f"{entry['app']} is not open any more"))
                    continue
                control.press(how["keys"])
            elif "scroll" in how:
                x, y, amount = how["scroll"]
                control.scroll(x, y, amount)
            else:
                out.append((entry, "skipped", "it cannot be undone"))
                continue
        except Exception as exc:  # best effort: say what failed and go on
            out.append((entry, "skipped", f"it failed: {exc}"))
            continue
        out.append((entry, "undone", ""))
    return out
