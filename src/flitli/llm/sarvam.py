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

    async def list_models(self) -> list[str] | None:
        return None

    def reasoning_steps(self) -> list[dict]:
        if self.reasoning == "default":
            return [{}]
        if self.reasoning == "off":
            return [{"reasoning_effort": None}]  # null turns thinking off: short plans, faster first line
        return [{"reasoning_effort": self.reasoning}, {}]

    def payload(self, messages: list[Message], max_tokens: int, step: int | None = None) -> dict:
        body = super().payload(messages, max_tokens, step)
        body.pop("stream_options", None)
        return body
