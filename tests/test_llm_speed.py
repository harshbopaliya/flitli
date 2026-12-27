"""Speed work in the model layer: shared warm connections, prompt caching and
fast/strong routing. No network: mock transports and fakes only."""

import asyncio
import json

import httpx
import pytest

from flitli.config import load
from flitli.llm import Message, ModelError, Router, Usage, get_model
from flitli.llm.base import shared_client
from flitli.llm.fake import Fake


def sse(*events) -> bytes:
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events).encode() + b"data: [DONE]\n\n"


def mock_client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def collect(model, messages, **kw) -> str:
    async def run():
        return "".join([chunk async for chunk in model.stream(messages, **kw)])

    return asyncio.run(run())


LONG = "You are a careful agent. " * 80  # past the cache threshold
SHORT = [Message("system", "be brief"), Message("user", "hi")]


# ------------------------------------------------------------ connections
def test_one_client_per_event_loop_shared_by_adapters(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "o-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a-key")
    a = get_model("openai:gpt-6.1-terra", load())
    b = get_model("anthropic:claude-sonnet-5-5", load())

    async def clients():
        return a.http(), b.http(), shared_client()

    first = asyncio.run(clients())
    second = asyncio.run(clients())
    assert first[0] is first[1] is first[2]  # one keep-alive pool for the loop
    assert second[0] is not first[0]  # a new loop gets its own connection
    assert a.client is None  # nothing stale kept on the adapter


def test_given_client_wins():
    client = mock_client(lambda req: httpx.Response(200))
    model = get_model("ollama:qwen3", load(), client=client)
    assert model.http() is client


def test_warm_opens_provider_host_without_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "o-key")
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(200)

    model = get_model("openai:gpt-6.1-terra", load(), client=mock_client(handler))
    asyncio.run(model.warm())
    assert len(seen) == 1
    assert seen[0].method == "HEAD" and str(seen[0].url) == "https://api.openai.com/"
    assert "authorization" not in seen[0].headers


def test_warm_never_fails(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g-key")

    def handler(req):
        raise httpx.ConnectError("offline")

    model = get_model("gemini:gemini-3.5-flash", load(), client=mock_client(handler))
    asyncio.run(model.warm())  # no exception
    asyncio.run(Fake().warm())


# ----------------------------------------------------------- prompt caching
def anthropic_body(messages, monkeypatch, usage=None):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a-key")
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, content=sse(
            {"type": "message_start", "message": {"usage": usage or {"input_tokens": 5}}},
            {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "ok"}},
            {"type": "message_delta", "usage": {"output_tokens": 1}},
        ))

    model = get_model("claude:claude-sonnet-5-5", load(), client=mock_client(handler))
    assert collect(model, messages) == "ok"
    return seen["body"], model


def test_anthropic_caches_long_system_prompt(monkeypatch):
    body, _ = anthropic_body([Message("system", LONG), Message("user", "hi")], monkeypatch)
    assert body["system"] == [{"type": "text", "text": LONG, "cache_control": {"type": "ephemeral"}}]


def test_anthropic_short_prompt_stays_plain(monkeypatch):
    body, _ = anthropic_body(SHORT, monkeypatch)
    assert body["system"] == "be brief"
    assert "cache_control" not in json.dumps(body)


def test_anthropic_caches_stable_history(monkeypatch):
    msgs = [Message("system", LONG), Message("user", "one"), Message("assistant", "two"), Message("user", "three")]
    body, _ = anthropic_body(msgs, monkeypatch)
    turns = body["messages"]
    assert turns[1]["content"] == [{"type": "text", "text": "two", "cache_control": {"type": "ephemeral"}}]
    assert turns[2]["content"] == "three"  # the newest turn changes every call: not marked
    assert json.dumps(body).count("cache_control") == 2  # within the limit of 4


