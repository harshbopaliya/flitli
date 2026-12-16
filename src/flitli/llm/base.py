"""What every model adapter shares: messages, the streaming interface, errors."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import re
import weakref
from dataclasses import dataclass, field
from typing import AsyncIterator, Protocol

import httpx

TIMEOUT = httpx.Timeout(connect=15.0, read=120.0, write=30.0, pool=15.0)
USER_AGENT = "flitli"
# Keep idle connections open between turns: a voice pause should not cost a new TLS handshake.
LIMITS = httpx.Limits(max_connections=20, max_keepalive_connections=10, keepalive_expiry=120.0)
WARM_TIMEOUT = httpx.Timeout(5.0)
HTTP2 = importlib.util.find_spec("h2") is not None  # only when the optional h2 package is there


@dataclass
class Message:
    role: str  # "system", "user" or "assistant"
    content: str
    images: list[bytes] = field(default_factory=list)  # PNG screenshots, for models that can see


def b64(data: bytes) -> str:
    import base64

    return base64.b64encode(data).decode("ascii")


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0  # input tokens served from the provider's prompt cache


class ModelError(RuntimeError):
    """A provider refused or failed a request. The text never holds a key."""


class ChatModel(Protocol):
    name: str
    usage: Usage

    def stream(self, messages: list[Message], max_tokens: int = 1500) -> AsyncIterator[str]: ...


_KEYISH = re.compile(r"(sk|key|token|bearer)[-_ ]?[A-Za-z0-9_\-]{12,}", re.I)


def scrub(text: str, limit: int = 300) -> str:
    """Provider error text, safe to show: no environment key values, no
    long key-shaped strings, at most `limit` characters."""
    for name, value in os.environ.items():
        if value and len(value) >= 12 and any(w in name for w in ("KEY", "TOKEN", "SECRET")):
            text = text.replace(value, "***")
    text = _KEYISH.sub("***", text)
    return " ".join(text.split())[:limit]


def error_message(status: int, body: bytes) -> str:
    try:
        data = json.loads(body)
        err = data.get("error", data) if isinstance(data, dict) else data
        if isinstance(err, dict):
            err = err.get("message") or err.get("detail") or err
        text = err if isinstance(err, str) else json.dumps(err)
    except ValueError:
        text = body.decode("utf-8", "replace")
    return f"HTTP {status}: {scrub(text)}"


# Busy or briefly broken servers: worth another try. 529 is Anthropic's "overloaded".
RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 529}
ATTEMPTS = 3


def retry_delay(attempt: int, retry_after: str | None) -> float:
    """Seconds to wait before retry `attempt` (1, 2, ...): the server's
    Retry-After when it is a small number, else 1, 2, 4 ... seconds.
    FLITLI_RETRY_SCALE=0 makes tests instant."""
    scale = float(os.environ.get("FLITLI_RETRY_SCALE", "1"))
    try:
        wait = float(retry_after) if retry_after else 2 ** (attempt - 1)
    except ValueError:
        wait = 2 ** (attempt - 1)
    return min(wait, 30.0) * scale


async def sse_events(client: httpx.AsyncClient, url: str, headers: dict, payload: dict) -> AsyncIterator[dict]:
    """POST `payload` and yield each JSON `data:` event of the server-sent
    event stream, until the stream ends or sends [DONE].

    Rate limits, overloads, server errors and dropped connections are retried
    up to ATTEMPTS times, but only before the first event arrived: a reply
    that already started is never sent twice."""
    for attempt in range(1, ATTEMPTS + 1):
        started = False
        try:
            async for event in _sse_once(client, url, headers, payload):
                started = True
                yield event
            return
        except _Retryable as exc:
            if attempt == ATTEMPTS:
                raise ModelError(exc.message) from None
            await asyncio.sleep(retry_delay(attempt, exc.retry_after))
        except httpx.TransportError as exc:
            if started or attempt == ATTEMPTS:
                raise ModelError(f"network problem: {type(exc).__name__}. Check your internet connection.") from None
            await asyncio.sleep(retry_delay(attempt, None))


class _Retryable(Exception):
    def __init__(self, message: str, retry_after: str | None):
        self.message, self.retry_after = message, retry_after


async def _sse_once(client: httpx.AsyncClient, url: str, headers: dict, payload: dict) -> AsyncIterator[dict]:
    async with client.stream("POST", url, headers=headers, json=payload, timeout=TIMEOUT) as resp:
        if resp.status_code >= 400:
            message = error_message(resp.status_code, await resp.aread())
            if resp.status_code in RETRY_STATUS:
                raise _Retryable(message, resp.headers.get("retry-after"))
            raise ModelError(message)
        async for line in resp.aiter_lines():
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if not data:
                continue
            if data == "[DONE]":
                return
            try:
                event = json.loads(data)
            except ValueError:
                continue
            if isinstance(event, dict):
                yield event


# One client per event loop, shared by every adapter: a connection belongs to
# the loop that opened it, and each loop (main agent, screen agent) reuses its own.
_clients: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient]" = weakref.WeakKeyDictionary()


def shared_client() -> httpx.AsyncClient:
    """The keep-alive HTTP client of the running event loop (made on first use)."""
    loop = asyncio.get_running_loop()
    client = _clients.get(loop)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(headers={"user-agent": USER_AGENT}, limits=LIMITS, http2=HTTP2)
        _clients[loop] = client
    return client


def origin(url: str) -> str:
    """"https://api.x.ai/v1" -> "https://api.x.ai/"."""
    parts = httpx.URL(url)
    return f"{parts.scheme}://{parts.netloc.decode('ascii')}/"


@dataclass
class HTTPModel:
    """Base for adapters: holds the model name, key, URL and an HTTP client
    (tests pass their own client with a mock transport)."""

    model: str
    api_key: str | None
    base_url: str
    vendor: str = ""
    client: httpx.AsyncClient | None = None
    usage: Usage = field(default_factory=Usage)

    def __post_init__(self) -> None:
        """Hook for adapters that adjust their URL or model after creation."""

    @property
    def name(self) -> str:
        return f"{self.vendor}:{self.model}"

    def http(self) -> httpx.AsyncClient:
        """The client given at creation (tests), else the running loop's shared one."""
        return self.client if self.client is not None else shared_client()

    async def warm(self) -> None:
        """Open the connection to the provider ahead of the first real call, so
        that call skips DNS and the TLS handshake. Sends no key; never fails."""
        if not self.base_url:
            return
        try:
            await self.http().head(origin(self.base_url), timeout=WARM_TIMEOUT)
        except Exception:
            pass

    def require_key(self, env_hint: str) -> str:
        if not self.api_key:
            raise ModelError(f"no API key for {self.vendor} (set {env_hint})")
        return self.api_key
