"""The OpenAI Chat Completions format (POST /chat/completions, streamed).

Most providers speak it: OpenAI, DeepSeek, Mistral, Kimi (Moonshot), MiniMax,
Grok (xAI), Groq, Together, Fireworks, OpenRouter, Vercel AI Gateway, Amazon
Bedrock's OpenAI endpoint, and local servers such as Ollama and LM Studio."""

from __future__ import annotations

import hashlib
import re
from typing import AsyncIterator

from .base import HTTPModel, Message, ModelError, b64, origin


# OpenAI's reasoning models (the o-series and GPT-5 and later) reject a
# non-default temperature; older chat models such as gpt-4o accept it.
_REASONING_MODEL = re.compile(r"^(?:o[134](?:-|$)|gpt-(?:[5-9]|\d{2,})(?:\.|-|$))", re.IGNORECASE)


def _content(m: Message):
    if not m.images:
        return m.content
    return [{"type": "text", "text": m.content}] + [
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64(png)}"}} for png in m.images
    ]


class OpenAIChat(HTTPModel):
    key_env_hint = "the provider's API key variable"

    def headers(self) -> dict[str, str]:
        h = {"content-type": "application/json"}
        if self.api_key:
            h["authorization"] = f"Bearer {self.api_key}"
        return h

    def payload(self, messages: list[Message], max_tokens: int) -> dict:
        body = {
            "model": self.model,
            "messages": [{"role": m.role, "content": _content(m)} for m in messages],
            "max_tokens": max_tokens,
            "temperature": 0.2,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if self.vendor == "openai" and self.base_url.startswith("https://api.openai.com/"):
            # OpenAI's newer models reject max_tokens and ask for
            # max_completion_tokens instead, which older OpenAI chat models
            # accept too. The other services on this adapter may not know
            # the new name, so they keep max_tokens above.
            body["max_completion_tokens"] = body.pop("max_tokens")
            if _REASONING_MODEL.match(self.model):
                del body["temperature"]
            # OpenAI caches a repeated prompt start by itself (system prompt first,
            # byte-identical); the key sends calls with the same start to the same cache.
            system = "".join(m.content for m in messages if m.role == "system")
            if system:
                body["prompt_cache_key"] = "flitli-" + hashlib.sha256(system.encode("utf-8")).hexdigest()[:16]
        return body

    async def list_models(self) -> list[str] | None:
        if not self.base_url:
            return None
        if self.vendor == "bedrock":
            return None
        if self.vendor == "ollama":
            tags_url = origin(self.base_url) + "api/tags"
            try:
                data = await self.get_json(tags_url)
                models = [m["name"] for m in data.get("models") or [] if isinstance(m, dict) and m.get("name")]
                if models:
                    return models
            except ModelError:
                pass
        try:
            data = await self.get_json(f"{self.base_url}/models", self.headers())
        except ModelError as exc:
            if any(code in str(exc) for code in ("HTTP 404", "HTTP 405", "HTTP 501")):
                return None
            raise
        items = data.get("data")
        if isinstance(items, list):
            return [m["id"] for m in items if isinstance(m, dict) and m.get("id")]
        models = data.get("models")
        if isinstance(models, list):
            return [m["id"] for m in models if isinstance(m, dict) and m.get("id")]
        return None

    async def stream(self, messages: list[Message], max_tokens: int = 1500) -> AsyncIterator[str]:
        if not self.base_url:
            raise ModelError(f"no URL for {self.vendor}: set FLITLI_{self.vendor.upper()}_BASE_URL")
        url = f"{self.base_url}/chat/completions"
        async for event in self._stream_sse(url, self.headers(), self.payload(messages, max_tokens)):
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
