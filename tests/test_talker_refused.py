"""Gemini Live's native-audio models answer in audio only (#157): flitli asks
for audio and reads the words from its transcript, and a live talker whose
server refuses the session switches to the Sarvam talker once instead of
failing every turn. Offline: fake sockets and fake talkers."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from test_lanes import FakeTalker, WaitFirst, laned
from test_live_session import first_words
from test_voice_layer import FakeSocket

from flitli.lanes import Call
from flitli.voice.gemini_live import GeminiLiveSession, reply_text
from flitli.voice.session import Heard, refused
from flitli.voice.talker import GeminiLiveTalker

REFUSAL = ("received 1007 (invalid frame payload data) The requested combination of response modalities "
           "is not supported by the model. models/gemini-4-live accepts the fol; then sent 1007")


class Closed(Exception):
    """Like websockets' ConnectionClosedError: the server's close frame is in rcvd."""

    def __init__(self, code: int, text: str = REFUSAL):
        super().__init__(text)
        self.rcvd = SimpleNamespace(code=code, reason=text)


def test_the_live_setup_asks_for_audio_with_its_transcript():
    for setup in (GeminiLiveSession("k", language="hi").setup(), GeminiLiveTalker("k", language="hi").setup()):
        assert setup["generationConfig"]["responseModalities"] == ["AUDIO"]
        assert setup["outputAudioTranscription"] == {}
        assert setup["inputAudioTranscription"] == {"languageCodes": ["hi-IN"]}


def test_the_talkers_words_come_from_the_audio_transcript():
    audio = {"inlineData": {"mimeType": "audio/pcm;rate=24000", "data": "AAAA"}}
    ws = FakeSocket([
        {"setupComplete": {}},
        {"serverContent": {"inputTranscription": {"text": "chrome kholo", "languageCode": "hi-IN"}}},
        {"serverContent": {"modelTurn": {"parts": [audio]}, "outputTranscription": {"text": "Theek hai, "}}},
        {"serverContent": {"modelTurn": {"parts": [audio]}, "outputTranscription": {"text": "Chrome khol raha hoon."}}},
        {"toolCall": {"functionCalls": [{"id": "f1", "name": "do_task", "args": {"brief": "Open Chrome"}}]}},
    ])
    t = GeminiLiveTalker("key", language="hi", connect=lambda key: ws)

    async def go():
        await t.open()
        heard = await t.hear(b"\0\0" * 1600)
        await t.close()
        return heard

    heard = asyncio.run(go())
    assert heard.text == "chrome kholo" and heard.reply == "Theek hai, Chrome khol raha hoon."
    assert heard.calls == [Call("do_task", {"brief": "Open Chrome"}, "f1")]
    assert ws.sent[0]["setup"]["generationConfig"]["responseModalities"] == ["AUDIO"]


def test_reply_text_keeps_text_parts_and_drops_thoughts():
    content = {"modelTurn": {"parts": [{"text": "plan", "thought": True}, {"text": "Haan."}]}}
    assert reply_text(content) == ["Haan."]
    assert reply_text({"outputTranscription": {"text": "Ji."}}) == ["Ji."]


def test_a_refused_session_is_told_from_a_dropped_one():
    assert refused(Closed(1007))
    assert refused(Closed(1008, "policy"))
    assert refused(RuntimeError(REFUSAL))
    wrapped = RuntimeError("the task failed")
    wrapped.__cause__ = Closed(1007)
    assert refused(wrapped)
    assert not refused(Closed(1011, "internal error"))
    assert not refused(ConnectionResetError("connection reset by peer"))
    assert not refused(TimeoutError())


class RefusingTalker(FakeTalker):
    """Gemini Live with settings it won't take: it closes the session at once."""

    async def open(self, notes=()):
        raise Closed(1007)


def test_a_refused_live_talker_switches_to_sarvam_once_and_stays_there(tmp_path, monkeypatch):
    model = WaitFirst(replies=['write "a.txt" <<EOF\nx\nEOF', 'done "a.txt bana di"'])
    model.ready.set()
    live, events, made, spoken = laned(tmp_path, monkeypatch, model, [
        Heard("a.txt banao", "hi", reply="Theek hai.", calls=[Call("do_task", {"brief": "Create a.txt"}, "c1")]),
        Heard("", reply=""),
        Heard("kuch nahi", "hi", reply="Theek hai, bataiye."),
    ])
    lanes_made: list[str] = []
    make_plain = live.make_talker

    def make(lane=None):
        lanes_made.append(lane)
        if lane == "gemini-live":
            made.append(RefusingTalker([]))
            return made[-1]
        return make_plain(lane)

    live.make_talker = make
    live._lane = "gemini-live"
    live.work(pcm=first_words())
    assert lanes_made[:2] == ["gemini-live", "sarvam"]  # one try with Gemini Live, then Sarvam
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "x\n"  # the same spoken task was done
    assert ("session", "Switched to Sarvam: Gemini Live refused the session") in events
    assert not any(e[0] == "state" and e[1] == "error" for e in events)
    # the next task stays with Sarvam, even in a language Gemini Live would take
    assert live._lane_for("hi") is None and "gemini-live" in live._refused
    live.work(pcm=first_words())
    assert lanes_made.count("gemini-live") == 1
    live.stop()


