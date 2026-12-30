"""What every model adapter shares: messages, the streaming interface, errors."""

from __future__ import annotations

import asyncio
import contextlib
import difflib
import importlib.util
import json
import os
import re
import weakref
from dataclasses import dataclass, field
from typing import AsyncIterator, Callable, Protocol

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
    images: list[bytes] = field(default_factory=list)  # JPEG or PNG screenshots, for models that can see


def image_mime(data: bytes) -> str:
    """The media type of an encoded picture, read from its first bytes, so
    each adapter labels JPEG and PNG screenshots correctly."""
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    return "image/png"


# A system prompt may hold this line between its fixed start and what changes
# from task to task. Providers reuse a repeated prompt start from cache, so the
# part before it is sent (and cached) on its own.
CONTEXT_MARK = "\n\n# This task\n"


def split_system(system: str) -> tuple[str, str]:
    """(fixed start, the rest from CONTEXT_MARK on); the rest is "" when there is no mark."""
    i = system.find(CONTEXT_MARK)
    return (system, "") if i < 0 else (system[:i], system[i:])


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
            async with contextlib.aclosing(_sse_once(client, url, headers, payload)) as events:
                async for event in events:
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
        # Some compatible gateways ignore stream=true and return a single
        # chat completion. Accept it without submitting a second request.
        if resp.headers.get("content-type", "").split(";")[0].strip() == "application/json":
            raw = await resp.aread()
            if not raw.lstrip().startswith(b"data:"):
                try:
                    event = json.loads(raw)
                except ValueError:
                    raise ModelError("Invalid JSON response from model") from None
                if not isinstance(event, dict):
                    raise ModelError("Expected a model response object")
                yield event
                return
        async with closing_reader(resp.aiter_lines()) as lines:
            async for line in lines:
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if not data:
                    continue
                if data == "[DONE]":
                    await _drain(lines)  # so the connection can be used again
                    return
                try:
                    event = json.loads(data)
                except ValueError:
                    continue
                if isinstance(event, dict):
                    yield event


SLOW_S = 6.0  # no word of the reply after this long: tell the person the model is slow, not stuck


async def noticing_slow(stream: AsyncIterator[str], notice: Callable[[float], None],
                        after: float | None = None) -> AsyncIterator[str]:
    """`stream`'s chunks, unchanged. When the first has not come after `after`
    seconds, notice(after) is called once, so the person sees the model is
    slow to answer and Flitli is not stuck (idea from BUA Dive). `after`
    defaults to SLOW_S."""
    after = SLOW_S if after is None else after
    def tell() -> None:
        try:
            notice(after)
        except Exception:  # only a notice
            pass

    timer = asyncio.get_running_loop().call_later(after, tell)
    try:
        async with contextlib.aclosing(stream) as chunks:
            async for chunk in chunks:
                timer.cancel()
                yield chunk
    finally:
        timer.cancel()


DRAIN_S = 1.0  # after [DONE], wait at most this long for the end of the body


async def _drain(lines) -> None:
    """Read what is left of a reply's body after [DONE] (normally nothing but
    its end). A body left unread closes its connection, and the next request
    then opens a new one: DNS, TCP and TLS again. A server that keeps sending
    is left alone after DRAIN_S."""
    async def rest() -> None:
        async for _ in lines:
            pass

    with contextlib.suppress(Exception):
        await asyncio.wait_for(rest(), DRAIN_S)


@contextlib.asynccontextmanager
async def closing_reader(reader):
    """Close an httpx body reader (aiter_lines, aiter_bytes) when done with it,
    also when the reply is stopped early.

    httpx's readers wrap one another and closing the outer one only leaves the
    next for the garbage collector, which closes it in a new task, one layer at
    a time. If the event loop ends first: "coroutine method 'aclose' of
    'Response.aiter_bytes' was never awaited". So let those tasks run now."""
    try:
        yield reader
    finally:
        await reader.aclose()
        for _ in range(READER_LAYERS):
            await asyncio.sleep(0)


READER_LAYERS = 24  # loop passes, two per layer: more than httpx and httpcore stack up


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


