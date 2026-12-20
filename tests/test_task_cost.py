"""Task cost beyond the main model: listening (speech-to-text), speaking
(text-to-speech), translation and the screen model. No network: audio length,
text length and tokens are faked, and TTS/translate HTTP is monkeypatched."""

from __future__ import annotations

import asyncio

import pytest

from flitli.config import load
from flitli.hands.agent import DoAgent, Hooks, Outcome
from flitli.llm import Fake
from flitli.llm.pricing import (
    cost_breakdown,
    cost_inr,
    stt_cost_inr,
    translate_cost_inr,
    tts_cost_inr,
)
from flitli.voice import tts, usage
from flitli.voice.usage import VoiceUsage


def test_talker_charges_are_separate_and_missing_usage_is_visible():
    task = Outcome()
    name = "sarvam:sarvam-105b"
    task.add_voice_usage(VoiceUsage(talker_calls=[(name, 1000, 500, 0)]))
    assert task.cost_inr == pytest.approx(cost_inr(name, 1000, 500))
    assert "talker" in cost_breakdown(task)
    task.add_voice_usage(VoiceUsage(talker_calls=[(name, 0, 0, 0)]))
    assert task.cost_inr is None
    assert "talker" in task.cost_missing


# --------------------------------------------------------------- speech pricing
def test_speech_part_pricing():
    # Default Bulbul v3 is ₹3/1k, separate from translation at ₹2/1k.
    assert stt_cost_inr("sarvam", 120) == pytest.approx(2 * 0.49)  # two minutes
    assert tts_cost_inr("sarvam", 5000) == pytest.approx(5 * 3.00)
    assert translate_cost_inr("sarvam", 3000) == pytest.approx(3 * 2.00)
    # Free vendors cost nothing; vendors with no known price return None, never 0.
    assert stt_cost_inr("fake", 120) == 0.0
    assert tts_cost_inr("openai", 5000) is None
    assert translate_cost_inr("", 500) is None


# ------------------------------------------------------- total over all parts
def test_total_includes_voice_and_screen(monkeypatch):
    monkeypatch.setenv("FLITLI_INR_PER_USD", "85")
    out = Outcome(input_tokens=1000, output_tokens=200)
    out.model_cost_inr = cost_inr("sarvam:sarvam-105b", 1000, 200)
    out.screen_input_tokens, out.screen_output_tokens = 500, 100
    out.screen_cost_inr = cost_inr("sarvam:sarvam-105b", 500, 100)
    out.add_voice_usage(VoiceUsage(
        stt_seconds=60, tts_chars=1000, translate_chars=500,
        stt_vendor="sarvam", tts_vendor="sarvam", translate_vendor="sarvam",
    ))
    expected = (
        out.model_cost_inr
        + out.screen_cost_inr
        + stt_cost_inr("sarvam", 60)
        + tts_cost_inr("sarvam", 1000)
        + translate_cost_inr("sarvam", 500)
    )
    assert out.cost_inr == pytest.approx(expected)
    assert out.cost_missing == []


def test_model_only_total_is_unchanged():
    # A typed task with no voice and no screen still totals to the model cost alone.
    out = Outcome(input_tokens=1000, output_tokens=200)
    out.model_cost_inr = cost_inr("openai:gpt-6.1-terra", 1000, 200)
    out.recompute_cost()
    assert out.cost_inr == pytest.approx(cost_inr("openai:gpt-6.1-terra", 1000, 200))
    assert out.cost_missing == []


# ------------------------------------------------------- unknown price, not zero
def test_unknown_speech_price_is_never_zero():
    out = Outcome(input_tokens=1000, output_tokens=200)
    out.model_cost_inr = cost_inr("sarvam:sarvam-105b", 1000, 200)
    out.add_voice_usage(VoiceUsage(stt_seconds=60, stt_vendor="openai"))  # no STT price for openai
    assert out.listen_cost_inr is None
    assert "listening" in out.cost_missing
    line = cost_breakdown(out)
    assert "price unknown" in line and "listening" in line
    assert "listening ₹0.00" not in line  # the missing part is named, not shown as zero


# ------------------------------------------------------------------- mute
def test_mute_means_no_speaking_cost(monkeypatch):
    from flitli import cli

    cfg = load()
    usage.reset()
    said: list[str] = []
    monkeypatch.setattr(tts, "say", lambda text, language, config: said.append(text))
    cli._speak("hello", "en", cfg, enabled=False)  # --mute
    assert said == [] and usage.read().tts_chars == 0
    cli._speak("hello", "en", cfg, enabled=True)
    assert said == ["hello"]  # only spoken when not muted


def test_speaking_records_characters(monkeypatch):
    cfg = load()
    usage.reset()
    monkeypatch.setattr(tts, "synthesize", lambda *a, **k: b"RIFF")  # no network
    monkeypatch.setattr(tts, "play", lambda wav: None)  # no audio device
    tts.say("hello world", "en", cfg)
    assert usage.read().tts_chars == len("hello world")
    assert usage.read().tts_vendor == "sarvam"


# ------------------------------------------------- screen tokens fold into cost
def test_screen_tokens_folded_into_cost(monkeypatch, tmp_path):
    from flitli.hands import filetree
    from flitli.hands.filetree import FileTree

    monkeypatch.setattr(filetree, "default_roots", lambda: [tmp_path])

    class FakeScreen:  # stands in for ScreenAgent; run is a bound method, like make_gui returns
        screen_input_tokens = 1000
        screen_output_tokens = 200
        screen_model_name = "sarvam:sarvam-105b"

        def run(self, goal: str) -> str:
            return "did it on screen"

    class PricedFake(Fake):
        @property
        def name(self):
            return "sarvam:sarvam-105b"

        async def stream(self, messages, max_tokens=1500):
            self.usage.input_tokens = 1_000
            self.usage.output_tokens = 200
            yield self.replies.pop(0)

    screen = FakeScreen()
    model = PricedFake(replies=['gui "open notepad and type hi"', 'done "ok"'])
    agent = DoAgent(model, Hooks(confirm=lambda _: False, say=lambda _: None, gui=screen.run),
                    str(tmp_path / "data"), cwd=str(tmp_path), tree=FileTree(tmp_path / "data", [tmp_path]))
    out = asyncio.run(agent.run("do it on screen"))

    assert out.screen_input_tokens == 1000 and out.screen_output_tokens == 200
    assert out.screen_cost_inr == pytest.approx(cost_inr("sarvam:sarvam-105b", 1000, 200))
    # total is the two model turns plus the screen model's tokens
    model_cost = cost_inr("sarvam:sarvam-105b", 2000, 400)
    assert out.cost_inr == pytest.approx(model_cost + out.screen_cost_inr)
