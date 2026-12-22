"""Amazon Bedrock through its Converse API (#9): every model on Bedrock
(Claude, Llama, Mistral, Nova, gpt-oss...) with one request shape.

`bedrock:<model id>` signs in with a Bedrock API key (AWS_BEARER_TOKEN_BEDROCK)
when one is set, else with ordinary AWS credentials (see aws.py), signed with
Signature Version 4. The region comes from AWS_REGION and the AWS config
(FLITLI_BEDROCK_BASE_URL sets the whole endpoint). Replies stream through
ConverseStream, so the first words arrive as soon as the model writes them.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from typing import AsyncIterator
from urllib.parse import quote

import httpx

from . import aws
from .base import (ATTEMPTS, RETRY_STATUS, TIMEOUT, HTTPModel, Message, ModelError, b64, closing_reader,
                   error_message, image_mime, retry_delay)

FORMATS = {"image/png": "png", "image/jpeg": "jpeg", "image/gif": "gif", "image/webp": "webp"}
RETRY_EXCEPTIONS = ("throttlingException", "serviceUnavailableException", "internalServerException",
                    "modelStreamErrorException")


def endpoint(region: str) -> str:
    return f"https://bedrock-runtime.{region}.amazonaws.com"


def _content(m: Message) -> list[dict]:
    blocks: list[dict] = [{"image": {"format": FORMATS.get(image_mime(img), "png"), "source": {"bytes": b64(img)}}}
                          for img in m.images]
    if m.content or not blocks:
        blocks.append({"text": m.content or " "})
    return blocks


class Bedrock(HTTPModel):
    def __post_init__(self) -> None:
        url = (self.base_url or "").rstrip("/")
        if url.endswith("/openai/v1"):  # an endpoint set for the older OpenAI-style route
            url = url[: -len("/openai/v1")]
        self.region = aws.find_region()
        if not url:
            url = endpoint(self.region)
        else:
            host = url.split("//", 1)[-1].split("/", 1)[0]
            if host.startswith("bedrock-runtime.") and host.count(".") >= 3:
                self.region = host.split(".")[1]  # the region the endpoint names is the one to sign for
        self.base_url = url

    def _auth(self, method: str, url: str, body: bytes, headers: dict[str, str], service: str = "bedrock") -> dict[str, str]:
        if self.api_key:  # a Bedrock API key
            return {**headers, "authorization": f"Bearer {self.api_key}"}
        creds = aws.find_credentials()
        if creds is None:
            raise ModelError("no AWS credentials for bedrock: set AWS_BEARER_TOKEN_BEDROCK (a Bedrock API key), "
                             "or AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY, or sign in with `aws configure`")
        return aws.sign(method, url, headers, body, creds, self.region, service)

    def reasoning_steps(self) -> list[dict]:
        """Thinking for Claude models, the way the Anthropic adapter sets it;
        other models get nothing (they don't think unless asked)."""
        if "anthropic." not in self.model.lower() or self.reasoning == "default":
            return [{}]
        from .anthropic import Anthropic

        steps = Anthropic(model=self.model.split("anthropic.", 1)[1], api_key=None, base_url="",
                          reasoning=self.reasoning).reasoning_steps()
        return [{"additionalModelRequestFields": s} if s else {} for s in steps]

    def payload(self, messages: list[Message], max_tokens: int, step: int | None = None) -> dict:
        system = "\n\n".join(m.content for m in messages if m.role == "system")
        turns: list[dict] = []
        for m in messages:
            if m.role == "system":
                continue
            if turns and turns[-1]["role"] == m.role:  # Converse wants user and assistant to alternate
                turns[-1]["content"] += _content(m)
            else:
                turns.append({"role": m.role, "content": _content(m)})
        body: dict = {"messages": turns, "inferenceConfig": {"maxTokens": max_tokens, "temperature": 0.2}}
        if system:
            body["system"] = [{"text": system}]
        steps = self.reasoning_steps()
        return self.apply_reasoning(body, steps[self.reasoning_step() if step is None else step])

    async def list_models(self) -> list[str] | None:
        """Text models this account can call in its region (ListFoundationModels)."""
        url = self.base_url.replace("bedrock-runtime.", "bedrock.", 1) + "/foundation-models?byOutputModality=TEXT"
        data = await self.get_json(url, self._auth("GET", url, b"", {}))
        items = data.get("modelSummaries")
        if not isinstance(items, list):
            return None
        return [m["modelId"] for m in items if isinstance(m, dict) and m.get("modelId")]

    async def _events(self, payload: dict) -> AsyncIterator[dict]:
        """ConverseStream's events, retried on throttling and server errors
        only before the first event arrived (a reply is never sent twice)."""
        url = f"{self.base_url}/model/{quote(self.model, safe='')}/converse-stream"
        body = json.dumps(payload).encode("utf-8")
        for attempt in range(1, ATTEMPTS + 1):
            started = False
            retry: tuple[str, str | None] | None = None
            headers = self._auth("POST", url, body, {"content-type": "application/json",
                                                     "accept": "application/vnd.amazon.eventstream"})
            try:
                async with self.http().stream("POST", url, headers=headers, content=body, timeout=TIMEOUT) as resp:
                    if resp.status_code >= 400:
                        message = error_message(resp.status_code, await resp.aread())
                        if resp.status_code not in RETRY_STATUS or attempt == ATTEMPTS:
                            raise ModelError(message)
                        retry = (message, resp.headers.get("retry-after"))
                    else:
                        stream = aws.EventStream()
                        async with closing_reader(resp.aiter_bytes()) as chunks:
                            async for chunk in chunks:
                                for event in stream.feed(chunk):
                                    if event["kind"] != "event":
                                        message = str(event["body"].get("message") or event["type"])
                                        if started or event["type"] not in RETRY_EXCEPTIONS or attempt == ATTEMPTS:
                                            raise ModelError(f"{event['type']}: {message}")
                                        retry = (message, None)
                                        break
                                    started = True
                                    yield event
                                if retry:
                                    break
                        if not retry:
                            return
            except httpx.TransportError as exc:
                if started or attempt == ATTEMPTS:
                    raise ModelError(f"network problem: {type(exc).__name__}. Check your internet connection.") from None
            except aws.EventStreamError as exc:
                raise ModelError(f"bedrock sent a broken reply: {exc}") from None
            await asyncio.sleep(retry_delay(attempt, retry[1] if retry else None))

    async def stream(self, messages: list[Message], max_tokens: int = 1500) -> AsyncIterator[str]:
        from .base import _accepted_step, rejects_reasoning

        steps, index = self.reasoning_steps(), self.reasoning_step()
        while True:
            started = False
            try:
                async with contextlib.aclosing(self._events(self.payload(messages, max_tokens, index))) as events:
                    async for event in events:
                        started = True
                        body = event["body"]
                        if event["type"] == "contentBlockDelta":
                            text = (body.get("delta") or {}).get("text")
                            if text:
                                yield text
                        elif event["type"] == "metadata":
                            usage = body.get("usage") or {}
                            read = usage.get("cacheReadInputTokens") or 0
                            self.usage.input_tokens = (usage.get("inputTokens") or 0) + read + (usage.get("cacheWriteInputTokens") or 0)
                            self.usage.output_tokens = usage.get("outputTokens") or 0
                            self.usage.cached_tokens = read
                _accepted_step[self._reasoning_key()] = index
                return
            except ModelError as exc:
                if started or index >= len(steps) - 1 or not rejects_reasoning(str(exc), steps[index]):
                    raise
                index += 1
