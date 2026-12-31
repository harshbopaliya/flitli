"""Keep the model's connection open from one task to the next.

Every task runs on an event loop of its own, and an HTTP connection belongs to
the loop that opened it, so each task used to start with a new connection: DNS,
TCP, TLS and HTTP/2 set-up before the first word of the reply. On a phone's
hotspot that is often half a second to a second, every time. BUA Dive (an open
Rust desktop agent) keeps its provider sessions warm for the same reason.

Here one long-lived event loop on a background thread owns the connection. A
task's requests are sent through it, and the replies come back to the task's
own loop, so a task that starts right after another reuses the open
connection. While the session is in use, a small HEAD request every KEEP_S
seconds stops the server from closing the connection for being idle; after
IDLE_S without a request it is left to close by itself.

A connection left open while the computer sleeps is dead when it wakes, but
nothing says so: the next request is written into it and waits for an answer
that never comes, up to the two-minute read timeout. So the pool watches the
wall clock: when its keep-open timer, due every KEEP_S seconds, has not run for
SLEPT_S seconds more than that, the computer was asleep (or the process was
stopped), and the next request gets fresh connections instead.

Only `flitli live` turns it on (start()); one-off commands and tests use the
loop's own client as before. keep_warm = false (or FLITLI_KEEP_WARM=off) turns
it off.
"""

from __future__ import annotations

import asyncio
import atexit
import contextlib
import threading
import time
from typing import AsyncIterator

import httpx

KEEP_S = 25.0  # a small HEAD this often keeps an idle connection open
IDLE_S = 600.0  # no model request for this long: stop keeping it open
HEAD_TIMEOUT = httpx.Timeout(5.0)
START_TIMEOUT_S = 5.0
SLEPT_S = 30.0  # the keep-open timer this late: the computer slept, so its open connections are dead

_EVENT, _END, _ERROR = "event", "end", "error"


class Pool:
    """A background event loop with one keep-alive HTTP client."""

    def __init__(self, keep_s: float = KEEP_S, idle_s: float = IDLE_S, transport=None):
        self.keep_s, self.idle_s = keep_s, idle_s
        self._transport = transport  # tests: an httpx.MockTransport
        self.loop: asyncio.AbstractEventLoop | None = None
        self.client: httpx.AsyncClient | None = None
        self.origins: dict[str, None] = {}  # servers to keep a connection open to, in order
        self.last_used = 0.0
        self.pings = 0
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._keeper: asyncio.Task | None = None
        self.clock = time.time  # the wall clock, which runs on while the computer sleeps (tests replace it)
        self._ticked = self.clock()  # when the keep-open timer last ran, by the wall clock
        self.renewed = 0  # times the connections were dropped after a sleep
        self._busy = 0  # requests running now
        self._retired: list[httpx.AsyncClient] = []  # clients to close once no request runs

    @property
    def alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and self.loop is not None \
            and not self.loop.is_closed() and self.client is not None and not self.client.is_closed

    def start(self) -> "Pool":
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="flitli-warm", daemon=True)
            self._thread.start()
            self._ready.wait(START_TIMEOUT_S)
        return self

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self.client = self._new_client()
        self.loop = loop
        self._keeper = loop.create_task(self._keep_open())
        self._ready.set()
        try:
            loop.run_forever()
        finally:
            try:
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                for client in [self.client, *self._retired]:
                    with contextlib.suppress(Exception):
                        loop.run_until_complete(client.aclose())
                loop.run_until_complete(loop.shutdown_asyncgens())
            finally:
                loop.close()

    def _new_client(self) -> httpx.AsyncClient:
        from .base import HTTP2, LIMITS, USER_AGENT

        kwargs = {"transport": self._transport} if self._transport is not None else {"http2": HTTP2}
        return httpx.AsyncClient(headers={"user-agent": USER_AGENT}, limits=LIMITS, **kwargs)

    def slept(self) -> bool:
        """True when the keep-open timer is overdue by more than SLEPT_S: the
        computer was asleep since it last ran."""
        return self.clock() - self._ticked > self.keep_s + SLEPT_S

    def _renew_if_slept(self) -> None:
        """On the pool's loop: after a sleep, new requests get a new client, so
        fresh connections, and the old one is closed once nothing uses it."""
        now = self.clock()
        if now - self._ticked > self.keep_s + SLEPT_S:
            self._retired.append(self.client)
            self.client = self._new_client()
            self.renewed += 1
        self._ticked = now
        self._close_retired()

    def _close_retired(self) -> None:
        if self._busy or not self._retired:
            return
        old, self._retired = self._retired, []
        for client in old:
            self.loop.create_task(_quietly_close(client))

    @contextlib.asynccontextmanager
    async def _using(self):
        """Around a request on the pool's loop: fresh connections after a sleep,
        and old ones closed only when no request still runs on them."""
        if self.slept():
            self._renew_if_slept()
        self._busy += 1
        try:
            yield self.client
        finally:
            self._busy -= 1
            self._close_retired()

    def close(self) -> None:
        loop, thread = self.loop, self._thread
        if loop is not None and not loop.is_closed():
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(loop.stop)
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2)

    def used(self) -> None:
        self.last_used = time.monotonic()

    async def _keep_open(self) -> None:
        """While requests keep coming, touch each known server every keep_s."""
        while True:
            await asyncio.sleep(self.keep_s)
            self._renew_if_slept()  # woken from sleep: the pings below already open fresh connections
            if not self.origins or time.monotonic() - self.last_used > self.idle_s:
                continue
            for url in list(self.origins):
                with contextlib.suppress(Exception):
                    async with self._using() as client:
                        await client.head(url, timeout=HEAD_TIMEOUT)
                    self.pings += 1

    def submit(self, coro):
        """Run `coro` on the pool's loop: a concurrent.futures.Future."""
        return asyncio.run_coroutine_threadsafe(coro, self.loop)


