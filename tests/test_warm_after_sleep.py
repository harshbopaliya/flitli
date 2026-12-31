"""After the computer sleeps, the kept-open connection is dead: the next task
must open a fresh one instead of waiting on the dead one (llm/warm.py)."""

import asyncio
import threading
import time

import httpx
import pytest

from flitli.llm import base, warm
from flitli.llm.base import Message

from test_keep_warm import _model, _task, server  # noqa: F401  (server is a fixture)


class Clock:
    """A wall clock the test moves, as a sleep of the computer would."""

    def __init__(self):
        self.now = time.time()

    def __call__(self):
        return self.now


def _pool(keep_s=25.0) -> tuple[warm.Pool, Clock]:
    pool = warm.start(keep_s=keep_s)
    clock = Clock()
    pool.clock = clock
    pool._ticked = clock.now
    return pool, clock


def test_after_a_sleep_the_next_task_uses_a_fresh_connection(server):
    pool, clock = _pool()
    model = _model(server)
    assert _task(model) == "hello there"
    first = pool.client
    clock.now += 3600  # an hour asleep: the keep-open timer never ran
    assert pool.slept()
    assert _task(model) == "hello there"
    assert pool.renewed == 1 and pool.client is not first
    assert server.connections == 2  # a new connection, not the dead one
    assert _task(model) == "hello there"
    assert server.connections == 2 and pool.renewed == 1  # and that one is kept open again


def test_no_sleep_no_new_connection(server):
    pool, clock = _pool()
    model = _model(server)
    for _ in range(3):
        clock.now += 10  # tasks a few seconds apart, the timer on time
        assert _task(model) == "hello there"
    assert pool.renewed == 0 and server.connections == 1


def test_a_short_pause_is_not_a_sleep(server):
    pool, clock = _pool()
    clock.now += pool.keep_s + warm.SLEPT_S - 1
    assert not pool.slept()
    clock.now += 2
    assert pool.slept()


def test_the_old_client_is_closed_once_nothing_uses_it(server):
    pool, clock = _pool()
    model = _model(server)
    assert _task(model) == "hello there"
    old = pool.client
    clock.now += 3600
    assert _task(model) == "hello there"
    deadline = time.monotonic() + 2
    while not old.is_closed and time.monotonic() < deadline:
        time.sleep(0.01)
    assert old.is_closed and not pool.client.is_closed


def test_a_running_reply_is_not_cut_by_a_new_one_after_a_sleep():
    """A clock jump while one reply streams: the new request gets a new client,
    and the old one stays open until that reply ends."""
    release = threading.Event()

    async def slow_stream():
        yield b'data: {"choices": [{"delta": {"content": "a"}}]}\n\n'
        while not release.is_set():
            await asyncio.sleep(0.01)
        yield b'data: {"choices": [{"delta": {"content": "b"}}]}\n\ndata: [DONE]\n\n'

    def handler(request):
        if request.method == "HEAD":
            return httpx.Response(404)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=slow_stream())

    warm.stop()
    pool = warm.start(transport=httpx.MockTransport(handler))
    clock = Clock()
    pool.clock, pool._ticked = clock, clock.now
    from flitli.llm.openai_chat import OpenAIChat

    model = OpenAIChat("m", "key", "http://x/v1", vendor="openai")
    got: list[str] = []

    def long_task():
        got.append(_task(model))

    t = threading.Thread(target=long_task)
    t.start()
    deadline = time.monotonic() + 2
    while pool._busy == 0 and time.monotonic() < deadline:
        time.sleep(0.01)
    old = pool.client
    clock.now += 3600
    asyncio.run(base.with_client_cleanup(warm.request("HEAD", "http://x/")))
    assert pool.renewed == 1 and not old.is_closed  # the long reply still uses it
    release.set()
    t.join(5)
    assert got == ["ab"]
    deadline = time.monotonic() + 2
    while not old.is_closed and time.monotonic() < deadline:
        time.sleep(0.01)
    assert old.is_closed


def test_the_keep_open_timer_notices_a_sleep_by_itself():
    """When the computer wakes, the timer's own run renews the connections, so
    its pings open fresh ones before the first task after waking."""
    heads = []

    def handler(request):
        heads.append(request.method)
        return httpx.Response(404)

    warm.stop()
    pool = warm.start(keep_s=0.05, transport=httpx.MockTransport(handler))
    clock = Clock()
    pool.clock, pool._ticked = clock, clock.now
    asyncio.run(base.with_client_cleanup(warm.prime("http://x/")))
    clock.now += 3600
    deadline = time.monotonic() + 3
    while pool.renewed == 0 and time.monotonic() < deadline:
        clock.now += 0.01  # the wall clock runs on
        time.sleep(0.01)
    assert pool.renewed == 1
