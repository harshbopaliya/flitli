"""Sarvam AI chat models (sarvam-105b, sarvam-105b-conversations), built for
Indian languages. Sarvam serves the Chat Completions format under /v1."""

from __future__ import annotations

from .base import Message
from .openai_chat import OpenAIChat


class Sarvam(OpenAIChat):
    def __post_init__(self) -> None:
        root = self.base_url.rstrip("/")
        self.base_url = root if root.endswith("/v1") else f"{root}/v1"

    def headers(self) -> dict[str, str]:
        key = self.require_key("SARVAM_API_KEY")
        return {"content-type": "application/json", "api-subscription-key": key, "authorization": f"Bearer {key}"}

    def payload(self, messages: list[Message], max_tokens: int) -> dict:
        body = super().payload(messages, max_tokens)
        body.pop("stream_options")
        body["reasoning_effort"] = None  # thinking off: short plans, faster first line
        return body