async def _quietly_close(client: httpx.AsyncClient) -> None:
    with contextlib.suppress(Exception):
        await client.aclose()


_pool: Pool | None = None
_lock = threading.Lock()


def start(keep_s: float = KEEP_S, idle_s: float = IDLE_S, transport=None) -> Pool:
    """Start the shared pool (once). From now on model requests go through it."""
    global _pool
    with _lock:
        if _pool is None or not _pool.alive:
            _pool = Pool(keep_s, idle_s, transport).start()
            atexit.register(_pool.close)
        return _pool


def stop() -> None:
    """Close the shared pool; requests use their own loop's client again."""
    global _pool
    with _lock:
        pool, _pool = _pool, None
    if pool is not None:
        pool.close()


def active() -> bool:
    pool = _pool
    return pool is not None and pool.alive


def _require() -> Pool:
    pool = _pool
    if pool is None or not pool.alive:
        from .base import ModelError
        raise ModelError("network problem: the shared connection is closed. Check your internet connection.")
    return pool


async def prime(url: str) -> None:
    """Open a connection to `url`'s server now (a HEAD, no key sent) and keep it
    open while the session is in use. Never fails."""
    pool = _pool
    if pool is None or not pool.alive:
        return
    pool.origins.setdefault(url, None)
    pool.used()

    async def head() -> None:
        with contextlib.suppress(Exception):
            async with pool._using() as client:
                await client.head(url, timeout=HEAD_TIMEOUT)

    with contextlib.suppress(Exception):
        await asyncio.wrap_future(pool.submit(head()))


async def request(method: str, url: str, **kwargs) -> httpx.Response:
    """Send one request through the pool and return the whole response."""
    pool = _require()
    pool.used()

    async def call() -> httpx.Response:
        async with pool._using() as client:
            return await client.request(method, url, **kwargs)  # the body is read in full

    return await asyncio.wrap_future(pool.submit(call()))


async def sse(url: str, headers: dict, payload: dict) -> AsyncIterator[dict]:
    """base.sse_events through the pool: the events arrive on the caller's loop
    as they come. Closing or cancelling this generator stops the request."""
    from .base import ModelError, sse_events

    pool = _require()
    pool.used()
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()

    def put(kind: str, item) -> None:
        with contextlib.suppress(RuntimeError):  # the caller's loop already ended
            loop.call_soon_threadsafe(queue.put_nowait, (kind, item))

    async def produce() -> None:
        try:
            async with pool._using() as client, contextlib.aclosing(sse_events(client, url, headers, payload)) as events:
                async for event in events:
                    put(_EVENT, event)
            put(_END, None)
        except asyncio.CancelledError:
            put(_ERROR, ModelError("network problem: the connection was closed. Check your internet connection."))
            raise
        except BaseException as exc:  # handed to the caller, raised there
            put(_ERROR, exc)

    future = pool.submit(produce())
    try:
        while True:
            kind, item = await queue.get()
            if kind == _EVENT:
                yield item
            elif kind == _END:
                return
            else:
                raise item
    finally:
        future.cancel()  # a stopped reply stops its request too
        pool.used()
