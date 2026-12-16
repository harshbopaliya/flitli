"""Two models behind one: routine turns go to a small fast model, hard ones
to the strong model (issue #40).

A Router streams like any adapter, so a caller that knows nothing about
routing still works. The strong model answers a turn when:
  - the caller says so: stream(..., hard=True), or router.hard = True
    before the call (it applies to that one call);
  - a screenshot is attached (the fast model may not see well, or at all);
  - the caller's last answer was invalid: the newest user message holds one
    more `failure_marker` than the turn before;
  - the fast model fails before saying anything."""

from __future__ import annotations

import asyncio
import contextlib
import weakref
from dataclasses import dataclass, field
from typing import AsyncIterator

from .base import ChatModel, Message, ModelError, Usage

# The screen agent's note after an answer it could not use.
FAILURE_MARKER = "answer was not valid"


@dataclass
class Router:
    fast: ChatModel
    strong: ChatModel
    hard: bool = False  # set by a caller that knows the next turn is hard
    failure_marker: str = FAILURE_MARKER
    usage: Usage = field(default_factory=Usage)
    last: ChatModel | None = None  # the model that answered the last turn
    _failures: int = 0
    _warmed: weakref.WeakSet = field(default_factory=weakref.WeakSet)
    _tasks: set = field(default_factory=set)

    @property
    def name(self) -> str:
        return f"{self.fast.name} (hard turns: {self.strong.name})"

    def pick(self, messages: list[Message], hard: bool = False) -> ChatModel:
        users = [m for m in messages if m.role == "user"]
        failures = users[-1].content.count(self.failure_marker) if users else 0
        failed, self._failures = failures > self._failures, failures  # a new goal starts again at 0
        if hard or self.hard or failed or any(m.images for m in messages):
            return self.strong
        return self.fast

    async def warm(self) -> None:
        await asyncio.gather(*(_warm(m) for m in (self.fast, self.strong)))

    def _warm_once(self, other: ChatModel) -> None:
        """Open the other model's connection in the background, once per event
        loop, so a switch between the models does not wait for a handshake."""
        loop = asyncio.get_running_loop()
        if loop in self._warmed:
            return
        self._warmed.add(loop)
        task = loop.create_task(_warm(other))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def stream(self, messages: list[Message], max_tokens: int = 1500, hard: bool = False) -> AsyncIterator[str]:
        model = self.pick(messages, hard)
        self.hard = False
        self._warm_once(self.fast if model is self.strong else self.strong)
        used = [model]
        started = False
        try:
            try:
                async with contextlib.aclosing(model.stream(messages, max_tokens=max_tokens)) as chunks:
                    async for chunk in chunks:
                        started = True
                        yield chunk
            except ModelError:
                if model is self.strong or started:
                    raise
                model = self.strong  # the fast model failed before answering: ask the strong one
                used.append(model)
                async with contextlib.aclosing(model.stream(messages, max_tokens=max_tokens)) as chunks:
                    async for chunk in chunks:
                        yield chunk
        finally:
            self.last = model
            self.usage.input_tokens = sum(m.usage.input_tokens for m in used)
            self.usage.output_tokens = sum(m.usage.output_tokens for m in used)
            self.usage.cached_tokens = sum(getattr(m.usage, "cached_tokens", 0) for m in used)


async def _warm(model: ChatModel) -> None:
    warm = getattr(model, "warm", None)
    if warm is not None:
        try:
            await warm()
        except Exception:
            pass
