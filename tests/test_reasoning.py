"""Reasoning off for every model (config `reasoning`): what each adapter sends,
and the step-down when a server refuses a thinking field. No network."""

import asyncio
import json

import httpx
import pytest

from flitli.config import ConfigError, load
from flitli.llm import Message, ModelError, get_model

MSGS = [Message("system", "be brief"), Message("user", "hi")]


def sse(*events) -> bytes:
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events).encode() + b"data: [DONE]\n\n"


OPENAI_OK = sse({"choices": [{"delta": {"content": "ok"}}]}, {"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 1}})
GEMINI_OK = sse({"candidates": [{"content": {"parts": [{"text": "ok"}]}}], "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 1}})
CLAUDE_OK = sse({"type": "message_start", "message": {"usage": {"input_tokens": 5}}},
                {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "ok"}},
                {"type": "message_delta", "usage": {"output_tokens": 1}})


def keys(monkeypatch):
    for var in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "SARVAM_API_KEY", "GROQ_API_KEY",
                "OPENROUTER_API_KEY", "DEEPSEEK_API_KEY", "XAI_API_KEY", "AZURE_OPENAI_API_KEY"):
        monkeypatch.setenv(var, "k-123")
    monkeypatch.setenv("FLITLI_AZURE_BASE_URL", "https://x.openai.azure.com/openai/v1")


def body(spec, monkeypatch, reasoning=None):
    keys(monkeypatch)
    return get_model(spec, load(None, reasoning=reasoning)).payload(MSGS, 100)


def run(model) -> str:
    async def go():
        return "".join([c async for c in model.stream(MSGS, max_tokens=50)])

    return asyncio.run(go())


def server(ok: bytes, refuse):
    """A mock server that answers 400 while `refuse(body)` returns an error text."""
    seen: list[dict] = []

    def handler(req):
        sent = json.loads(req.content)
        seen.append(sent)
        error = refuse(sent)
        if error:
            return httpx.Response(400, json={"error": {"message": error}})
        return httpx.Response(200, content=ok)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler)), seen


# ------------------------------------------------------------ the setting
def test_reasoning_is_off_by_default_and_can_be_changed(monkeypatch):
    assert load().reasoning == "off"
    assert load(None, reasoning="none").reasoning == "off"
    assert load(None, reasoning="HIGH").reasoning == "high"
    assert load(None, reasoning="on").reasoning == "default"
    monkeypatch.setenv("FLITLI_REASONING", "low")
    assert load().reasoning == "low"
    with pytest.raises(ConfigError, match="reasoning must be one of"):
        load(None, reasoning="lots")


# ------------------------------------------------------------ what each adapter sends
@pytest.mark.parametrize("spec, field, value", [
    ("openai:gpt-6.1-terra", "reasoning_effort", "none"),
    ("azure:my-deployment", "reasoning_effort", "none"),
    ("groq:qwen/qwen3-32b", "reasoning_effort", "none"),
    ("ollama:qwen3", "reasoning_effort", "none"),
    ("openrouter:google/gemini-3.5-flash", "reasoning", {"effort": "none"}),
    ("deepseek:deepseek-v4-pro", "thinking", {"type": "disabled"}),
    ("sarvam:sarvam-105b", "reasoning_effort", None),
])
def test_chat_completions_servers_turn_thinking_off(spec, field, value, monkeypatch):
    sent = body(spec, monkeypatch)
    assert field in sent and sent[field] == value


def test_vllm_also_turns_off_the_chat_template_thinking(monkeypatch):
    sent = body("vllm:Qwen/Qwen3-8B", monkeypatch)
    assert sent["reasoning_effort"] == "none" and sent["chat_template_kwargs"] == {"enable_thinking": False}


@pytest.mark.parametrize("spec", ["openai:gpt-4o", "openai:gpt-4.1-mini", "openai:gpt-5-chat-latest", "xai:grok-4", "mistral:mistral-large-latest"])
def test_models_that_take_no_thinking_field_get_none(spec, monkeypatch):
    sent = body(spec, monkeypatch)
    assert not {"reasoning_effort", "reasoning", "thinking"} & set(sent)


@pytest.mark.parametrize("spec, config", [
    ("gemini:gemini-3.5-flash", {"thinkingLevel": "minimal"}),
    ("gemini:gemini-flash-latest", {"thinkingLevel": "minimal"}),
    ("gemini:gemini-2.5-flash", {"thinkingBudget": 0}),
    ("gemini:gemini-2.5-pro", {"thinkingBudget": 128}),
])
def test_gemini_thinking_config(spec, config, monkeypatch):
    assert body(spec, monkeypatch)["generationConfig"]["thinkingConfig"] == config


def test_old_gemini_gets_no_thinking_config(monkeypatch):
    assert "thinkingConfig" not in body("gemini:gemini-2.0-flash", monkeypatch)["generationConfig"]


