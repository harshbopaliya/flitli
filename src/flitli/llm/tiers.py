"""Tiered models (route = "auto"): a task starts on the cheapest model that
should manage it and moves one tier up only when that model is seen to fail.
No extra model call decides anything.

Where it starts: the small model, or the medium one for clearly multi-step or
code-writing requests. The strong model is never a start.

When it moves up, read from the conversation the agent sends:
  - a reply with no action in it (an empty one too);
  - the same steps twice in a row;
  - a failed action result in two turns in a row.
The last two count only replies of the current model, so a new one gets its
own two tries. The conversation is kept, and a reply that started streaming is
never asked for again. A model that fails before saying anything hands the
turn to the tier below, which then stays the highest for this task."""

from __future__ import annotations

import contextlib
import re
import time
from dataclasses import dataclass, field
from typing import AsyncIterator, Callable

from ..constants import TIERS
from .base import ChatModel, Message, ModelError, Usage
from .pricing import reported_cost_inr

# ------------------------------------------------------------ where to start
_SEQUENCE = re.compile(
    r"\b(?:and then|then|after that|afterwards|followed by|finally|phir|pachi)\b"
    r"|और फिर|उसके बाद|અને પછી|ફરી પછી|তারপর|பிறகு|తర్వాత|ನಂತರ|പിന്നെ|پھر", re.I)
_WRITE_VERB = re.compile(
    r"\b(?:write|make|create|build|code|develop|fix|debug|refactor|implement|generate|banao|bana|likho)\b"
    r"|बनाओ|लिखो|બનાવો|લખો", re.I)
_CODE_NOUN = re.compile(
    r"\b(?:code|script|program|function|python|javascript|typescript|html|css|sql|website|web ?page|web ?app|game|app)\b"
    r"|स्क्रिप्ट|प्रोग्राम|वेबसाइट|गेम|સ્ક્રિપ્ટ|પ્રોગ્રામ|વેબસાઇટ|ગેમ", re.I)
_LIST_ITEM = re.compile(r"^\s*(?:\d+[.)]|[-*•])\s", re.M)
LONG_WORDS = 60
# Notes Flitli adds after the request itself (lanes.with_context, live._with_cut).
# They are about earlier tasks, so they say nothing about how hard this one is.
_NOTES = re.compile(r"\n\n(?:Earlier tasks in this conversation|\(The user said this while|\(Open windows, front first|\(Write say and done in)")


def starting_tier(task: str) -> str:
    """"medium" for clearly multi-step or code-writing requests, else "small"."""
    task = _NOTES.split(task, maxsplit=1)[0]
    text = re.sub(r"\bvs ?code\b", "editor", task, flags=re.I)  # an app's name, not code
    words = len(text.split())
    steps = len(_SEQUENCE.findall(text))
    if (_WRITE_VERB.search(text) and _CODE_NOUN.search(text)
            or steps >= 2 or (steps and words > 20) or words > LONG_WORDS
            or len(_LIST_ITEM.findall(text)) >= 3):
        return "medium"
    return "small"


# ------------------------------------------------------- is the model failing?
# The notes hands/agent.py puts in the conversation.
NO_ACTIONS_NOTE = "Write actions only"
RESULTS_PREFIX = "Results:"
_FAILED = re.compile(
    r"^(?:exit -?[1-9]\d*$|could not |the screen agent could not continue|stopped after \d+ screen steps"
    r"|this block had no end line|unknown action |no picture:|error: )", re.M)


def _steps(reply: str) -> list[str]:
    """A reply's action lines. say and wait may rightly repeat."""
    lines = (line.strip() for line in reply.splitlines())
    return [line for line in lines if line and not line.startswith(("say ", "wait "))]


def evidence(messages: list[Message], since: int = 0) -> str:
    """Why the newest turns show a failing model, or "". `since`: how many
    replies came before the current model took over."""
    if messages and messages[-1].role == "user" and messages[-1].content.startswith(NO_ACTIONS_NOTE):
        if sum(m.role == "assistant" for m in messages) > since:
            return "a reply with no action"
    replies = [m.content for m in messages if m.role == "assistant"][since:]
    if len(replies) >= 2 and _steps(replies[-1]) and _steps(replies[-1]) == _steps(replies[-2]):
        return "the same step repeated"
    results, count = [], 0
    for m in messages:
        if m.role == "assistant":
            count += 1
        elif m.role == "user" and count > since and m.content.startswith(RESULTS_PREFIX):
            results.append(m.content)
    if messages and messages[-1].content.startswith(RESULTS_PREFIX) and len(results) >= 2:
        if all(_FAILED.search(r) for r in results[-2:]):
            return "actions failed twice in a row"
    return ""


