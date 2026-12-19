"""Offline tests for `flitli models`, adapter list_models(), and 403 model hints."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from flitli import cli
from flitli.config import load
from flitli.llm import Message, ModelError, closest_model, get_model, list_configured_models


def mock_client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_list_models_across_adapters(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-secret-key-1234")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-secret-key-1234")
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-secret-key-1234")
    monkeypatch.setenv("SARVAM_API_KEY", "sarvam-secret-key-1234")
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "azure-secret-key-1234")
    monkeypatch.setenv("FLITLI_AZURE_BASE_URL", "https://example.openai.azure.com/openai/v1")
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "bedrock-secret-token")

    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if url == "https://api.openai.com/v1/models":
            assert req.headers["authorization"] == "Bearer sk-openai-secret-key-1234"
            return httpx.Response(200, json={"data": [{"id": "gpt-6.1-mini", "owned_by": "org-secret"}, {"id": "gpt-4o"}]})
        if url == "https://api.anthropic.com/v1/models":
            assert req.headers["x-api-key"] == "sk-ant-secret-key-1234"
            return httpx.Response(200, json={"data": [{"id": "claude-sonnet-5-5"}, {"id": "claude-haiku-4-5"}]})
        if url == "https://generativelanguage.googleapis.com/v1beta/models":
            assert req.headers["x-goog-api-key"] == "AIza-secret-key-1234"
            return httpx.Response(200, json={"models": [
                {"name": "models/gemini-3.5-flash", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/embedding-001", "supportedGenerationMethods": ["embedContent"]},
            ]})
        if url == "https://bedrock.us-east-1.amazonaws.com/foundation-models?byOutputModality=TEXT":
            assert req.headers["authorization"] == "Bearer bedrock-secret-token"
            return httpx.Response(200, json={"modelSummaries": [{"modelId": "amazon.nova-lite-v1:0"}]})
        if url == "http://127.0.0.1:11434/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen3:latest"}, {"name": "llama3.2:latest"}]})
        raise AssertionError(f"unexpected URL: {url}")

    cfg = load()
    client = mock_client(handler)
    assert asyncio.run(get_model("openai:gpt-6.1-terra", cfg, client=client).list_models()) == ["gpt-6.1-mini", "gpt-4o"]
    assert asyncio.run(get_model("anthropic:claude-sonnet-5-5", cfg, client=client).list_models()) == ["claude-sonnet-5-5", "claude-haiku-4-5"]
    assert asyncio.run(get_model("gemini:gemini-3.5-flash", cfg, client=client).list_models()) == ["gemini-3.5-flash"]
    assert asyncio.run(get_model("ollama:qwen3", cfg, client=client).list_models()) == ["qwen3:latest", "llama3.2:latest"]
    assert asyncio.run(get_model("sarvam:sarvam-105b", cfg, client=client).list_models()) is None
    assert asyncio.run(get_model("azure:dep", cfg, client=client).list_models()) is None
    assert asyncio.run(get_model("bedrock:x", cfg, client=client).list_models()) == ["amazon.nova-lite-v1:0"]


def test_closest_model_matches_name_and_family():
    available = ["gpt-4o", "gpt-6.1-mini", "gpt-6.1-sol", "o3", "claude-sonnet-4-5", "claude-3-5-haiku"]
    assert closest_model("gpt-6.1", available)[0] in {"gpt-6.1-mini", "gpt-6.1-sol"}
    assert closest_model("gpt-6.1-terra", available)[:2] == ["gpt-6.1-mini", "gpt-6.1-sol"] or set(
        closest_model("gpt-6.1-terra", available)[:2]
    ) == {"gpt-6.1-mini", "gpt-6.1-sol"}
    assert closest_model("claude-sonnet-5-5", available)[0] == "claude-sonnet-4-5"


def test_403_access_error_suggests_closest_models_without_switching(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-secret-key-1234")

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            return httpx.Response(403, json={"error": {"message": "Project does not have access to model gpt-6.1-terra"}})
        if req.method == "GET" and str(req.url).endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "gpt-4o"}, {"id": "gpt-6.1-mini"}, {"id": "gpt-6.1-sol"}]})
        raise AssertionError(f"unexpected request: {req.method} {req.url}")

    model = get_model("openai:gpt-6.1-terra", load(), client=mock_client(handler))

    async def collect():
        async for _ in model.stream([Message("user", "hi")]):
            pass

    with pytest.raises(ModelError) as exc:
        asyncio.run(collect())
    msg = str(exc.value)
    assert "HTTP 403" in msg and "Try one of:" in msg and "gpt-6.1-mini" in msg
    assert model.model == "gpt-6.1-terra"  # never switches models automatically
    assert "Try one of:" in cli.friendly(exc.value)


def test_cli_models_groups_providers_and_hides_keys(monkeypatch, capsys):
    openai_key = "sk-openai-very-secret-key-9999"
    ant_key = "sk-ant-very-secret-key-9999"
    monkeypatch.setenv("OPENAI_API_KEY", openai_key)
    monkeypatch.setenv("ANTHROPIC_API_KEY", ant_key)
    monkeypatch.setenv("SARVAM_API_KEY", "sarvam-very-secret-key-9999")

    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if url == "https://api.openai.com/v1/models":
            return httpx.Response(200, json={"data": [{"id": "gpt-6.1-mini", "owned_by": "acct_12345"}, {"id": "gpt-5"}]})
        if url == "https://api.anthropic.com/v1/models":
            return httpx.Response(200, json={"data": [{"id": "claude-sonnet-5-5"}]})
        raise AssertionError(f"unexpected URL: {url}")

    monkeypatch.setattr("flitli.llm.list_configured_models",
                        lambda cfg, provider="", client=None: list_configured_models(cfg, provider=provider, client=mock_client(handler)))
    assert cli.main(["models"]) == 0
    out = capsys.readouterr().out
    assert "openai:" in out and "gpt-6.1-mini" in out
    assert "anthropic:" in out and "claude-sonnet-5-5" in out
    assert "sarvam:" in out and "unknown" in out
    assert openai_key not in out and ant_key not in out and "acct_12345" not in out

    assert cli.main(["models", "--provider", "openai", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload == {"openai": {"status": "ok", "models": ["gpt-6.1-mini", "gpt-5"]}}