def test_a_network_drop_is_not_taken_for_a_refusal(tmp_path, monkeypatch):
    model = WaitFirst(replies=['done "ok"'])
    model.ready.set()
    live, events, made, spoken = laned(tmp_path, monkeypatch, model, [])

    class Dropping(FakeTalker):
        async def open(self, notes=()):
            raise ConnectionResetError("connection reset by peer")

    live.make_talker = lambda lane=None: Dropping([])
    live._lane = "gemini-live"
    live.work(pcm=first_words())
    assert live._lane == "gemini-live" and not live._refused
    assert any(e[0] == "state" and e[1] == "error" for e in events)
    live.stop()


# ------------------------------------------------------------ a dropped connection (#163)
DROP = "sent 1011 (internal error) keepalive ping timeout; no close frame received"


def test_a_dropped_session_is_told_from_a_refused_one():
    from flitli.voice.session import dropped

    assert dropped(Closed(1011, DROP))
    assert dropped(RuntimeError(DROP))
    assert dropped(Closed(1006, "no close frame received or sent"))
    assert dropped(ConnectionResetError("connection reset by peer"))
    assert not dropped(Closed(1007))  # refused: a new session would fail the same way
    assert not dropped(ValueError("bad brief"))


class DroppingOnce(FakeTalker):
    """A live talker whose connection drops at the first thing it hears."""

    async def hear(self, pcm_, rate=16000):
        raise Closed(1011, DROP)


def test_a_dropped_session_is_reopened_and_the_task_is_done(tmp_path, monkeypatch):
    model = WaitFirst(replies=['write "a.txt" <<EOF\nx\nEOF', 'done "a.txt bana di"'])
    model.ready.set()
    live, events, made, spoken = laned(tmp_path, monkeypatch, model, [
        Heard("a.txt banao", "hi", reply="Theek hai.", calls=[Call("do_task", {"brief": "Create a.txt"}, "c1")]),
        Heard("", reply=""),
    ])
    make_plain = live.make_talker
    lanes_made: list[str] = []

    def make(lane=None):
        lanes_made.append(lane)
        if len(lanes_made) == 1:
            made.append(DroppingOnce([]))
            return made[-1]
        return make_plain(lane)

    live.make_talker = make
    live._lane = "gemini-live"
    live.work(pcm=first_words())
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "x\n"
    assert lanes_made == ["gemini-live", "gemini-live"]  # the same talker, a new session
    assert ("session", "Reconnected: the voice connection dropped") in events
    assert not any(e[0] == "state" and e[1] == "error" for e in events)
    assert made[0].closed  # the dead session was closed
    live.stop()


def test_a_drop_every_time_is_reported_after_one_retry(tmp_path, monkeypatch):
    model = WaitFirst(replies=['done "ok"'])
    model.ready.set()
    live, events, made, spoken = laned(tmp_path, monkeypatch, model, [])
    count: list[int] = []

    def make(lane=None):
        count.append(1)
        return DroppingOnce([])

    live.make_talker = make
    live._lane = "gemini-live"
    live.work(pcm=first_words())
    assert len(count) == 2
    assert any(e[0] == "state" and e[1] == "error" for e in events)
    live.stop()


def test_live_connections_never_time_out_a_slow_ping(monkeypatch):
    import sys
    import types

    from flitli.voice import gemini_live, openai_live, sarvam_stream

    seen = []
    client = types.ModuleType("websockets.asyncio.client")
    client.connect = lambda url, **kw: seen.append(kw) or "cm"
    package = types.ModuleType("websockets")
    sub = types.ModuleType("websockets.asyncio")
    package.asyncio, sub.client = sub, client
    for name, mod in (("websockets", package), ("websockets.asyncio", sub), ("websockets.asyncio.client", client)):
        monkeypatch.setitem(sys.modules, name, mod)
    gemini_live._connect("k")
    openai_live._connect("k", "wss://x")
    sarvam_stream._connect("wss://x", "k")
    assert len(seen) == 3
    assert all(kw["ping_timeout"] is None and kw["ping_interval"] for kw in seen)