def test_anthropic_reports_cached_tokens(monkeypatch):
    usage = {"input_tokens": 10, "cache_read_input_tokens": 900, "cache_creation_input_tokens": 0}
    _, model = anthropic_body(SHORT, monkeypatch, usage)
    assert model.usage.input_tokens == 910 and model.usage.cached_tokens == 900


def openai_call(spec, messages, monkeypatch, usage=None):
    monkeypatch.setenv("OPENAI_API_KEY", "o-key")
    monkeypatch.setenv("MISTRAL_API_KEY", "m-key")
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, content=sse(
            {"choices": [{"delta": {"content": "ok"}}]},
            {"choices": [], "usage": usage or {"prompt_tokens": 7, "completion_tokens": 2}},
        ))

    model = get_model(spec, load(), client=mock_client(handler))
    assert collect(model, messages) == "ok"
    return seen["body"], model


def test_openai_system_first_and_cache_key(monkeypatch):
    usage = {"prompt_tokens": 1200, "completion_tokens": 3, "prompt_tokens_details": {"cached_tokens": 1024}}
    body, model = openai_call("openai:gpt-6.1-terra", [Message("system", LONG), Message("user", "a")], monkeypatch, usage)
    again, _ = openai_call("openai:gpt-6.1-terra", [Message("system", LONG), Message("user", "b")], monkeypatch)
    assert body["messages"][0] == {"role": "system", "content": LONG}
    assert body["prompt_cache_key"] == again["prompt_cache_key"]  # same prompt start, same cache
    assert model.usage.cached_tokens == 1024 and model.usage.input_tokens == 1200
    assert body["max_completion_tokens"] == 1500 and "max_tokens" not in body  # OpenAI's name (#80)
    assert body["reasoning_effort"] == "none"  # thinking off by default


def test_openai_cache_key_ignores_the_task_part_of_the_prompt(monkeypatch):
    from flitli.llm.base import CONTEXT_MARK

    one, _ = openai_call("openai:gpt-6.1-terra", [Message("system", LONG + CONTEXT_MARK + "Working folder: C:/a"),
                                                  Message("user", "a")], monkeypatch)
    two, _ = openai_call("openai:gpt-6.1-terra", [Message("system", LONG + CONTEXT_MARK + "Working folder: C:/b"),
                                                  Message("user", "b")], monkeypatch)
    assert one["prompt_cache_key"] == two["prompt_cache_key"]  # same fixed start, same cache
    assert one["messages"][0]["content"].startswith(LONG)  # the whole prompt is still sent, fixed part first


def test_other_chat_completions_servers_get_no_cache_key(monkeypatch):
    body, _ = openai_call("mistral:mistral-large-latest", SHORT, monkeypatch)
    assert "prompt_cache_key" not in body
    assert body["temperature"] == 0.2 and body["max_tokens"] == 1500