async def close_shared_client() -> None:
    """Release the connection pool before its owning event loop shuts down."""
    client = _clients.pop(asyncio.get_running_loop(), None)
    if client is not None:
        try:
            await client.aclose()
        except (RuntimeError, httpx.TransportError):
            pass  # the remote already disconnected during shutdown


async def with_client_cleanup(work):
    """Run work on a short-lived loop, releasing only that loop's own HTTP pool."""
    try:
        return await work
    finally:
        await close_shared_client()


def origin(url: str) -> str:
    """"https://api.x.ai/v1" -> "https://api.x.ai/"."""
    parts = httpx.URL(url)
    return f"{parts.scheme}://{parts.netloc.decode('ascii')}/"


# How much the model may think before it answers: HTTPModel.reasoning, set from
# config `reasoning` (config.REASONING_LEVELS). "off": as little as the model
# allows (the default: thinking makes every step wait seconds before the first
# word and is billed as output); "low", "medium", "high": that much; "default":
# send nothing and let the provider decide.

# Words that show a 400 is about the thinking fields we added, not the prompt.
_REASONING_WORDS = ("reasoning", "thinking", "think", "effort", "budget", "chat_template", "output_config",
                    "between_tools", "minimal")
# (adapter, vendor, URL, model, level) -> the reasoning step the server accepted
_accepted_step: dict[tuple, int] = {}


def reset_reasoning_cache() -> None:
    """Forget which reasoning step each model accepted (for tests)."""
    _accepted_step.clear()


def rejects_reasoning(error: str, step: dict) -> bool:
    """True when `error` is a refused request (HTTP 400/422) that names the
    thinking fields of `step`, so the next, plainer step is worth a try."""
    if not step or not error.startswith(("HTTP 400", "HTTP 422")):
        return False
    low = error.lower()
    return any(word in low for word in _REASONING_WORDS) or any(key.lower() in low for key in step)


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
    reasoning: str = "off"  # one of config.REASONING_LEVELS
    prompt_cache: bool = True  # ask the provider to reuse the repeated start of the prompt (config prompt_cache)
    fast_mode: bool = False  # OpenAI's Fast mode (service_tier "fast"): quicker, about twice the price (config fast_mode)

    def __post_init__(self) -> None:
        """Hook for adapters that adjust their URL or model after creation."""

    @property
    def name(self) -> str:
        return f"{self.vendor}:{self.model}"

    def http(self) -> httpx.AsyncClient:
        """The client given at creation (tests), else the running loop's shared one."""
        return self.client if self.client is not None else shared_client()

    def pooled(self) -> bool:
        """True when requests go through the connection kept open between
        tasks (warm.py, flitli live); a client given at creation wins."""
        from . import warm

        return self.client is None and warm.active()

    async def warm(self) -> None:
        """Open the connection to the provider ahead of the first real call, so
        that call skips DNS and the TLS handshake. Sends no key; never fails.
        With the kept-open connection (warm.py) it stays open for later tasks."""
        if not self.base_url:
            return
        if self.pooled():
            from . import warm

            await warm.prime(origin(self.base_url))
            return
        try:
            await self.http().head(origin(self.base_url), timeout=WARM_TIMEOUT)
        except Exception:
            pass

    def require_key(self, env_hint: str) -> str:
        if not self.api_key:
            raise ModelError(f"no API key for {self.vendor} (set {env_hint})")
        return self.api_key

    async def get_json(self, url: str, headers: dict[str, str] | None = None) -> dict:
        """GET JSON from `url`, scrubbing any error text before raising ModelError."""
        try:
            if self.pooled():
                from . import warm

                resp = await warm.request("GET", url, headers=headers or {}, timeout=TIMEOUT)
            else:
                resp = await self.http().get(url, headers=headers or {}, timeout=TIMEOUT)
        except httpx.TransportError as exc:
            raise ModelError(f"network problem: {type(exc).__name__}. Check your internet connection.") from None
        if resp.status_code >= 400:
            raise ModelError(error_message(resp.status_code, resp.content))
        try:
            data = resp.json()
        except ValueError:
            raise ModelError("provider returned invalid JSON") from None
        return data if isinstance(data, dict) else {}

    async def list_models(self) -> list[str] | None:
        """Model IDs the configured key can access, or None when listing is unsupported."""
        return None

    # ------------------------------------------------------------ reasoning
    def reasoning_steps(self) -> list[dict]:
        """The fields that set thinking for `self.reasoning`, best first. When
        a server refuses one (HTTP 400 naming it), the next is tried; the last
        is always {} (send nothing). Adapters override this."""
        return [{}]

    def reasoning_step(self) -> int:
        """Index of the step to send: the one this model accepted before, else the first."""
        return min(_accepted_step.get(self._reasoning_key(), 0), len(self.reasoning_steps()) - 1)

    def _reasoning_key(self) -> tuple:
        return (type(self).__name__, self.vendor, self.base_url, self.model, self.reasoning)

    def apply_reasoning(self, body: dict, step: dict) -> dict:
        """Put a reasoning step's fields into a request body (top level by default)."""
        body.update(step)
        return body

    async def _stream_reasoning(self, url: str, headers: dict[str, str], messages: list["Message"],
                                max_tokens: int) -> AsyncIterator[dict]:
        """Stream like _stream_sse, sending the reasoning step this model
        accepts: a refused step falls back to the next one before anything was
        said, and the step that worked is remembered for the next calls."""
        steps = self.reasoning_steps()
        index = self.reasoning_step()
        while True:
            started = False
            try:
                async with contextlib.aclosing(
                        self._stream_sse(url, headers, self.payload(messages, max_tokens, index))) as events:  # type: ignore[attr-defined]
                    async for event in events:
                        started = True
                        yield event
                _accepted_step[self._reasoning_key()] = index
                return
            except ModelError as exc:
                if started or index >= len(steps) - 1 or not rejects_reasoning(str(exc), steps[index]):
                    raise
                index += 1

    async def _stream_sse(self, url: str, headers: dict[str, str], payload: dict) -> AsyncIterator[dict]:
        """Stream SSE events and enrich HTTP 403 errors with closest available models."""
        try:
            if self.pooled():
                from . import warm

                stream = warm.sse(url, headers, payload)
            else:
                stream = sse_events(self.http(), url, headers, payload)
            async with contextlib.aclosing(stream) as events:
                async for event in events:
                    yield event
        except ModelError as exc:
            if "HTTP 403" in str(exc):
                try:
                    available = await self.list_models()
                except Exception:
                    available = None
                if available:
                    picks = closest_model(self.model, available) or available[:3]
                    raise ModelError(f"{exc}. Try one of: {', '.join(picks)}") from None
            raise


