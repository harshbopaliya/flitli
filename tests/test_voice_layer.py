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


class FakeSocket:
    def __init__(self, replies):
        self.sent, self.replies = [], [json.dumps(r) for r in replies]

    async def send(self, raw):
        self.sent.append(json.loads(raw))

    async def recv(self):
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
