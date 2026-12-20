"""Offline model selection, isolated credentials and gateway compatibility."""
import asyncio
import json

import httpx
import pytest

from flitli import languages
from flitli.config import Config, ConfigError, VENDORS
from flitli.llm import Message, get_model
from flitli.voice.talker import make_talker


def test_reasoning_never_reaches_speech_or_action_parser():
    from flitli.llm.openai_chat import ModelError, visible_content

    async def collect(*pieces):
        async def events():
            for piece in pieces:
                yield piece
        return "".join([s async for s in visible_content(events())])

    assert asyncio.run(collect("  <th", "ink>draft", "</thi", "nk>હા")) == "હા"
    assert asyncio.run(collect("<think>one</think><think>two</think>ok")) == "ok"
    assert asyncio.run(collect("<h", "1>Title</h1>")) == "<h1>Title</h1>"
    assert asyncio.run(collect("Use ", "<think> tags")) == "Use <think> tags"
    with pytest.raises(ModelError):
        asyncio.run(collect("<think>", '{"calls":[{}]}'))


@pytest.mark.parametrize("provider", sorted(set(VENDORS) - {"fake"}))
def test_explicit_brain_kept_for_every_language(provider, monkeypatch):
    monkeypatch.setenv("FLITLI_COMPATIBLE_BASE_URL", "https://example.org/v1")
    for name in ("SARVAM_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY", "COMPATIBLE_API_KEY"):
        monkeypatch.setenv(name, "test")
    for language in [*languages.INDIAN, "en"]:
        spec = f"{provider}:custom/model:latest"
        cfg = Config(provider=spec, language=language, english_brain=language != "en")
        assert cfg.model_candidates("hi") == [spec]
        voice = make_talker(cfg, language, "sarvam")
        assert voice.model.vendor == provider
        assert voice.model.model == "custom/model:latest"
        assert voice.stt.mode == ("transcribe" if language == "en" else "translate")
        for lane in ("gemini-live", "openai-live"):
            assert make_talker(cfg, language, lane).language == language


def test_gateway_never_inherits_openai_credentials(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "other")
    with pytest.raises(ConfigError):
        get_model("compatible:custom", Config())
    monkeypatch.setenv("FLITLI_COMPATIBLE_BASE_URL", "https://example.org/v1")
    assert "authorization" not in get_model("compatible:custom", Config()).headers()


def test_gateway_remembers_unsupported_usage_and_reads_json(monkeypatch):
    monkeypatch.setenv("COMPATIBLE_API_KEY", "test")
    monkeypatch.setenv("FLITLI_COMPATIBLE_BASE_URL", "https://example.org/v1")
    seen = []

    def send(request):
        assert str(request.url) == "https://example.org/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer test"
        payload = json.loads(request.content)
        seen.append("stream_options" in payload)
        if seen[-1]:
            return httpx.Response(422, json={"error": {"message": "unsupported stream_options"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "હા"}}]})

    async def check():
        async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as client:
            model = get_model("compatible:test-json", Config(reasoning="default"), client)
            for _ in range(2):
                assert [part async for part in model.stream([Message("user", "test")])] == ["હા"]

    asyncio.run(check())
    assert seen == [True, False, False]
