"""Anthropic Claude through the Messages API (POST /messages, streamed)."""

from __future__ import annotations

import contextlib
import json
from typing import AsyncIterator

from .base import HTTPModel, Message, ModelError, b64, image_mime, split_system

API_VERSION = "2023-06-01"
# Prompt caching (issue #39): mark the stable start of the prompt so the next
# call reads it from cache. Anthropic only caches prompts past ~1024 tokens,
# so short prompts are sent plain.
CACHE = {"type": "ephemeral"}
CACHE_MIN_CHARS = 1000


def _blocks(content: str | list) -> list:
    return [{"type": "text", "text": content}] if isinstance(content, str) else content


class Anthropic(HTTPModel):
    def headers(self) -> dict[str, str]:
        return {
            "content-type": "application/json",
            "x-api-key": self.require_key("ANTHROPIC_API_KEY"),
            "anthropic-version": API_VERSION,
        }

    def reasoning_steps(self) -> list[dict]:
        """Thinking for `self.reasoning`. Claude Sonnet 5.5, Haiku 5.5, Opus 5.5
        and Sonnet 5 think by default when told nothing, so "off" has to be sent:
        Sonnet 5.5 refuses "disabled" and takes "between_tools" (no thinking
        without tools); Sonnet 5.6, Opus 5.5 and 5.6 and Fable can't turn it
        off, so the least effort is asked. Effort "low" also makes replies shorter and faster.
        Older models that know neither field fall back step by step."""
        level, model = self.reasoning, self.model.lower()
        if level == "default":
            return [{}]
        if level != "off":
            return [{"thinking": {"type": "adaptive"}, "output_config": {"effort": level}},
                    {"output_config": {"effort": level}}, {}]
        low = {"output_config": {"effort": "low"}}
        if "sonnet-5-5" in model:
            return [{"thinking": {"type": "between_tools"}, **low}, low, {}]
        if any(name in model for name in ("sonnet-5-6", "opus-5-5", "opus-5-6", "fable", "mythos")):
            return [low, {}]
        return [{"thinking": {"type": "disabled"}, **low}, {"thinking": {"type": "disabled"}}, low, {}]

    def payload(self, messages: list[Message], max_tokens: int, step: int | None = None) -> dict:
        system = "\n\n".join(m.content for m in messages if m.role == "system")
        turns: list[dict] = []
        for m in messages:
            if m.role == "system":
                continue
            content: str | list = m.content
            if m.images:  # screenshots go first, then the words about them
                content = [{"type": "image", "source": {"type": "base64", "media_type": image_mime(img), "data": b64(img)}}
                           for img in m.images] + [{"type": "text", "text": m.content}]
            # The API wants user and assistant turns to alternate.
            if turns and turns[-1]["role"] == m.role:
                last = turns[-1]
                if isinstance(last["content"], str) and isinstance(content, str):
                    last["content"] += "\n\n" + content
                else:
                    last["content"] = _blocks(last["content"]) + _blocks(content)
            else:
                turns.append({"role": m.role, "content": content})
        body: dict = {"model": self.model, "messages": turns, "max_tokens": max_tokens, "stream": True}
        if system:
            body["system"] = system
        size = len(system) + sum(len(json.dumps(t["content"])) for t in turns[:-1])
        if self.prompt_cache and size >= CACHE_MIN_CHARS:
            if system:
                fixed, rest = split_system(system)  # only the fixed start is the same next task
                body["system"] = [{"type": "text", "text": fixed, "cache_control": CACHE}]
                if rest:
                    body["system"].append({"type": "text", "text": rest})
            if len(turns) >= 3:  # the history before the newest turn stays the same next call
                stable = turns[-2]
                stable["content"] = [dict(b) for b in _blocks(stable["content"])]
                stable["content"][-1]["cache_control"] = CACHE
        steps = self.reasoning_steps()
        return self.apply_reasoning(body, steps[self.reasoning_step() if step is None else step])

    async def list_models(self) -> list[str] | None:
        data = await self.get_json(f"{self.base_url}/models", self.headers())
        items = data.get("data")
        if not isinstance(items, list):
            return None
        return [m["id"] for m in items if isinstance(m, dict) and m.get("id")]

    async def stream(self, messages: list[Message], max_tokens: int = 1500) -> AsyncIterator[str]:
        url = f"{self.base_url}/messages"
        async with contextlib.aclosing(self._stream_reasoning(url, self.headers(), messages, max_tokens)) as events:
            async for event in events:
                kind = event.get("type")
                if kind == "content_block_delta":
                    delta = event.get("delta") or {}
                    if delta.get("type") == "text_delta" and delta.get("text"):
                        yield delta["text"]
                elif kind == "message_start":
                    usage = (event.get("message") or {}).get("usage") or {}
                    read = usage.get("cache_read_input_tokens") or 0
                    # input_tokens leaves out cached tokens; count them all as input
                    self.usage.input_tokens = (usage.get("input_tokens") or 0) + read + (usage.get("cache_creation_input_tokens") or 0)
                    self.usage.cached_tokens = read
                elif kind == "message_delta":
                    self.usage.output_tokens = (event.get("usage") or {}).get("output_tokens") or 0
                elif kind == "error":
                    raise ModelError(str((event.get("error") or {}).get("message", event)))
