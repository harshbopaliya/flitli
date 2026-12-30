"""OpenAI's Fast mode as a setting (idea from BUA Dive's Codex Fast mode). Off by default."""

from __future__ import annotations

import pytest

from flitli import config
from flitli.llm import get_model
from flitli.llm.base import Message
from flitli.llm.openai_chat import OpenAIChat, learn


def _model(fast=True, vendor="openai", url="https://api.openai.com/v1"):
    return OpenAIChat("gpt-6.2-sol", "k", url, vendor=vendor, fast_mode=fast)


def test_off_by_default():
    assert config.load().fast_mode is False
    assert "service_tier" not in _model(fast=False).payload([Message("user", "hi")], 50)


def test_on_it_asks_openai_for_fast_mode():
    assert _model().payload([Message("user", "hi")], 50)["service_tier"] == "fast"


@pytest.mark.parametrize("vendor,url", [("groq", "https://api.groq.com/openai/v1"), ("openai", "https://my-proxy.example/v1"),
                                        ("deepseek", "https://api.deepseek.com/v1")])
def test_only_openais_own_api(vendor, url):
    assert "service_tier" not in _model(vendor=vendor, url=url).payload([Message("user", "hi")], 50)


def test_a_model_without_it_is_sent_without_it_from_then_on():
    m = _model()
    assert learn(m._learn_key(), "HTTP 400: Invalid value for 'service_tier': this model does not support fast.")
    assert "service_tier" not in m.payload([Message("user", "hi")], 50)
    assert not learn(m._learn_key(), "HTTP 400: Invalid value for 'service_tier'")  # learned once


def test_the_setting_and_the_model(monkeypatch):
    monkeypatch.setenv("FLITLI_FAST_MODE", "on")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    cfg = config.load()
    assert cfg.fast_mode is True
    assert get_model("openai:gpt-6.2-sol", cfg).fast_mode is True
    monkeypatch.setenv("FLITLI_FAST_MODE", "maybe")
    with pytest.raises(config.ConfigError):
        config.load()
