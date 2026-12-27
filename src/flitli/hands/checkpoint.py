"""Keep a task's progress, so a dropped connection can resume it (#90).

After each turn the task, its messages and its finished steps are saved in
a small JSON file in data_dir/tasks/, under a short id. Before a step runs
it is marked as started, and as finished after. When the connection drops
mid-task the file stays; "continue" (in any of the usual words) loads it
and the agent goes on from the next turn with the same messages. A step
that had started but not finished is asked about before it runs again.
The file is deleted when the task ends, finished or stopped.

Never saved: pictures (screenshots, webcam frames) and the values of API
keys, which are replaced with *** wherever they appear.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..llm.base import Message

FOLDER = "tasks"
MAX_AGE_S = 7 * 24 * 3600  # older saved tasks are not offered for "continue"

# "continue", in the words people use, and nothing more in the sentence.
CONTINUE = {
    "continue", "resume", "carry on", "go on", "keep going", "continue the task", "continue it",
    "aage badho", "aage badhao", "chalu rakho", "jaari rakho", "jari rakho", "continue karo", "phir se shuru karo",
    "आगे बढ़ो", "जारी रखो", "चालू रखो", "आगे करो",
    "aagal vadho", "chalu rakho", "aagal karo", "આગળ વધો", "ચાલુ રાખો",
    "पुढे चला", "चालू ठेवा", "চালিয়ে যাও", "தொடரு", "தொடர்", "కొనసాగించు", "ಮುಂದುವರಿಸು", "തുടരുക", "ਜਾਰੀ ਰੱਖੋ", "جاری رکھو",
}


def is_continue(text: str) -> bool:
    """True when the whole request is "continue" (or the same in another language)."""
    words = re.sub(r"[.!?।,]+", " ", (text or "").lower()).split()
    if words and words[0] in ("please", "plz", "ok", "okay", "haan", "ha"):
        words = words[1:]
    return " ".join(words) in CONTINUE


def _scrub(text: str) -> str:
    """API key values from the environment never reach the file."""
    for name, value in os.environ.items():
        if value and len(value) >= 12 and any(w in name.upper() for w in ("KEY", "TOKEN", "SECRET")):
            text = text.replace(value, "***")
    return text


@dataclass
class Checkpoint:
    path: Path
    task: str = ""
    messages: list[Message] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    turn: int = 0  # the last turn whose results are saved
    started: str = ""  # a step that started and has not finished
    ran: list[str] = field(default_factory=list)  # steps finished in the current, not-yet-saved turn (#82)
    saved_at: float = 0.0

    @property
    def id(self) -> str:
        return self.path.stem

    @classmethod
    def new(cls, data_dir: str | Path) -> "Checkpoint":
        folder = Path(data_dir) / FOLDER
        return cls(folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}.json")

    @classmethod
    def read(cls, path: str | Path) -> "Checkpoint":
        path = Path(path)
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(path, data.get("task", ""), [Message(m["role"], m["content"]) for m in data.get("messages", [])],
                   list(data.get("steps", [])), int(data.get("turn", 0)), data.get("started", ""),
                   list(data.get("ran", [])), float(data.get("saved_at", 0.0)))

    @property
    def resumable(self) -> bool:
        return bool(self.messages)

    def save(self, task: str, messages: list[Message], steps: list[str], turn: int) -> None:
        # the turn is committed into messages, so its streamed steps are no longer pending
        self.task, self.messages, self.steps, self.turn, self.ran = task, list(messages), list(steps), turn, []
        self._write()

    def start(self, step: str) -> None:
        self.started = step
        self._write()

    def finish(self, step: str) -> None:
        self.started = ""
        self.ran.append(step)  # a streamed step that completed before the turn was saved (#82)
        self._write()

    def _write(self) -> None:
        if not self.messages and not self.task:
            return  # nothing to keep yet
        self.saved_at = time.time()
        data = {
            "task": _scrub(self.task),
            "messages": [{"role": m.role, "content": _scrub(m.content)} for m in self.messages],  # no pictures
            "steps": [_scrub(s) for s in self.steps],
            "turn": self.turn,
            "started": _scrub(self.started),
            "ran": [_scrub(s) for s in self.ran],
            "saved_at": self.saved_at,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)

    def delete(self) -> None:
        for p in (self.path, self.path.with_suffix(".tmp")):
            try:
                p.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                pass


def latest(data_dir: str | Path, max_age_s: float = MAX_AGE_S, now: float | None = None) -> Checkpoint | None:
    """The newest saved task that can be resumed, or None."""
    folder = Path(data_dir) / FOLDER
    if not folder.is_dir():
        return None
    now = time.time() if now is None else now
    found = []
    for path in folder.glob("*.json"):
        try:
            cp = Checkpoint.read(path)
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if cp.resumable and now - cp.saved_at <= max_age_s:
            found.append(cp)
    return max(found, key=lambda c: c.saved_at) if found else None


def resumed_note(step: str, again: bool) -> str:
    """Told to the model when a task is resumed after a step that had started."""
    if not step:
        return "[resumed after a dropped connection] Go on from where you stopped."
    answer = ("the user said it may run again if it is still needed" if again else
              "the user said not to run it again; check whether it finished before going on")
    return (f"[resumed after a dropped connection] The step `{step}` had started but may not have finished: "
            f"{answer}.")
