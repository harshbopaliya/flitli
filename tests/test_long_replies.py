"""Long spoken replies, with an offline Sarvam that echoes each request as audio."""

import base64
import json
import threading

import httpx
import pytest

from flitli.config import Config
from flitli.voice import tts, usage


@pytest.fixture
def sarvam(monkeypatch):
    sent, played = [], []

    def respond(request):
        line = json.loads(request.content)["text"]
        sent.append(line)
        return httpx.Response(200, json={"audios": [base64.b64encode(line.encode()).decode()]})

    monkeypatch.setenv("SARVAM_API_KEY", "test")
    monkeypatch.setattr(tts, "_prepared", {})
    monkeypatch.setattr(tts, "_kept", type(tts._kept)())
    monkeypatch.setattr(tts, "play", lambda audio: played.append(audio.decode()))
    usage.reset()
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(tts, "_speech_client", lambda: client)
        yield sent, played


def test_prepared_hindi_reply_plays_every_word_once(sarvam):
    sent, played = sarvam
    text = " ".join(["नमस्ते"] * 450)
    cfg = Config(voice_layer="sarvam")
    tts.prepare(text, "hi", cfg)
    assert tts._prepared
    spoken = tts.say(text, "hi", cfg)
    assert not tts._prepared
    assert len(sent) == 2 and all(0 < len(line) <= 2500 for line in sent)
    assert "".join(sent) == text and sent[0].endswith(" ")
    assert played == sent and usage.read().tts_chars == len(text)
    assert spoken.heard == text and not spoken.cut


@pytest.mark.parametrize("length", [2500, 2501, 5001])
def test_unbroken_word_preserves_every_character(sarvam, length):
    sent, played = sarvam
    text = "a" * (length - 1) + "z"
    spoken = tts.say(text, "en", Config(voice_layer="sarvam"))
    assert sent == [text[i:i + 2500] for i in range(0, length, 2500)]
    assert played == sent and spoken.heard == text and not spoken.cut


@pytest.mark.parametrize("first,second,heard", [
    ("word " * 500, "one two three four", "one two"),
    ("a" * 2500, "z" * 200, ""),
])
def test_stop_during_second_piece_resumes_at_that_piece(sarvam, monkeypatch, first, second, heard):
    sent, played = sarvam
    stop = threading.Event()

    def interrupt(audio, event, echo):
        played.append(audio.decode())
        if len(played) == 2:
            event.set()
            return 0.5
        return 1.0

    monkeypatch.setattr(tts, "play_stoppable", interrupt)
    spoken = tts.say(first + second, "en", Config(voice_layer="sarvam"), stop=stop)
    assert sent == played == [first, second]
    assert spoken.cut and spoken.heard == first + heard
    assert spoken.rest() == second
    assert usage.read().tts_chars == len(first + second)


def test_single_sarvam_request_cannot_silently_drop_text():
    with pytest.raises(tts.TTSError, match="2500"):
        tts.request("x" * 2501, "en")


def test_sarvam_limit_does_not_split_local_speech(sarvam, monkeypatch):
    sent, played = sarvam
    monkeypatch.setenv("FLITLI_INDIC_PORT", "8766")
    monkeypatch.setenv("FLITLI_INDIC_ALL", "1")
    monkeypatch.setattr("flitli.voice.indic.speak", lambda line, language: line.encode())
    text = "x" * 2501
    tts.say(text, "en", Config(voice_layer="sarvam"))
    assert sent == [] and played == [text]
