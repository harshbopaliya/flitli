"""A line already spoken is not made, or paid for, a second time. No network."""

from __future__ import annotations

import pytest

from flitli.config import load
from flitli.voice import tts, usage


@pytest.fixture
def made(monkeypatch):
    calls = []
    monkeypatch.setattr(tts, "_kept", type(tts._kept)())
    monkeypatch.setattr(tts, "synthesize", lambda text, *a: calls.append(text) or b"wav:" + text.encode())
    usage.reset()
    return calls


def voice(language="hi"):
    return tts._voice(language, load(None, provider="fake", voice_layer="sarvam"))


def test_the_same_line_is_made_once(made):
    first = voice()("ठीक है।")
    assert voice()("ठीक है।") == first and made == ["ठीक है।"]


def test_another_language_or_line_is_made(made):
    voice("hi")("Paint")
    voice("mr")("Paint")
    voice("hi")("Excel")
    assert made == ["Paint", "Paint", "Excel"]


def test_long_lines_and_empty_audio_are_not_kept(made, monkeypatch):
    long = "a" * (tts.KEEP_CHARS + 1)
    voice()(long)
    voice()(long)
    assert made == [long, long] and not tts._kept
    monkeypatch.setattr(tts, "synthesize", lambda *a: b"")
    voice()("x")
    assert not tts._kept


def test_the_oldest_audio_goes_when_there_is_too_much(made, monkeypatch):
    monkeypatch.setattr(tts, "KEEP_BYTES", 12)
    for line in ("one", "two"):  # 7 bytes each
        voice()(line)
    assert [key[2] for key in tts._kept] == ["two"]


def test_a_failure_is_not_kept(made, monkeypatch):
    def broken(*a):
        raise tts.TTSError("down")

    monkeypatch.setattr(tts, "synthesize", broken)
    with pytest.raises(tts.TTSError):
        voice()("hello")
    assert not tts._kept