def test_gemini_reports_cached_tokens(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g-key")

    def handler(req):
        return httpx.Response(200, content=sse({
            "candidates": [{"content": {"parts": [{"text": "ok"}]}}],
            "usageMetadata": {"promptTokenCount": 50, "candidatesTokenCount": 1, "cachedContentTokenCount": 40},
        }))

    model = get_model("gemini:gemini-3.5-flash", load(), client=mock_client(handler))
    assert collect(model, SHORT) == "ok"
    assert model.usage.cached_tokens == 40


# ------------------------------------------------------------------ routing
class Counted(Fake):
    warmed: int = 0

    async def warm(self) -> None:
        self.warmed += 1


class Broken(Counted):
    async def stream(self, messages, max_tokens=1500):
        self.seen.append(list(messages))
        raise ModelError("HTTP 500: busy")
        yield ""  # noqa: unreachable - makes this an async generator


def pair(fast_cls=Counted):
    fast = fast_cls("fast", replies=["f1", "f2", "f3", "f4"])
    strong = Counted("strong", replies=["s1", "s2", "s3", "s4"])
    return Router(fast=fast, strong=strong), fast, strong


def user(text, images=None):
    return [Message("system", "rules"), Message("user", text, images=images or [])]


def test_routine_turns_go_to_fast_model():
    router, fast, strong = pair()
    assert collect(router, user("click OK")) == "f1"
    assert collect(router, user("next")) == "f2"
    assert not strong.seen and router.last is fast
    assert "fake:fast" in router.name and "fake:strong" in router.name


def test_screenshot_or_hard_turn_goes_to_strong_model():
    router, fast, strong = pair()
    assert collect(router, user("look", images=[b"png"])) == "s1"
    assert collect(router, user("tricky"), hard=True) == "s2"
    router.hard = True  # a caller can also mark the next turn
    assert collect(router, user("tricky")) == "s3"
    assert collect(router, user("easy again")) == "f1"  # the mark lasts one turn


def test_invalid_answer_escalates_once():
    router, fast, strong = pair()
    steps = "Steps so far:\n1. clicked"
    assert collect(router, user(steps)) == "f1"
    steps += "\n2. (my last answer was not valid: no JSON; answer with JSON only)"
    assert collect(router, user(steps)) == "s1"  # just failed: strong model
    steps += "\n3. typed"
    assert collect(router, user(steps)) == "f2"  # same note still there, nothing new: fast again
    assert collect(router, user("new goal")) == "f3"


def test_fast_model_failure_falls_back_to_strong():
    router, fast, strong = pair(Broken)
    assert collect(router, user("click OK")) == "s1"
    assert fast.seen and router.last is strong


def test_strong_model_failure_is_raised():
    fast = Counted("fast", replies=["f"])
    strong = Broken("strong")
    router = Router(fast=fast, strong=strong)
    with pytest.raises(ModelError):
        collect(router, user("look", images=[b"png"]))


def test_router_warms_other_model_once_per_loop():
    router, fast, strong = pair()

    async def two_turns():
        out = [c async for c in router.stream(user("a"))] + [c async for c in router.stream(user("b"))]
        await asyncio.sleep(0)  # let the background warm-up run
        return out

    assert asyncio.run(two_turns()) == ["f1", "f2"]
    assert strong.warmed == 1 and fast.warmed == 0


def test_router_usage_follows_the_answering_model():
    router, fast, strong = pair()
    fast.usage = Usage(10, 2, 8)
    assert collect(router, user("a")) == "f1"
    assert (router.usage.input_tokens, router.usage.output_tokens, router.usage.cached_tokens) == (10, 2, 8)


# --------------------------------------------------------------- setup wiring
def test_routing_is_off_by_default(monkeypatch):
    from flitli.screen.setup import screen_model

    monkeypatch.delenv("FLITLI_SCREEN_FAST", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "o-key")
    monkeypatch.setenv("FLITLI_SCREEN", "openai:gpt-6.1-terra")
    cfg = load()
    assert cfg.screen_fast == ""
    model = screen_model(cfg)
    assert not isinstance(model, Router)


def test_screen_fast_turns_routing_on(monkeypatch):
    from flitli.screen.setup import screen_model

    monkeypatch.setenv("OPENAI_API_KEY", "o-key")
    monkeypatch.setenv("FLITLI_SCREEN", "openai:gpt-6.1-terra")
    monkeypatch.setenv("FLITLI_SCREEN_FAST", "openai:gpt-6.1-mini")
    model = screen_model(load())
    assert isinstance(model, Router)
    assert model.fast.model == "gpt-6.1-mini" and model.strong.model == "gpt-6.1-terra"


def test_screen_fast_from_config_file(tmp_path, monkeypatch):
    monkeypatch.delenv("FLITLI_SCREEN_FAST", raising=False)
    f = tmp_path / "c.toml"
    f.write_text('screen_fast = "fake:quick"\n', encoding="utf-8")
    assert load(f).screen_fast == "fake:quick"
