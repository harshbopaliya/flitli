"""OpenAI's newer models refuse max_tokens and want max_completion_tokens
(#80). flitli sends OpenAI's own name to OpenAI and Azure, keeps max_tokens for
the other Chat Completions servers, and when a server refuses either name (or a
temperature) it fixes the request, sends it again and remembers. No network."""

import asyncio
import json

import httpx
import pytest

from flitli.config import load
from flitli.llm import Message, ModelError, get_model
from flitli.llm.openai_chat import learn

MSGS = [Message("system", "be brief"), Message("user", "hi")]
OK = (
    "".join(f"data: {json.dumps(e)}\n\n" for e in (
        {"choices": [{"delta": {"content": "ok"}}]},
        {"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 1}},
    )) + "data: [DONE]\n\n"
).encode()
OPENAI_REFUSAL = {"error": {"message": "Unsupported parameter: 'max_tokens' is not supported with this model. "
                                       "Use 'max_completion_tokens' instead.", "type": "invalid_request_error",
                            "param": "max_tokens", "code": "unsupported_parameter"}}


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    for var in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY", "MISTRAL_API_KEY", "GROQ_API_KEY", "AZURE_OPENAI_API_KEY"):
        monkeypatch.setenv(var, "k-123")
    monkeypatch.setenv("FLITLI_AZURE_BASE_URL", "https://x.openai.azure.com/openai/v1")


def model(spec, handler):
    return get_model(spec, load(), client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def run(m) -> str:
    async def go():
        return "".join([c async for c in m.stream(MSGS, max_tokens=50)])

    return asyncio.run(go())


@pytest.mark.parametrize("spec", ["openai:gpt-6-luna", "openai:gpt-4o-mini", "azure:gpt-6-luna"])
def test_openai_and_azure_get_max_completion_tokens(spec):
    body = get_model(spec, load()).payload(MSGS, 100)
    assert body["max_completion_tokens"] == 100 and "max_tokens" not in body


@pytest.mark.parametrize("spec", ["deepseek:deepseek-chat", "mistral:mistral-large-latest", "groq:llama-3.3-70b-versatile",
                                  "ollama:qwen3"])
def test_other_servers_keep_max_tokens(spec):
    body = get_model(spec, load()).payload(MSGS, 100)
    assert body["max_tokens"] == 100 and "max_completion_tokens" not in body


def test_refused_max_tokens_is_sent_again_with_the_other_name_and_remembered():
    bodies = []

    def handler(req):
        body = json.loads(req.content)
        bodies.append(body)
        if "max_tokens" in body:
            return httpx.Response(400, json=OPENAI_REFUSAL)
        return httpx.Response(200, content=OK)

    m = model("deepseek:deepseek-chat", handler)  # sends max_tokens first, like any non-OpenAI server
    assert run(m) == "ok"
    assert [("max_tokens" in b, "max_completion_tokens" in b) for b in bodies] == [(True, False), (False, True)]
    assert run(m) == "ok"  # the next call sends the right name at once
    assert len(bodies) == 3 and bodies[-1]["max_completion_tokens"] == 50


def test_a_server_that_knows_only_max_tokens_gets_it_back():
    bodies = []

    def handler(req):
        body = json.loads(req.content)
        bodies.append(body)
        if "max_completion_tokens" in body:
            return httpx.Response(400, json={"error": {"message": "Unrecognized request argument supplied: max_completion_tokens"}})
        return httpx.Response(200, content=OK)

    m = model("openai:gpt-6-luna", handler)
    assert run(m) == "ok"
    assert "max_completion_tokens" in bodies[0] and bodies[1]["max_tokens"] == 50


def test_a_model_that_takes_only_its_default_temperature():
    bodies = []

    def handler(req):
        body = json.loads(req.content)
        bodies.append(body)
        if "temperature" in body:
            return httpx.Response(400, json={"error": {"message": "Unsupported value: 'temperature' does not support 0.2 "
                                                                  "with this model. Only the default (1) value is supported."}})
        return httpx.Response(200, content=OK)

    m = model("openai:gpt-6-luna", handler)
    assert run(m) == "ok"
    assert bodies[0]["temperature"] == 0.2 and "temperature" not in bodies[1]


def test_other_refusals_are_not_retried():
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(400, json={"error": {"message": "max_tokens is too large: 99999. This model supports at most 4096."}})

    with pytest.raises(ModelError, match="too large"):
        run(model("deepseek:deepseek-chat", handler))
    assert len(calls) == 1


def test_a_server_that_refuses_both_names_stops():
    calls = []

    def handler(req):
        calls.append(json.loads(req.content))
        name = "max_tokens" if "max_tokens" in calls[-1] else "max_completion_tokens"
        return httpx.Response(400, json={"error": {"message": f"Unsupported parameter: '{name}'"}})

    with pytest.raises(ModelError, match="HTTP 400"):
        run(model("openai:gpt-6-luna", handler))
    assert len(calls) == 2  # one switch, then the refusal is shown


def test_learn_reads_only_refusals():
    key = ("x", "u", "m")
    assert not learn(key, "HTTP 429: slow down, max_tokens unsupported")
    assert not learn(key, "HTTP 400: max_tokens is too large")
    assert learn(key, "HTTP 400: Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens' instead.")
    assert not learn(key, "HTTP 400: Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens' instead.")
    assert not learn(key, "HTTP 400: Unrecognized request argument supplied: max_completion_tokens")  # no flip back
