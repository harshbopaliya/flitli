"""The voice layer (Sarvam or Gemini Live) only hears and speaks; the brain stays Claude."""

import asyncio
import base64
import json
import wave
import io

import pytest

from flitli.config import Config, ConfigError
from flitli.voice import gemini_live, tts
from flitli.voice.stt import make_stt


def _starts_turn(msg: dict) -> bool:
    """A message after which a real server answers: setup, spoken audio's start or
    end, a text turn that is complete, or tool results. Notes (turnComplete false)
    and audio chunks get no answer."""
    rt = msg.get("realtimeInput") or {}
    cc = msg.get("clientContent") or {}
    return ("setup" in msg or "toolResponse" in msg or "activityStart" in rt or "audioStreamEnd" in rt
            or bool(cc.get("turnComplete")))


def _ends_batch(reply: dict) -> bool:
    content = reply.get("serverContent") or {}
    return "setupComplete" in reply or "toolCall" in reply or bool(content.get("turnComplete"))


class FakeSocket:
    """Like a Gemini Live server: each answer is sent only after the request it
    answers (up to its turnComplete, toolCall or setupComplete), so a client that
    reads ahead finds nothing, as on a real connection. Unless `late` is given,
    `replies` are released batch by batch as turns start."""

    def __init__(self, replies):
        self.sent, self.pending = [], [json.dumps(r) for r in replies]
        self.replies = []  # what the server has sent and the client not read yet
        # OpenAI Realtime fakes (events with a "type") get every reply at once, as before
        self.gated = not any(isinstance(r, dict) and "type" in r for r in replies)
        if not self.gated:
            self.replies, self.pending = self.pending, []

    async def send(self, raw):
        msg = json.loads(raw)
        self.sent.append(msg)
        if self.gated and _starts_turn(msg):
            while self.pending:
                reply = self.pending.pop(0)
                self.replies.append(reply)
                if _ends_batch(json.loads(reply)):
                    break

    async def recv(self):
        if self.gated and not self.replies:
            raise TimeoutError("nothing sent by the server yet")
        return self.replies.pop(0)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def keys(monkeypatch, *names):
    for env in ("SARVAM_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "ANTHROPIC_API_KEY", "CLAUDE_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(env, raising=False)
    for env in names:
        monkeypatch.setenv(env, "x")


def test_voice_layer_pick(monkeypatch):
    keys(monkeypatch, "SARVAM_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_API_KEY")
    assert Config().voice() == "sarvam"
    assert Config().model_spec().startswith("anthropic:")  # Claude is the brain either way
    cfg = Config(voice_layer="gemini-live")
    assert cfg.stt_spec() == "gemini-live:gemini-transcribe-live-1"
    assert cfg.model_spec().startswith("anthropic:")
    keys(monkeypatch, "GEMINI_API_KEY")
    assert Config().voice() == "gemini-live"
    with pytest.raises(ConfigError):
        Config(voice_layer="robot").voice()


def test_gemini_live_transcribes(monkeypatch):
    keys(monkeypatch, "GEMINI_API_KEY")
    ws = FakeSocket([
        {"setupComplete": {}},
        {"serverContent": {"inputTranscription": {"text": "notepad kholo ", "languageCode": "hi-IN"}}},
        {"serverContent": {"inputTranscription": {"text": "aur likho"}}},
        {"serverContent": {"turnComplete": True}},
    ])
    stt = make_stt("gemini-live", Config(language="hi"))
    stt.connect = lambda key: ws
    heard = asyncio.run(stt.transcribe(b"\0\0" * 8000, 16000))
    assert (heard.text, heard.language) == ("notepad kholo aur likho", "hi")
    setup = ws.sent[0]["setup"]
    assert setup["model"] == "models/gemini-transcribe-live-1"
    assert setup["inputAudioTranscription"]["languageCodes"] == ["hi-IN"]
    assert ws.sent[1]["realtimeInput"]["audio"]["mimeType"] == "audio/pcm;rate=16000"
    assert ws.sent[-1] == {"realtimeInput": {"audioStreamEnd": True}}


def test_gemini_live_auto_language():
    assert gemini_live.GeminiLiveSTT("k").setup()["inputAudioTranscription"]["languageCodes"] == []


def test_gemini_live_speaks():
    pcm = b"\1\0" * 2400
    ws = FakeSocket([
        {"setupComplete": {}},
        {"serverContent": {"modelTurn": {"parts": [{"inlineData": {"data": base64.b64encode(pcm).decode()}}]}}},
        {"serverContent": {"turnComplete": True}},
    ])
    wav = asyncio.run(gemini_live.speak_async("ho gaya", "hi", "k", connect=lambda key: ws))
    with wave.open(io.BytesIO(wav)) as w:
        assert w.getframerate() == 24000 and w.readframes(9999) == pcm
    assert ws.sent[0]["setup"]["generationConfig"]["responseModalities"] == ["AUDIO"]
    assert "Hindi" in ws.sent[0]["setup"]["systemInstruction"]["parts"][0]["text"]
    assert ws.sent[1]["clientContent"]["turns"][0]["parts"][0]["text"] == "ho gaya"


def test_say_uses_the_chosen_layer(monkeypatch):
    keys(monkeypatch, "SARVAM_API_KEY", "GEMINI_API_KEY")
    used = []
    monkeypatch.setattr(tts, "play", lambda wav: used.append(wav))
    monkeypatch.setattr(tts, "synthesize", lambda *a: b"sarvam")
    monkeypatch.setattr(gemini_live, "speak", lambda *a: b"gemini")
    tts.say("hi", "hi", Config())
    tts.say("hi", "hi", Config(voice_layer="gemini-live"))
    assert used == [b"sarvam", b"gemini"]
    assert tts.can_say("ur", Config(voice_layer="gemini-live")) and not tts.can_say("ur", Config())


# ------------------------------------------------------------ OpenAI live
from flitli.voice import openai_live  # noqa: E402


def test_openai_live_is_the_third_voice_layer(monkeypatch):
    keys(monkeypatch, "OPENAI_API_KEY", "ANTHROPIC_API_KEY")
    cfg = Config()
    assert cfg.voice() == "openai-live" and cfg.stt_spec() == "openai-live:gpt-4o-transcribe"
    assert cfg.model_spec().startswith("anthropic:")  # the brain stays Claude
    keys(monkeypatch, "SARVAM_API_KEY", "OPENAI_API_KEY")
    assert Config().voice() == "sarvam"
    assert Config(voice_layer="openai-live").stt_spec() == "openai-live:gpt-4o-transcribe"


def test_openai_live_transcribes(monkeypatch):
    keys(monkeypatch, "OPENAI_API_KEY")
    ws = FakeSocket([
        {"type": "session.updated"},
        {"type": "conversation.item.input_audio_transcription.completed", "transcript": " notepad kholo "},
    ])
    urls = []
    stt = make_stt("openai-live", Config(language="hi"))
    stt.connect = lambda key, url: urls.append(url) or ws
    out = asyncio.run(stt.transcribe(b"\0\0" * 1600))
    assert out.text == "notepad kholo" and out.language == "hi"
    assert urls == ["wss://api.openai.com/v1/realtime?intent=transcription"]
    assert ws.sent[0]["session"]["audio"]["input"]["transcription"] == {"model": "gpt-4o-transcribe", "language": "hi"}
    assert ws.sent[1]["type"] == "input_audio_buffer.append" and ws.sent[-1]["type"] == "input_audio_buffer.commit"


def test_openai_live_speaks():
    pcm = b"\1\0" * 2400
    ws = FakeSocket([
        {"type": "session.updated"},
        {"type": "response.output_audio.delta", "delta": base64.b64encode(pcm).decode()},
        {"type": "response.done"},
    ])
    wav = asyncio.run(openai_live.speak_async("ho gaya", "hi", "k", connect=lambda key, url: ws))
    with wave.open(io.BytesIO(wav)) as w:
        assert w.getframerate() == 24000 and w.readframes(9999) == pcm
    assert "Hindi" in ws.sent[0]["session"]["instructions"]
    assert ws.sent[1]["item"]["content"][0]["text"] == "ho gaya" and ws.sent[2]["type"] == "response.create"


def test_openai_live_errors_are_plain():
    ws = FakeSocket([{"type": "error", "error": {"message": "bad key"}}])
    with pytest.raises(Exception, match="bad key"):
        asyncio.run(openai_live.speak_async("hi", "en", "k", connect=lambda key, url: ws))


def test_say_with_openai_live(monkeypatch):
    keys(monkeypatch, "OPENAI_API_KEY")
    used = []
    monkeypatch.setattr(tts, "play", lambda wav: used.append(wav))
    monkeypatch.setattr(openai_live, "speak", lambda *a: b"openai")
    tts.say("hi", "hi", Config(voice_layer="openai-live"))
    assert used == [b"openai"] and tts.can_say("ur", Config(voice_layer="openai-live"))
