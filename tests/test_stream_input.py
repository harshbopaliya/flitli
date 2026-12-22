"""Synthetic microphone, local HTTP and websocket doubles. No network."""
import asyncio
import json
import threading
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from unittest.mock import AsyncMock

import httpx
import pytest

from flitli import languages
from flitli.config import Config
from flitli.voice import indic, mic, talker, tts
from flitli.voice.audio import RATE, to_wav
from flitli.voice.ear import Ear
from flitli.voice.sarvam_stream import SarvamStreamSTT
from flitli.voice.stt import STTError
from flitli.voice.uplink import Uplink
from test_always_listen import run
from test_vad import mix, pcm, room, speech


@pytest.mark.parametrize("word", ["રોકો", "رکو۔", "থামুন", "நிறுத்து", "ఆపు", "ನಿಲ್ಲಿಸಿ", "ਰੁਕੋ"])
def test_interrupts_do_not_need_a_chat_roundtrip(word):
    from flitli.voice.session import is_stop
    from flitli.voice.stt import Transcript

    assert is_stop(word)
    assert not is_stop("do not " + word)
    agent = talker.SarvamTalker(None, None)
    result = asyncio.run(agent._transcribed(Transcript(word, "gu")))
    assert result.text == word and not result.calls


@pytest.mark.parametrize("text", ["yes, don't do it", "yes but wait", "હા, પણ રોકો", "हाँ लेकिन रुको"])
def test_qualified_answers_do_not_grant_permission(text):
    assert not languages.is_yes(text)


def test_transcript_is_timed_before_talker_response():
    from flitli.voice.stt import Transcript
    from flitli.voice import usage

    class Model:
        async def stream(self, messages, max_tokens):
            yield '{"say":"Yes","calls":[]}'

    async def ask():
        agent = talker.SarvamTalker(Model(), None, "gu")
        await agent.open()
        result = await agent._transcribed(Transcript("test", "gu"))
        assert 0 < result.transcript_at <= result.first_token_at

    try:
        asyncio.run(ask())
    finally:
        usage.reset()


def test_sarvam_reuses_recent_same_loop_model_connection():
    from flitli.voice.stt import Transcript
    from flitli.voice import usage

    class Model:
        def __init__(self):
            self.warms = 0

        async def warm(self):
            self.warms += 1

        async def stream(self, messages, max_tokens):
            yield '{"say":"Yes","calls":[]}'

    class STT:
        async def realtime(self, blocks, on_partial):
            await asyncio.sleep(0)  # let the connection warm while the audio is sent
            return Transcript("test", "gu")

    async def check():
        model = Model()
        agent = talker.SarvamTalker(model, STT(), "gu")
        await agent.open()
        blocks = SimpleNamespace(sent=RATE * 2)
        await agent.hear_stream(blocks)
        await agent.hear_stream(blocks)
        assert model.warms == 1

    try:
        asyncio.run(check())
    finally:
        usage.reset()


def test_foreground_shortcuts_skip_chat_but_never_execute_a_partial():
    from flitli.screen.reflex import match, phrase_files
    from flitli.voice.stt import Transcript

    files = phrase_files()
    assert {*languages.INDIAN, "en"} <= files.keys()
    for code in [*languages.INDIAN, "en"]:
        for action in ("zoom_in", "zoom_out", "maximize"):
            phrase = files[code]["actions"][action][0]
            assert match(phrase).action == action
    assert match("do not zoom in") is None
    assert match("ઝૂમ ઇન ન કરો") is None

    async def check():
        stt = SimpleNamespace(stream=AsyncMock(return_value=Transcript("ઝૂમ ઇન કરો", "gu")))
        agent = talker.SarvamTalker(None, stt, "gu")
        result = await agent.hear_foreground(bytes(1600))
        assert result.deferred and not result.calls and not result.reply
        assert not agent.history

    asyncio.run(check())


@pytest.mark.parametrize("code", [*languages.INDIAN, "en"])
def test_language_endpoints(code, monkeypatch):
    if code != "en":
        assert languages.normalize(languages.NATIVE_NAMES[code]) == code
    recognizer = SarvamStreamSTT("test", code, mode="translate")
    query = parse_qs(urlsplit(recognizer.realtime_url()).query)
    assert query["language_code"] == [code + "-IN"]
    assert query["mode"] == ["translate"]
    monkeypatch.setenv("FLITLI_INDIC_PORT", "8766")
    assert tts.can_say(code, Config())
    audio = to_wav(bytes(4800), 24000)

    def reply(request):
        assert str(request.url) == "http://127.0.0.1:8766/speech"
        assert json.loads(request.content) == dict(language=code, speaker=indic.SPEAKERS[code], text="test")
        return httpx.Response(200, content=audio)

    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        assert indic.speak("test", code, client) == audio


