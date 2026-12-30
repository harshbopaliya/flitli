"""The OpenAI Chat Completions format (POST /chat/completions, streamed).

Most providers speak it: OpenAI, DeepSeek, Mistral, Kimi (Moonshot), MiniMax,
Grok (xAI), Groq, Together, Fireworks, OpenRouter, Vercel AI Gateway, Amazon
Bedrock's OpenAI endpoint, and local servers such as Ollama and LM Studio."""

from __future__ import annotations

import contextlib
import hashlib
import re
from typing import AsyncIterator

from .base import HTTPModel, Message, ModelError, Usage, b64, image_mime, origin, split_system

# What a server refused in a request (#80), so the next calls send what it takes:
# (vendor, base_url, model) -> {"tokens": "max_tokens" | "max_completion_tokens", "temperature": False}
_learned: dict[tuple, dict] = {}
TOKEN_FIELDS = ("max_tokens", "max_completion_tokens")


_REFUSED = ("unsupported", "not supported", "does not support", "unrecognized", "unknown",
            "not permitted", "extra inputs", "only the default")


def learn(key: tuple, error: str) -> bool:
    """Read a refused request (HTTP 400/422) and remember what to send instead:
    OpenAI's "Unsupported parameter: 'max_tokens' ... Use 'max_completion_tokens'
    instead", a server that knows only max_tokens, or a model that takes only
    its default temperature. True when something new was learned."""
    if not error.startswith(("HTTP 400", "HTTP 422")):
        return False
    low = error.lower()
    fix = _learned.setdefault(key, {})
    if "service_tier" in low and fix.get("service_tier", True):  # this model has no Fast mode: send without it
        fix["service_tier"] = False
        return True
    if not any(word in low for word in _REFUSED):
        return False  # a value too large, say: sending another name won't help
    if "stream_options" in low and fix.get("stream_options", True):
        fix["stream_options"] = False
        return True
    found = [(m.start(), name) for name in TOKEN_FIELDS for m in [re.search(rf"\b{name}\b", low)] if m]
    if found:
        if "tokens" in fix:  # already switched once: this server takes neither name
            return False
        refused = min(found)[1]  # the field the message names first is the refused one
        fix["tokens"] = TOKEN_FIELDS[1 - TOKEN_FIELDS.index(refused)]
        return True
    if "temperature" in low and fix.get("temperature", True):
        fix["temperature"] = False
        return True
    return False


def reset_learned() -> None:
    _learned.clear()


# OpenAI models that never think: they refuse a reasoning_effort field, so none is sent.
NO_REASONING_PREFIXES = ("gpt-3", "gpt-4", "chatgpt-4o", "o1-mini", "o1-preview")


def _content(m: Message):
    if not m.images:
        return m.content
    return [{"type": "text", "text": m.content}] + [
        {"type": "image_url", "image_url": {"url": f"data:{image_mime(img)};base64,{b64(img)}"}} for img in m.images
    ]


async def visible_content(chunks):
    """Exclude leading reasoning blocks, including tags split across events.

    Some local chat templates embed them in content instead of a separate
    delta field. Never send reasoning to a tool parser or a speech service.
    """
    pending = ""
    thinking = visible = False
    start, end = "<think>", "</think>"
    async for chunk in chunks:
        if visible:
            yield chunk
            continue
        pending += chunk
        while pending:
            if thinking:
                _, found, tail = pending.partition(end)
                if not found:
                    pending = pending[-(len(end) - 1):]
                    break
                pending, thinking = tail, False
                continue
            head = pending.lstrip()
            if head.startswith(start):
                pending, thinking = head[len(start):], True
                continue
            if start.startswith(head):
                break
            visible = True
            yield pending
            pending = ""
    if thinking:
        raise ModelError("Model ended inside a reasoning block. Choose a non-thinking model or disable thinking.")
    if pending:
        yield pending


