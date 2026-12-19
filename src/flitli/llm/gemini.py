"""Google Gemini through the Gemini API (streamGenerateContent, SSE)."""

from __future__ import annotations

from typing import AsyncIterator

from .base import HTTPModel, Message, ModelError, b64, image_mime


class Gemini(HTTPModel):
    def headers(self) -> dict[str, str]:
        return {"content-type": "application/json", "x-goog-api-key": self.require_key("GEMINI_API_KEY")}

    def payload(self, messages: list[Message], max_tokens: int) -> dict:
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
        return body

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
        async for event in self._stream_sse(url, self.headers(), self.payload(messages, max_tokens)):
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
