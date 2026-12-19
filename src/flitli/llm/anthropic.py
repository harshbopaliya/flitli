"""Anthropic Claude through the Messages API (POST /messages, streamed)."""

from __future__ import annotations

import json
from typing import AsyncIterator

from .base import HTTPModel, Message, ModelError, b64, image_mime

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

    def payload(self, messages: list[Message], max_tokens: int) -> dict:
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
        if size >= CACHE_MIN_CHARS:
            if system:
                body["system"] = [{"type": "text", "text": system, "cache_control": CACHE}]
            if len(turns) >= 3:  # the history before the newest turn stays the same next call
                stable = turns[-2]
                stable["content"] = [dict(b) for b in _blocks(stable["content"])]
                stable["content"][-1]["cache_control"] = CACHE
        return body

    async def list_models(self) -> list[str] | None:
        data = await self.get_json(f"{self.base_url}/models", self.headers())
        items = data.get("data")
        if not isinstance(items, list):
            return None
        return [m["id"] for m in items if isinstance(m, dict) and m.get("id")]

    async def stream(self, messages: list[Message], max_tokens: int = 1500) -> AsyncIterator[str]:
        url = f"{self.base_url}/messages"
        async for event in self._stream_sse(url, self.headers(), self.payload(messages, max_tokens)):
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
