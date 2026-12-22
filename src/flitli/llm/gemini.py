"""Google Gemini through the Gemini API (streamGenerateContent, SSE)."""

from __future__ import annotations

from typing import AsyncIterator

import contextlib
import re

from .base import HTTPModel, Message, ModelError, b64, image_mime

# Gemini 2.5 thinking budgets in tokens for each level (2.5 Pro can't go below 128).
BUDGETS = {"low": 1024, "medium": 8192, "high": 24576}


def _generation(model: str) -> float:
    """2.5 from "gemini-2.5-flash", 3.5 from "gemini-3.5-flash"; 99 when unknown (a new alias)."""
    found = re.match(r"(?:models/)?gemini-(\d+(?:\.\d+)?)", model.lower())
    return float(found.group(1)) if found else 99.0


class Gemini(HTTPModel):
    def headers(self) -> dict[str, str]:
        return {"content-type": "application/json", "x-goog-api-key": self.require_key("GEMINI_API_KEY")}

    def reasoning_steps(self) -> list[dict]:
        """thinkingConfig for `self.reasoning`. Gemini 3 and later take a
        thinkingLevel ("minimal" is the least: Gemini 3.5 Flash thinks at
        "medium" when told nothing); Gemini 2.5 takes a token budget (0 = off,
        except 2.5 Pro, whose least is 128); older models don't think."""
        level, model = self.reasoning, self.model.lower()
        gen = _generation(model)
        if level == "default" or gen < 2.5 or "gemma" in model:
            return [{}]
        if gen < 3:
            if level == "off":
                return [{"thinkingBudget": 128 if "pro" in model else 0}, {}]
            return [{"thinkingBudget": BUDGETS[level]}, {}]
        if level == "off":
            return [{"thinkingLevel": "minimal"}, {"thinkingLevel": "low"}, {"thinkingBudget": 0}, {}]
        return [{"thinkingLevel": level}, {}]

    def apply_reasoning(self, body: dict, step: dict) -> dict:
        if step:
            body["generationConfig"]["thinkingConfig"] = dict(step)
        return body

    def payload(self, messages: list[Message], max_tokens: int, step: int | None = None) -> dict:
        system = "\n\n".join(m.content for m in messages if m.role == "system")
        contents = [
            {"role": "model" if m.role == "assistant" else "user",
             "parts": [{"inline_data": {"mime_type": image_mime(img), "data": b64(img)}} for img in m.images] + [{"text": m.content}]}
            for m in messages
            if m.role != "system"
        ]
        body: dict = {"contents": contents, "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0.2}}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        steps = self.reasoning_steps()
        return self.apply_reasoning(body, steps[self.reasoning_step() if step is None else step])

    async def list_models(self) -> list[str] | None:
        data = await self.get_json(f"{self.base_url}/models", self.headers())
        items = data.get("models")
        if not isinstance(items, list):
            return None
        out: list[str] = []
        for item in items:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            methods = item.get("supportedGenerationMethods")
            if isinstance(methods, list) and methods and "generateContent" not in methods:
                continue
            out.append(str(item["name"]).removeprefix("models/"))
        return out

    async def stream(self, messages: list[Message], max_tokens: int = 1500) -> AsyncIterator[str]:
        model = self.model.removeprefix("models/")
        url = f"{self.base_url}/models/{model}:streamGenerateContent?alt=sse"
        async with contextlib.aclosing(self._stream_reasoning(url, self.headers(), messages, max_tokens)) as events:
            async for event in events:
                if "error" in event:
                    raise ModelError(str(event["error"].get("message", event["error"])))
                for cand in event.get("candidates") or []:
                    for part in (cand.get("content") or {}).get("parts") or []:
                        if part.get("text") and not part.get("thought"):
                            yield part["text"]
                meta = event.get("usageMetadata")
                if meta:
                    self.usage.input_tokens = meta.get("promptTokenCount") or 0
                    self.usage.output_tokens = meta.get("candidatesTokenCount") or 0
                    self.usage.cached_tokens = meta.get("cachedContentTokenCount") or 0  # implicit caching