@pytest.mark.parametrize("spec, thinking, effort", [
    ("anthropic:claude-sonnet-5-5", {"type": "between_tools"}, "low"),
    ("anthropic:claude-haiku-5-5", {"type": "disabled"}, "low"),
    ("anthropic:claude-sonnet-5", {"type": "disabled"}, "low"),
    ("anthropic:claude-opus-5-5", None, "low"),  # can't turn thinking off: least effort
    ("anthropic:claude-fable-5-2", None, "low"),
])
def test_claude_thinking_off(spec, thinking, effort, monkeypatch):
    sent = body(spec, monkeypatch)
    assert sent.get("thinking") == thinking
    assert sent["output_config"] == {"effort": effort}


@pytest.mark.parametrize("spec", ["openai:gpt-6.1-terra", "anthropic:claude-sonnet-5-5", "gemini:gemini-3.5-flash",
                                  "sarvam:sarvam-105b", "deepseek:deepseek-v4-pro"])
def test_default_sends_no_thinking_field(spec, monkeypatch):
    sent = json.dumps(body(spec, monkeypatch, reasoning="default"))
    for word in ("reasoning", "thinking", "output_config"):
        assert word not in sent


def test_a_level_turns_thinking_on_at_that_level(monkeypatch):
    assert body("openai:gpt-6.1-terra", monkeypatch, "high")["reasoning_effort"] == "high"
    assert body("gemini:gemini-3.5-flash", monkeypatch, "low")["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "low"}
    assert body("gemini:gemini-2.5-flash", monkeypatch, "medium")["generationConfig"]["thinkingConfig"] == {"thinkingBudget": 8192}
    claude = body("anthropic:claude-sonnet-5-5", monkeypatch, "medium")
    assert claude["thinking"] == {"type": "adaptive"} and claude["output_config"] == {"effort": "medium"}
    assert body("sarvam:sarvam-105b", monkeypatch, "low")["reasoning_effort"] == "low"


def test_every_model_layer_gets_the_setting(monkeypatch):
    keys(monkeypatch)
    cfg = load(None, reasoning="low", screen="gemini:gemini-3.5-flash", screen_fast="openai:gpt-6-luna")
    from flitli.screen.setup import screen_model

    router = screen_model(cfg)
    assert router.strong.reasoning == router.fast.reasoning == "low"


# ------------------------------------------------------------ step-down on a refusal
def test_refused_none_steps_down_once_and_is_remembered(monkeypatch):
    keys(monkeypatch)

    def refuse(sent):
        if sent.get("reasoning_effort") in ("none", "minimal"):
            return f"Unsupported value: 'reasoning_effort' does not support '{sent['reasoning_effort']}' with this model."
        return ""

    client, seen = server(OPENAI_OK, refuse)
    model = get_model("openai:gpt-6.1-sol", load(), client=client)
    assert run(model) == "ok"
    assert [s.get("reasoning_effort") for s in seen] == ["none", "minimal", "low"]
    assert run(model) == "ok"
    assert seen[-1]["reasoning_effort"] == "low" and len(seen) == 4  # no more refused calls
    again = get_model("openai:gpt-6.1-sol", load(), client=client)  # a new instance in the same run
    assert again.payload(MSGS, 10)["reasoning_effort"] == "low"


def test_server_that_knows_no_thinking_field_gets_a_plain_request(monkeypatch):
    keys(monkeypatch)
    client, seen = server(OPENAI_OK, lambda s: "Unrecognized request argument supplied: reasoning_effort" if "reasoning_effort" in s else "")
    assert run(get_model("together:meta-llama/Llama-3.3-70B", load(), client=client)) == "ok"
    assert "reasoning_effort" not in seen[-1] and len(seen) == 3


def test_gemini_steps_from_level_to_budget(monkeypatch):
    keys(monkeypatch)

    def refuse(sent):
        cfg = sent["generationConfig"].get("thinkingConfig", {})
        return "Invalid value at 'generation_config.thinking_config.thinking_level'" if "thinkingLevel" in cfg else ""

    client, seen = server(GEMINI_OK, refuse)
    assert run(get_model("gemini:gemini-3.9-pro", load(), client=client)) == "ok"
    assert seen[-1]["generationConfig"]["thinkingConfig"] == {"thinkingBudget": 0}


def test_claude_steps_down_when_effort_is_unknown(monkeypatch):
    keys(monkeypatch)
    client, seen = server(CLAUDE_OK, lambda s: "output_config.effort: not supported on this model" if "output_config" in s else "")
    assert run(get_model("anthropic:claude-haiku-4-5", load(), client=client)) == "ok"
    assert seen[-1]["thinking"] == {"type": "disabled"} and "output_config" not in seen[-1]


def test_other_refusals_are_not_retried(monkeypatch):
    keys(monkeypatch)
    client, seen = server(OPENAI_OK, lambda s: "This model's maximum context length is 8192 tokens")
    with pytest.raises(ModelError, match="context length"):
        run(get_model("openai:gpt-6.1-terra", load(), client=client))
    assert len(seen) == 1


def test_a_plain_request_that_fails_raises_the_real_error(monkeypatch):
    keys(monkeypatch)
    client, seen = server(OPENAI_OK, lambda s: "reasoning is not available on your plan")
    with pytest.raises(ModelError, match="not available on your plan"):
        run(get_model("ollama:qwen3", load(), client=client))
    assert "reasoning_effort" not in seen[-1]  # it tried every step, the last with no field