class OpenAIChat(HTTPModel):
    key_env_hint = "the provider's API key variable"

    def headers(self) -> dict[str, str]:
        h = {"content-type": "application/json"}
        if self.api_key:
            h["authorization"] = f"Bearer {self.api_key}"
        return h

    def reasoning_steps(self) -> list[dict]:
        """How to turn thinking off (or set it) on this server, best first.
        Thinking off is what makes a reasoning model answer at once: GPT-6.1
        Terra, for one, thinks at "medium" before every step when told nothing."""
        level = self.reasoning
        if level == "default":
            return [{}]
        vendor, model = self.vendor, self.model.lower().rsplit("/", 1)[-1]
        if vendor in ("xai", "mistral"):
            # Grok 4 refuses the field and its reasoning can't be turned off; Mistral's
            # thinking models are separate model names. Pick a non-thinking model instead.
            return [{}]
        if vendor == "openrouter":  # OpenRouter's own field, mapped onto each model
            return [{"reasoning": {"effort": "none" if level == "off" else level}},
                    *([{"reasoning": {"effort": "minimal"}}] if level == "off" else []), {}]
        if vendor == "deepseek":  # DeepSeek thinks unless told not to
            if level == "off":
                return [{"thinking": {"type": "disabled"}}, {}]
            return [{"thinking": {"type": "enabled"}, "reasoning_effort": "low" if level == "low" else "high"}, {}]
        if vendor in ("openai", "azure") and (model.startswith(NO_REASONING_PREFIXES) or "chat-latest" in model):
            return [{}]
        if level != "off":
            return [{"reasoning_effort": level}, {}]
        if vendor in ("openai", "azure", "bedrock", "vercel"):
            # "none" on GPT-5.1 and later; "minimal" on GPT-5; "low" is the least on some (GPT-6.1 Sol, gpt-oss)
            return [{"reasoning_effort": "none"}, {"reasoning_effort": "minimal"}, {"reasoning_effort": "low"}, {}]
        if vendor in ("vllm", "local", "lmstudio"):
            # Qwen3 and similar on vLLM turn thinking off through the chat template
            return [{"reasoning_effort": "none", "chat_template_kwargs": {"enable_thinking": False}},
                    {"reasoning_effort": "none"}, {}]
        # Ollama ("none" turns thinking off, gpt-oss uses its lowest), Groq, Together, Fireworks, Kimi, MiniMax
        return [{"reasoning_effort": "none"}, {"reasoning_effort": "low"}, {}]

    def payload(self, messages: list[Message], max_tokens: int, step: int | None = None) -> dict:
        fix = _learned.get(self._learn_key(), {})
        # OpenAI's own API (and Azure's) name the limit max_completion_tokens; newer models
        # refuse max_tokens (#80). Other servers on this format know only max_tokens.
        tokens = fix.get("tokens") or ("max_completion_tokens" if self.vendor in ("openai", "azure") else "max_tokens")
        body = {
            "model": self.model,
            "messages": [{"role": m.role, "content": _content(m)} for m in messages],
            tokens: max_tokens,
            "temperature": 0.2,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if fix.get("temperature") is False:  # a model that only takes its default temperature
            del body["temperature"]
        if fix.get("stream_options") is False:
            del body["stream_options"]
        if self.prompt_cache and self.vendor == "openai" and self.base_url.startswith("https://api.openai.com/"):
            # OpenAI caches a repeated prompt start by itself (system prompt first,
            # byte-identical); the key sends calls with the same start to the same cache.
            system = split_system("".join(m.content for m in messages if m.role == "system"))[0]
            if system:
                body["prompt_cache_key"] = "flitli-" + hashlib.sha256(system.encode("utf-8")).hexdigest()[:16]
        if (self.fast_mode and self.vendor == "openai" and self.base_url.startswith("https://api.openai.com/")
                and fix.get("service_tier", True)):
            body["service_tier"] = "fast"  # OpenAI's Fast mode (formerly priority processing): billed at a higher rate
        steps = self.reasoning_steps()
        return self.apply_reasoning(body, steps[self.reasoning_step() if step is None else step])

    async def list_models(self) -> list[str] | None:
        if not self.base_url:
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

    def _learn_key(self) -> tuple:
        return (self.vendor, self.base_url, self.model)

    async def stream(self, messages: list[Message], max_tokens: int = 1500) -> AsyncIterator[str]:
        """The reply, streamed. A request field the server refuses (the token
        limit's name, a temperature) is fixed and the call sent again, before
        any word arrived, and remembered for the next calls (#80)."""
        tries = 4  # one fix each for token limit, temperature and usage reporting
        self.usage = Usage()
        for attempt in range(1, tries + 1):
            started = False
            try:
                async with contextlib.aclosing(self._stream_once(messages, max_tokens)) as raw:
                    async with contextlib.aclosing(visible_content(raw)) as texts:
                        async for text in texts:
                            started = True
                            yield text
                return
            except ModelError as exc:
                if started or attempt == tries or not learn(self._learn_key(), str(exc)):
                    raise

    async def _stream_once(self, messages: list[Message], max_tokens: int) -> AsyncIterator[str]:
        if not self.base_url:
            raise ModelError(f"no URL for {self.vendor}: set FLITLI_{self.vendor.upper()}_BASE_URL")
        url = f"{self.base_url}/chat/completions"
        async with contextlib.aclosing(self._stream_reasoning(url, self.headers(), messages, max_tokens)) as events:
            async for event in events:
                if "error" in event:
                    err = event["error"]
                    raise ModelError(str(err.get("message", err)) if isinstance(err, dict) else str(err))
                for choice in (event.get("choices") or [])[:1]:
                    text = (choice.get("delta") or choice.get("message") or {}).get("content")
                    if isinstance(text, list):
                        text = "".join(part["text"] for part in text if isinstance(part, dict)
                                       and part.get("type") in ("text", "output_text")
                                       and isinstance(part.get("text"), str))
                    if text and not isinstance(text, str):
                        raise ModelError("Unexpected chat completion content")
                    if text:
                        yield text
                usage = event.get("usage")
                if usage:
                    self.usage.input_tokens = usage.get("prompt_tokens") or 0
                    self.usage.output_tokens = usage.get("completion_tokens") or 0
                    self.usage.cached_tokens = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