# ------------------------------------------------------------------ the model
@dataclass
class ModelStats:
    """What one model did in one task."""

    name: str  # vendor:model
    calls: int = 0
    input_tokens: int = 0  # cached ones included
    output_tokens: int = 0
    cached_tokens: int = 0
    ms: float = 0.0
    cost_inr: float | None = 0.0  # None when a call's price or usage is unknown


@dataclass
class TieredModel:
    """Streams like any adapter. One per task: `report` lists what ran."""

    models: list[ChatModel]  # smallest first
    tiers: list[str]  # the tier of each
    task: str = ""
    on_fallback: Callable[[str, str], None] | None = None  # told when the model changes
    usage: Usage = field(default_factory=Usage)
    last: ChatModel | None = None
    turn_cost_inr: float | None = None
    report: list[ModelStats] = field(default_factory=list)  # in order of first use

    def __post_init__(self) -> None:
        self._top = len(self.models) - 1  # lowered when a model can't be reached
        self._since = 0  # replies before the current model took over
        self._level = self._start()

    def _start(self) -> int:
        wanted = TIERS.index(starting_tier(self.task))
        return next((i for i, tier in enumerate(self.tiers) if TIERS.index(tier) >= wanted), len(self.tiers) - 1)

    @property
    def name(self) -> str:
        return (self.last or self.models[self._level]).name

    @property
    def tier(self) -> str:
        return self.tiers[self._level]

    async def warm(self) -> None:
        warm = getattr(self.models[self._level], "warm", None)
        if warm is not None:
            with contextlib.suppress(Exception):
                await warm()

    def _switch(self, level: int, replies: int) -> None:
        old, new = self.models[self._level].name, self.models[level].name
        self._level, self._since = level, replies
        if self.on_fallback is not None:
            self.on_fallback(old, new)
        else:
            print(f"  ! switched from {old} to {new}", flush=True)

    def _count(self, model: ChatModel, started_at: float, refused: bool) -> None:
        inp, out = model.usage.input_tokens, model.usage.output_tokens
        cached = getattr(model.usage, "cached_tokens", 0)
        cost = 0.0 if refused and not inp and not out else reported_cost_inr(model.name, inp, out, cached)
        stats = next((s for s in self.report if s.name == model.name), None)
        if stats is None:
            stats = ModelStats(model.name)
            self.report.append(stats)
        stats.calls += 1
        stats.input_tokens += inp
        stats.output_tokens += out
        stats.cached_tokens += cached
        stats.ms += (time.perf_counter() - started_at) * 1000
        stats.cost_inr = None if cost is None or stats.cost_inr is None else stats.cost_inr + cost
        self.usage.input_tokens += inp
        self.usage.output_tokens += out
        self.usage.cached_tokens += cached
        self.turn_cost_inr = None if cost is None or self.turn_cost_inr is None else self.turn_cost_inr + cost

    async def stream(self, messages: list[Message], max_tokens: int = 1500) -> AsyncIterator[str]:
        replies = sum(m.role == "assistant" for m in messages)
        if not replies:  # a new conversation
            self._level, self._since, self._top = self._start(), 0, len(self.models) - 1
        elif self._level < self._top and evidence(messages, self._since):
            self._switch(self._level + 1, replies)
        self.usage = Usage()
        self.turn_cost_inr = 0.0
        while True:
            model = self.models[self._level]
            self.last = model
            model.usage.input_tokens = model.usage.output_tokens = 0
            if hasattr(model.usage, "cached_tokens"):
                model.usage.cached_tokens = 0
            said = refused = False
            started_at = time.perf_counter()
            try:
                async with contextlib.aclosing(model.stream(messages, max_tokens=max_tokens)) as chunks:
                    async for chunk in chunks:
                        said = True
                        yield chunk
                return
            except ModelError as exc:
                refused = not said and str(exc).startswith(("HTTP 400", "HTTP 401", "HTTP 403", "HTTP 404", "HTTP 422", "HTTP 429"))
                if said or not self._level:
                    raise
            finally:
                self._count(model, started_at, refused)
            self._top = self._level - 1
            self._switch(self._top, replies)
