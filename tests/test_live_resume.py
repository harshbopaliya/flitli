"""Gemini Live session management (#180), as Google's guide describes it:
context window compression keeps a long conversation within the context, and
a new connection given the latest resumable handle carries on the same
conversation instead of starting over. A refused handle opens a fresh one."""

from __future__ import annotations

import asyncio
import json

import pytest
from test_voice_layer import FakeSocket

from flitli.voice import gemini_live
from flitli.voice.gemini_live import GeminiLiveSession
from flitli.voice.talker import GeminiLiveTalker

PCM = b"\0\0" * 1600


def said(text):
    return {"serverContent": {"inputTranscription": {"text": text}}}


DONE = {"serverContent": {"turnComplete": True}}


def update(handle, resumable=True):
    return {"sessionResumptionUpdate": {"newHandle": handle, "resumable": resumable}}


def run(session, *steps):
    async def go():
        out = []
        for step in steps:
            out.append(await step(session))
        return out

    return asyncio.run(go())


def opened(notes=()):
    return lambda s: s.open(notes)


def hear(s):
    return s.hear(PCM)


def close(s):
    return s.close()


@pytest.mark.parametrize("kind", [GeminiLiveSession, GeminiLiveTalker])
def test_setup_asks_for_compression_and_resumption(kind):
    setup = kind("k", language="hi").setup()
    assert setup["contextWindowCompression"] == {"slidingWindow": {}}
    assert setup["sessionResumption"] == {}  # a new conversation: no handle yet
    assert setup["generationConfig"]["responseModalities"] == ["AUDIO"]


def test_the_latest_resumable_handle_is_kept_and_used_next_time():
    first = FakeSocket([{"setupComplete": {}}, said("chrome kholo"), update("h1"), update("h-busy", resumable=False),
                        update("h2"), DONE])
    talker = GeminiLiveTalker("k", language="hi", connect=lambda key: first)
    heard, _ = run(talker, opened(), hear, close)[1:]
    assert heard.text == "chrome kholo"
    second = FakeSocket([{"setupComplete": {}}])
    again = GeminiLiveTalker("k", language="hi", connect=lambda key: second)
    run(again, opened(["[progress] earlier"]), close)
    assert second.sent[0]["setup"]["sessionResumption"] == {"handle": "h2"}  # not the one sent while busy
    assert again.resumed
    assert len(second.sent) == 1  # a resumed conversation needs no notes again


def test_a_handle_is_only_for_the_same_kind_model_and_language():
    ws = FakeSocket([{"setupComplete": {}}, update("h1")])

    async def go():
        t = GeminiLiveTalker("k", language="hi", connect=lambda key: ws)
        await t.open()
        await gemini_live.drain(t._socket())  # reads the update
        await t.close()

    asyncio.run(go())
    other = FakeSocket([{"setupComplete": {}}])
    run(GeminiLiveTalker("k", language="ta", connect=lambda key: other), opened(), close)
    assert other.sent[0]["setup"]["sessionResumption"] == {}
    plain = FakeSocket([{"setupComplete": {}}])
    run(GeminiLiveSession("k", language="hi", connect=lambda key: plain), opened(), close)
    assert plain.sent[0]["setup"]["sessionResumption"] == {}


def test_an_old_handle_is_not_used(monkeypatch):
    t = GeminiLiveTalker("k", language="hi")
    t.keep_handle("old")
    monkeypatch.setattr(gemini_live, "RESUME_FOR_S", 0.0)
    ws = FakeSocket([{"setupComplete": {}}])
    run(GeminiLiveTalker("k", language="hi", connect=lambda key: ws), opened(), close)
    assert ws.sent[0]["setup"]["sessionResumption"] == {}


class Refuses:
    """A server that closes on a stale handle."""

    def __init__(self):
        self.sent = []

    async def send(self, raw):
        self.sent.append(json.loads(raw))

    async def recv(self):
        raise RuntimeError("received 1007 (invalid frame payload data) invalid session resumption handle")

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def test_a_refused_handle_opens_a_fresh_conversation_with_the_notes():
    GeminiLiveTalker("k", language="hi").keep_handle("stale")
    bad, good = Refuses(), FakeSocket([{"setupComplete": {}}])
    sockets = [bad, good]
    t = GeminiLiveTalker("k", language="hi", connect=lambda key: sockets.pop(0))
    run(t, opened(["[progress] earlier"]), close)
    assert bad.sent[0]["setup"]["sessionResumption"] == {"handle": "stale"}
    assert good.sent[0]["setup"]["sessionResumption"] == {}
    assert not t.resumed and good.sent[1]["clientContent"]["turns"][0]["parts"][0]["text"] == "[progress] earlier"
    assert gemini_live._handles == {}


def test_a_failure_without_a_handle_is_not_hidden():
    t = GeminiLiveTalker("k", language="hi", connect=lambda key: Refuses())
    with pytest.raises(RuntimeError, match="1007"):
        run(t, opened())


def test_go_away_anywhere_marks_the_session_for_renewal():
    ws = FakeSocket([{"setupComplete": {}}, {"goAway": {"timeLeft": "5s"}}, said("haan"), DONE])
    s = GeminiLiveSession("k", language="hi", connect=lambda key: ws)
    heard = run(s, opened(), hear)[1]
    assert heard.text == "haan" and s.expired