def _model_tokens(name: str) -> list[str]:
    return [tok for tok in re.split(r"[-_./:\s]+", name.lower()) if tok]


def closest_model(requested: str, available: list[str], limit: int = 3) -> list[str]:
    """Return up to `limit` available models closest in name and family to `requested`."""
    req = requested.strip().lower()
    if not req or not available or limit < 1:
        return []
    req_tokens = _model_tokens(req)
    req_family = req_tokens[0] if req_tokens else ""
    req_set = set(req_tokens)
    candidates = list(dict.fromkeys(m for m in available if isinstance(m, str) and m.strip()))

    def score(cand: str) -> tuple[int, int, int, float]:
        low = cand.lower()
        cand_tokens = _model_tokens(low)
        cand_set = set(cand_tokens)
        same_family = int(bool(req_family and cand_tokens and cand_tokens[0] == req_family))
        prefix_match = int(low.startswith(req + "-") or low.startswith(req + ":") or req.startswith(low + "-"))
        shared_prefix_tokens = 0
        for a, b in zip(req_tokens, cand_tokens):
            if a == b:
                shared_prefix_tokens += 1
            else:
                break
        overlap = len(req_set & cand_set)
        ratio = difflib.SequenceMatcher(None, req, low).ratio()
        return (prefix_match, same_family, shared_prefix_tokens * 2 + overlap, ratio)

    non_exact = [c for c in candidates if c.lower() != req]
    pool = non_exact or candidates
    ranked = sorted(pool, key=score, reverse=True)
    return ranked[:limit]
