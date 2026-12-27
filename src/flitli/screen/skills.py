"""Learned skills: a screen goal that went well is kept as its steps, by control
kind and name, and the same goal in the same app next time runs those steps
with no model call.

A skill is saved only when every step named a control from the screen JSON
(or was a key, typed text or a wait), nothing was risky, and every step changed
the screen. On replay each step finds its control again by kind and name in a
fresh read of the window; the first step that can't find it, changes nothing
or misses its expected words hands the rest to the model, which sees what was
already done. A skill that fails twice is dropped.

The file is ~/.flitli/skills.json, on this computer only. Typed text is kept
in it, so nothing is learned from a step that typed into a password box (the
screen agent never types those anyway)."""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

FILE = "skills.json"
MAX_SKILLS = 200  # the oldest unused ones go first
RETIRE_AFTER = 2  # failed replays in a row before a skill is dropped
LEARNABLE = ("click", "double_click", "right_click", "scroll", "type", "key", "wait")
NEEDS_TARGET = ("click", "double_click", "right_click", "scroll")


def goal_key(goal: str, app: str) -> str:
    """The same request in the same app: case, spacing and end punctuation don't matter."""
    words = re.sub(r"\s+", " ", goal.casefold()).strip(" .!?।॥")
    return f"{app.casefold().strip()}|{words}"


@dataclass
class Step:
    action: str
    kind: str = ""  # the control's kind and name, e.g. "Button" "Save"; empty for a key or untargeted typing
    name: str = ""
    text: str = ""
    keys: str = ""
    amount: int = 0
    expect: str = ""


@dataclass
class Skill:
    steps: list[Step]
    summary: str
    end_title: str = ""  # the front window's title when it was done
    uses: int = 0
    failures: int = 0
    last_used: float = field(default_factory=time.time)


class SkillBook:
    def __init__(self, data_dir: str, enabled: bool = True):
        self.path = Path(os.path.expanduser(data_dir)) / FILE
        self.enabled = enabled
        self._lock = threading.Lock()

    def _load(self) -> dict[str, Skill]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        out = {}
        for key, item in raw.items() if isinstance(raw, dict) else []:
            try:
                steps = [Step(**s) for s in item["steps"]]
                out[key] = Skill(steps, str(item.get("summary", "")), str(item.get("end_title", "")),
                                 int(item.get("uses", 0)), int(item.get("failures", 0)),
                                 float(item.get("last_used", 0)))
            except (KeyError, TypeError, ValueError):
                continue  # a damaged entry is skipped, never trusted
        return out

    def _save(self, skills: dict[str, Skill]) -> None:
        if len(skills) > MAX_SKILLS:
            for key in sorted(skills, key=lambda k: skills[k].last_used)[:len(skills) - MAX_SKILLS]:
                del skills[key]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {k: {**asdict(v), "steps": [asdict(s) for s in v.steps]} for k, v in skills.items()}
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".skills-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass

    def find(self, goal: str, app: str) -> Skill | None:
        if not self.enabled or not app:
            return None
        with self._lock:
            return self._load().get(goal_key(goal, app))

    def learn(self, goal: str, app: str, steps: list[Step], summary: str, end_title: str = "") -> None:
        if not self.enabled or not app or not steps:
            return
        with self._lock:
            skills = self._load()
            skills[goal_key(goal, app)] = Skill(list(steps), summary, end_title)
            self._save(skills)

    def worked(self, goal: str, app: str) -> None:
        self._mark(goal, app, ok=True)

    def failed(self, goal: str, app: str) -> None:
        self._mark(goal, app, ok=False)

    def _mark(self, goal: str, app: str, ok: bool) -> None:
        if not self.enabled:
            return
        with self._lock:
            skills = self._load()
            key = goal_key(goal, app)
            skill = skills.get(key)
            if skill is None:
                return
            skill.last_used = time.time()
            if ok:
                skill.uses += 1
                skill.failures = 0
            else:
                skill.failures += 1
                if skill.failures >= RETIRE_AFTER:
                    del skills[key]
            self._save(skills)
