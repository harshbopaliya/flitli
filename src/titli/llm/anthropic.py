"""Anthropic Claude through the Messages API (POST /messages, streamed)."""

from __future__ import annotations

from typing import AsyncIterator

from .base import HTTPModel, Message, ModelError, sse_events

API_VERSION = "2023-06-01"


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
            # The API wants user and assistant turns to alternate.
            if turns and turns[-1]["role"] == m.role:
                turns[-1]["content"] += "\n\n" + m.content
            else:
                turns.append({"role": m.role, "content": m.content})
        body = {"model": self.model, "messages": turns, "max_tokens": max_tokens, "stream": True}
        if system:
            body["system"] = system
        return body

    async def stream(self, messages: list[Message], max_tokens: int = 1500) -> AsyncIterator[str]:
        url = f"{self.base_url}/messages"
        async for event in sse_events(self.http(), url, self.headers(), self.payload(messages, max_tokens)):
            kind = event.get("type")
            if kind == "content_block_delta":
                delta = event.get("delta") or {}
                if delta.get("type") == "text_delta" and delta.get("text"):
                    yield delta["text"]
            elif kind == "message_start":
                usage = (event.get("message") or {}).get("usage") or {}
                self.usage.input_tokens = usage.get("input_tokens") or 0
            elif kind == "message_delta":
                self.usage.output_tokens = (event.get("usage") or {}).get("output_tokens") or 0
            elif kind == "error":
                raise ModelError(str((event.get("error") or {}).get("message", event)))