def test_stream_endpoints(monkeypatch):
    monkeypatch.delenv("FLITLI_SILENCE_MS", raising=False)
    assert mic.turn_silence(Config(speed="fast", stream_input=True)) == .7
    monkeypatch.setenv("FLITLI_SILENCE_MS", "1250")
    assert mic.turn_silence(Config(stream_input=True)) == 1.25


def test_ear_preserves_preroll_and_uploads_once():
    chunks = []
    ear = Ear(stream_factory=lambda: SimpleNamespace(push=chunks.append))
    audio = pcm(mix((0, room(6, -62, 1)), (2.0, speech(1.5, -20, 2))))
    [(_, task)] = run(ear, audio)
    assert len(chunks) > 10
    assert ear.completed and b"".join(chunks) == task


@pytest.mark.parametrize("cancel", [True, False])
def test_uplink_sends_before_commit(cancel):
    arrived = threading.Event()
    committed = []

    async def read(blocks):
        async for block in blocks:
            assert block == b"voice"
            arrived.set()
        committed.append(True)
        return "ok"

    link = Uplink(lambda blocks: asyncio.run(read(blocks)))
    link.push(b"voice")
    assert arrived.wait(5) and not committed
    if cancel:
        link.cancel()
        with pytest.raises(STTError):
            link.finish()
        assert not committed
    else:
        assert link.finish() == "ok" and committed


@pytest.mark.parametrize("vendor", ["gemini", "openai"])
def test_live_stream_commits_after_last_block(monkeypatch, vendor):
    sent = []
    monkeypatch.setattr(talker, "drain", AsyncMock(return_value=False))

    async def send(data):
        sent.append(json.loads(data))

    async def blocks():
        yield bytes(1600)
        assert "activityEnd" not in str(sent) and "commit" not in str(sent)
        yield bytes(1600)

    session = SimpleNamespace(_socket=lambda: SimpleNamespace(send=send), seconds=0,
                              expired=False, _collect=AsyncMock(return_value="ok"))
    cls = talker.GeminiLiveTalker if vendor == "gemini" else talker.OpenAIRealtimeTalker
    assert asyncio.run(cls.hear_stream(session, blocks())) == "ok"
    assert session.seconds == pytest.approx(.1, abs=.001)
    if vendor == "gemini":
        assert "activityEnd" in sent[-1]["realtimeInput"]
    else:
        assert sent[-2]["type"] == "input_audio_buffer.commit"


def test_sarvam_final_does_not_wait_for_socket_close():
    class Socket:
        async def __aenter__(self):
            self.events = asyncio.Queue()
            self.release = asyncio.Event()
            return self

        async def __aexit__(self, *args):
            await self.release.wait()

        async def send(self, data):
            if isinstance(data, bytes):
                await self.events.put(dict(event="transcript.partial", text="open"))
            elif "speech_end" in data:
                await self.events.put(dict(event="transcript.final", text="do not open"))
            elif json.loads(data)["event"] == "end":
                await self.events.put(dict(event="session.end"))

        async def recv(self):
            return json.dumps(await self.events.get())

    async def check():
        socket = Socket()
        partials = []
        recognizer = SarvamStreamSTT("key", "gu", connect=lambda *_: socket)

        async def blocks():
            yield bytes(1600)
            await asyncio.sleep(0)
            assert partials == ["open"]

        result = await asyncio.wait_for(recognizer.realtime(blocks(), partials.append), 2)
        assert result.text == "do not open" and result.language == "gu"
        socket.release.set()
        await recognizer.wait_closed()

    asyncio.run(check())


@pytest.mark.parametrize("cancel", [True, False])
def test_handshake_timeout_only_replays_submitted_audio(monkeypatch, cancel):
    from flitli.voice.stt import SarvamSTT, Transcript

    async def blocks():
        yield b"ab"
        if cancel:
            raise STTError("cancelled")
        yield b"cd"

    stt = SarvamStreamSTT("test", "gu", mode="translate")
    monkeypatch.setattr(stt, "_realtime", AsyncMock(side_effect=TimeoutError))
    retry = AsyncMock(return_value=Transcript("yes", "gu"))
    monkeypatch.setattr(SarvamSTT, "transcribe", retry)
    if cancel:
        with pytest.raises(STTError):
            asyncio.run(stt.realtime(blocks()))
        retry.assert_not_awaited()
    else:
        assert asyncio.run(stt.realtime(blocks())).text == "yes"
        retry.assert_awaited_once_with(b"abcd")
