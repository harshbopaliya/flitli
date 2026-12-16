"""The screen agent's loop: look, decide one step, show where, ask if it is
risky, do it, look again.

Each turn the model sees a fresh screenshot and the steps so far, and
answers with one JSON object:

    {"action": "click", "x": 412, "y": 230, "why": "open the File menu"}

Actions: click, double_click, right_click, type, key, scroll, wait, done, fail.
Coordinates are pixels of the screenshot. A step that sends, posts, deletes,
buys, pays, installs or submits says "risky": true, and runs only after the
user says yes.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from typing import Callable

from ..llm.base import Message

MAX_STEPS = 25
SETTLE_S = 0.7  # let the app redraw before the next look
ACTIONS = ("click", "double_click", "right_click", "type", "key", "scroll", "wait", "done", "fail")
POINTED = ("click", "double_click", "right_click", "scroll")

PROMPT = """You operate a Windows computer for a person who is not technical, by looking at screenshots
and using the mouse and keyboard like a person. Goal: {goal}

Each turn you get a new screenshot ({width}x{height} pixels) and the steps done so far.
Answer with ONE JSON object and nothing else:
  {{"action": "click", "x": 412, "y": 230, "why": "open the File menu"}}
Actions:
  click / double_click / right_click   x, y: the centre of what to press, in screenshot pixels
  type     "text": what to type (click the field first)
  key      "keys": a key or combination, e.g. "enter", "ctrl+s", "alt+f4", "win"
  scroll   x, y and "amount": negative scrolls down, positive up
  wait     the app is still loading
  done     "summary": one short sentence, the goal is reached (check the screenshot first)
  fail     "summary": why it cannot be done
Always add "why": a few plain words a person can follow.
Add "risky": true when the step sends, posts, deletes, buys, pays, installs, submits a form,
or closes unsaved work; the person is asked first.
Never type passwords, card numbers or one-time codes: answer fail and say the person must do that part."""


@dataclass
class Action:
    action: str
    x: float | None = None
    y: float | None = None
    text: str = ""
    keys: str = ""
    amount: int = 0
    why: str = ""
    risky: bool = False
    summary: str = ""


def parse_action(reply: str) -> Action:
    """The first JSON object in a model reply, checked. Raises ValueError."""
    match = re.search(r"\{.*\}", reply, re.S)
    if not match:
        raise ValueError("no JSON object in the reply")
    data = json.loads(match.group(0))
    kind = str(data.get("action", "")).lower()
    if kind not in ACTIONS:
        raise ValueError(f"unknown action {kind!r}")
    act = Action(kind, why=str(data.get("why", "")), risky=bool(data.get("risky", False)),
                 text=str(data.get("text", "")), keys=str(data.get("keys", "")),
                 summary=str(data.get("summary", "")))
    if kind in POINTED:
        try:
            act.x, act.y = float(data["x"]), float(data["y"])
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"{kind} needs numbers x and y") from None
    if kind == "scroll":
        act.amount = int(data.get("amount", -3) or -3)
    if kind == "type" and not act.text:
        raise ValueError("type needs text")
    if kind == "key" and not act.keys:
        raise ValueError("key needs keys")
    return act


@dataclass
class ScreenHooks:
    point: Callable[[int, int, str], None] = lambda x, y, why: None  # show where the next step happens
    confirm: Callable[[str], bool] = lambda q: False  # ask the person; True means yes
    log: Callable[[str], None] = lambda s: None
    stopped: Callable[[], bool] = lambda: False


@dataclass
class ScreenAgent:
    model: object  # a ChatModel that can see images
    take_shot: Callable  # () -> capture.Shot
    control: object  # capture.control.Windows or a test double
    hooks: ScreenHooks = field(default_factory=ScreenHooks)
    max_steps: int = MAX_STEPS
    settle_s: float = SETTLE_S

    def run(self, goal: str) -> str:
        """Work towards `goal`; returns a short result for the main agent.

        Called from inside the main agent's event loop, so the screen work
        gets its own thread and loop, and a fresh HTTP connection."""
        import threading

        result: list[str] = []

        def work() -> None:
            if hasattr(self.model, "client"):
                self.model.client = None  # a connection belongs to one event loop
            try:
                result.append(asyncio.run(self._run(goal)))
            except Exception as exc:  # reported to the main agent, which tells the user
                result.append(f"the screen agent stopped: {exc}")

        t = threading.Thread(target=work, daemon=True)
        t.start()
        t.join()
        return result[0] if result else "the screen agent stopped"

    async def _ask_model(self, messages: list[Message]) -> str:
        reply = ""
        async for chunk in self.model.stream(messages, max_tokens=400):
            reply += chunk
        return reply

    async def _run(self, goal: str) -> str:
        done_steps: list[str] = []
        problems = 0
        for _ in range(self.max_steps):
            if self.hooks.stopped():
                return "stopped by the user"
            shot = self.take_shot()
            history = "\n".join(f"{i}. {s}" for i, s in enumerate(done_steps, 1)) or "none yet"
            messages = [
                Message("system", PROMPT.format(goal=goal, width=shot.width, height=shot.height)),
                Message("user", f"Steps so far:\n{history}\n\nWhat is the next step?", images=[shot.png]),
            ]
            reply = await self._ask_model(messages)
            try:
                act = parse_action(reply)
            except (ValueError, json.JSONDecodeError) as exc:
                problems += 1
                if problems >= 3:
                    return f"the screen agent could not continue: {exc}"
                done_steps.append(f"(my last answer was not valid: {exc}; answer with one JSON object)")
                continue
            if act.action == "done":
                return act.summary or "done"
            if act.action == "fail":
                return f"could not do it on screen: {act.summary or act.why}"
            label = act.why or act.action
            if act.action in POINTED:
                sx, sy = shot.to_screen(act.x, act.y)
                self.hooks.point(sx, sy, label)
            self.hooks.log(f"{act.action}: {label}")
            if act.risky and not self.hooks.confirm(label):
                return f"the user said no to: {label}. Nothing more was done on screen."
            self._do(act, shot)
            done_steps.append(_describe(act))
            time.sleep(self.settle_s)
        return f"stopped after {self.max_steps} screen steps without finishing"

    def _do(self, act: Action, shot) -> None:
        c = self.control
        if act.action in POINTED:
            x, y = shot.to_screen(act.x, act.y)
            if act.action == "scroll":
                c.scroll(x, y, act.amount)
            else:
                c.click(x, y, button="right" if act.action == "right_click" else "left",
                        times=2 if act.action == "double_click" else 1)
        elif act.action == "type":
            c.type_text(act.text)
        elif act.action == "key":
            c.press(act.keys)
        elif act.action == "wait":
            time.sleep(1.5)


def _describe(act: Action) -> str:
    where = f" at ({act.x:.0f}, {act.y:.0f})" if act.x is not None else ""
    what = {"type": f' "{act.text[:60]}"', "key": f" {act.keys}", "scroll": f" {act.amount}"}.get(act.action, "")
    return f"{act.action}{where}{what}: {act.why}"
