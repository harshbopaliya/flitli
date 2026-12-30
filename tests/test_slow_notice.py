"""A slow model is shown as slow, not stuck (idea from BUA Dive)."""

from __future__ import annotations

import asyncio
import json

from flitli.hands.agent import DoAgent, Hooks
from flitli.hands.filetree import FileTree
from flitli.llm import base
from flitli.llm.base import noticing_slow


async def _slow_stream(first_after: float, chunks=("a", "b")):
    await asyncio.sleep(first_after)
    for c in chunks:
        yield c


def _collect(stream, notice, after):
    async def run():
        return [c async for c in noticing_slow(stream, notice, after)]

    return asyncio.run(run())


def test_a_slow_first_word_is_noticed_once():
    told = []
    assert _collect(_slow_stream(0.3), told.append, 0.05) == ["a", "b"]
    assert told == [0.05]


def test_a_quick_reply_is_not():
    told = []
    assert _collect(_slow_stream(0.0), told.append, 0.2) == ["a", "b"]
    assert told == []


def test_a_broken_notice_never_breaks_the_reply():
    def broken(_):
        raise RuntimeError("no window")

    assert _collect(_slow_stream(0.2), broken, 0.05) == ["a", "b"]


def test_a_reply_stopped_early_cancels_the_notice():
    told = []

    async def run():
        async for _ in noticing_slow(_slow_stream(0.0, ("a", "b", "c")), told.append, 0.1):
            break
        await asyncio.sleep(0.2)

    asyncio.run(run())
    assert told == []


class Slow:
    def __init__(self, reply, wait):
        self.reply, self.wait = reply, wait

    async def stream(self, messages, max_tokens=8000):
        await asyncio.sleep(self.wait)
        yield self.reply


def test_the_doer_tells_the_person(tmp_path, monkeypatch):
    monkeypatch.setattr(base, "SLOW_S", 0.05)
    told = []
    hooks = Hooks(confirm=lambda q: True, say=lambda s: None, slow=told.append)
    agent = DoAgent(Slow('done "ok"', 0.3), hooks, str(tmp_path / "data"), language="en", cwd=str(tmp_path),
                    tree=FileTree(tmp_path / "data", roots=[tmp_path]))
    out = asyncio.run(agent.run("say ok"))
    assert out.done and told == [0.05]


def test_the_screen_agent_tells_the_person(monkeypatch):
    from test_screen import FakeControl, shot

    from flitli.screen import ScreenAgent
    from flitli.screen.agent import ScreenHooks

    monkeypatch.setattr(base, "SLOW_S", 0.05)
    told = []
    a = ScreenAgent(Slow(json.dumps({"action": "done", "summary": "ok"}), 0.3), shot, FakeControl(),
                    ScreenHooks(slow=told.append), settle_s=0)
    assert a.run("look") == "ok"
    assert told == [0.05]


def test_live_shows_it_as_thinking(tmp_path):
    from flitli.config import load
    from flitli.live import Live

    events = []
    lv = Live(load(None, provider="fake", stt="fake:"), events.append, speak=False, cwd=str(tmp_path), screen=False)
    lv._slow(6.0)
    assert events[-1][:2] == ("state", "thinking") and "6 s" in events[-1][2]
