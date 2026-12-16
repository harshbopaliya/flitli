"""The OpenAI Chat Completions format (POST /chat/completions, streamed).

Most providers speak it: OpenAI, DeepSeek, Mistral, Kimi (Moonshot), MiniMax,
Grok (xAI), Groq, Together, Fireworks, OpenRouter, Vercel AI Gateway, Amazon
Bedrock's OpenAI endpoint, and local servers such as Ollama and LM Studio."""

from __future__ import annotations

import hashlib
import os
import re
from typing import AsyncIterator

from .base import HTTPModel, Message, ModelError, b64, sse_events


def _content(m: Message):
    if not m.images:
        return m.content
    return [{"type": "text", "text": m.content}] + [
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64(png)}"}} for png in m.images
    ]


def is_reasoning(model: str) -> bool:
    """OpenAI's reasoning models (o-series, GPT-5 and later) take
    reasoning_effort and max_completion_tokens instead of temperature."""
    m = model.lower()
    return bool(re.match(r"(o\d|gpt-(\d+))", m)) and not re.match(r"gpt-(3|4)", m)


class OpenAIChat(HTTPModel):
    key_env_hint = "the provider's API key variable"

    def headers(self) -> dict[str, str]:
        h = {"content-type": "application/json"}
        if self.api_key:
            h["authorization"] = f"Bearer {self.api_key}"
        return h

    reasoning: str = ""  # OpenAI reasoning effort: none, low, medium, ...; "" = the model's default

    def payload(self, messages: list[Message], max_tokens: int) -> dict:
        body = {
            "model": self.model,
            "messages": [{"role": m.role, "content": _content(m)} for m in messages],
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if self.vendor == "openai" and is_reasoning(self.model):
            effort = self.reasoning or os.environ.get("FLITLI_OPENAI_REASONING", "low")
            body["reasoning_effort"] = effort
            # reasoning tokens count against the limit, so leave room for them
            body["max_completion_tokens"] = max_tokens + (0 if effort == "none" else 4000)
        else:
            body["max_tokens"] = max_tokens
            body["temperature"] = 0.2
        if self.vendor == "openai" and self.base_url.startswith("https://api.openai.com/"):
            # OpenAI caches a repeated prompt start by itself (system prompt first,
            # byte-identical); the key sends calls with the same start to the same cache.
            system = "".join(m.content for m in messages if m.role == "system")
            if system:
                body["prompt_cache_key"] = "flitli-" + hashlib.sha256(system.encode("utf-8")).hexdigest()[:16]
        return body

    async def stream(self, messages: list[Message], max_tokens: int = 1500) -> AsyncIterator[str]:
        if not self.base_url:
            raise ModelError(f"no URL for {self.vendor}: set FLITLI_{self.vendor.upper()}_BASE_URL")
        url = f"{self.base_url}/chat/completions"
        async for event in sse_events(self.http(), url, self.headers(), self.payload(messages, max_tokens)):
            if "error" in event:
                err = event["error"]
                raise ModelError(str(err.get("message", err)) if isinstance(err, dict) else str(err))
            for choice in event.get("choices") or []:
                text = (choice.get("delta") or {}).get("content")
                if text:
                    yield text
            usage = event.get("usage")
            if usage:
                self.usage.input_tokens = usage.get("prompt_tokens") or 0
                self.usage.output_tokens = usage.get("completion_tokens") or 0
                self.usage.cached_tokens = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
