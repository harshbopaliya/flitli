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
from typing import AsyncIterator, Callable

from .base import ChatModel, Message, ModelError, Usage
from .pricing import reported_cost_inr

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
    answers: list = field(default_factory=list)  # (model name, cached input tokens) per turn, for flitli bench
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
            self.answers.append((getattr(model, "name", ""), self.usage.cached_tokens))


async def _warm(model: ChatModel) -> None:
    warm = getattr(model, "warm", None)
    if warm is not None:
        try:
            await warm()
        except Exception:
            pass


@dataclass
class FallbackModel:
    """Try configured models in order, falling back to the next provider on errors."""

    models: list[ChatModel]
    on_fallback: Callable[[str, str], None] | None = None
    usage: Usage = field(default_factory=Usage)
    last: ChatModel | None = None
    _start_index: int = 0
    first_task: str | None = None  # optional fast model is only for this initial request
    turn_cost_inr: float | None = None

    @property
    def name(self) -> str:
        active = self.last or self.models[self._start_index]
        return active.name

    async def warm(self) -> None:
        await _warm(self.models[self._start_index])

    async def stream(self, messages: list[Message], max_tokens: int = 1500) -> AsyncIterator[str]:
        if self.first_task is not None and (
            self.last is not None
            or [m.content for m in messages if m.role == "user"] != [self.first_task]
            or any(m.role == "assistant" or m.images for m in messages)
        ):
            self._start_index = 1
        last_err: ModelError | None = None
        self.usage = Usage()
        self.turn_cost_inr = 0.0
        for idx in range(self._start_index, len(self.models)):
            model = self.models[idx]
            if idx > self._start_index:
                prev = self.models[idx - 1]
                if self.on_fallback is not None:
                    self.on_fallback(prev.name, model.name)
                else:
                    print(f"  ! {prev.name} failed; switched to {model.name}", flush=True)
            if hasattr(model, "usage") and model.usage is not None:
                model.usage.input_tokens = model.usage.output_tokens = 0
                if hasattr(model.usage, "cached_tokens"):
                    model.usage.cached_tokens = 0
            started = False
            rejected = False
            try:
                async with contextlib.aclosing(model.stream(messages, max_tokens=max_tokens)) as chunks:
                    async for chunk in chunks:
                        started = True
                        yield chunk
                self._start_index = idx
                return
            except ModelError as exc:
                # A refused request with no reported usage can be priced at zero.
                # Transport errors and provider failures leave its cost unknown.
                rejected = str(exc).startswith(("HTTP 400", "HTTP 401", "HTTP 403", "HTTP 404", "HTTP 422", "HTTP 429")) and not started
                if started:
                    raise
                last_err = exc
            finally:
                self.last = model
                inp, out = model.usage.input_tokens, model.usage.output_tokens
                cached = getattr(model.usage, "cached_tokens", 0)
                self.usage.input_tokens += inp
                self.usage.output_tokens += out
                self.usage.cached_tokens += cached
                attempt_cost = 0.0 if rejected and not inp and not out else reported_cost_inr(model.name, inp, out, cached)
                if attempt_cost is None or self.turn_cost_inr is None:
                    self.turn_cost_inr = None
                else:
                    self.turn_cost_inr += attempt_cost
        assert last_err is not None
        raise last_err
