"""Model tiers (route = "auto"): where a task starts, when it moves up, the
ceiling and the per-model report. Offline."""

from __future__ import annotations

import asyncio
import contextlib
import gc
import socketserver
import threading
import time

import httpx
import pytest

from flitli import cli, llm
from flitli.config import ConfigError, load
from flitli.hands.agent import DoAgent, Hooks
from flitli.hands.filetree import FileTree
from flitli.llm import Fake, Message, ModelError, TieredModel, get_model, get_task_model, starting_tier
from flitli.llm.pricing import cost_inr, lookup_price

LUNA, TERRA, ASTRA = "openai:gpt-6-luna", "openai:gpt-6.1-terra", "openai:gpt-6.3-astra"


class Scripted(Fake):
    def __init__(self, spec, *replies, error=None, say_first=False):
        super().__init__(replies=list(replies) or ['done "ok"'])
        self.spec, self.error, self.say_first = spec, error, say_first

    @property
    def name(self):
        return self.spec

    async def stream(self, messages, max_tokens=1500):
        self.seen.append(list(messages))
        if self.error:
            if self.say_first:
                yield "say"
            raise ModelError(self.error)
        self.usage.input_tokens, self.usage.output_tokens, self.usage.cached_tokens = 1000, 100, 50
        yield self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]


@pytest.fixture(autouse=True)
def openai_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-1234567890")


def tiered(task="open notepad", **replies):
    models = [Scripted(spec, *replies.get(tier, ())) for tier, spec in
              (("small", LUNA), ("medium", TERRA), ("strong", ASTRA))]
    return TieredModel(models, ["small", "medium", "strong"], task=task, on_fallback=lambda *_: None), models


def collect(model, messages):
    async def go():
        return "".join([chunk async for chunk in model.stream(messages)])

    return asyncio.run(go())


def run_agent(model, tmp_path, task="open notepad"):
    agent = DoAgent(model, Hooks(confirm=lambda _: False, say=lambda _: None), str(tmp_path / "data"),
                    cwd=str(tmp_path), tree=FileTree(tmp_path / "data", [tmp_path]))
    return asyncio.run(agent.run(task))


def names(model):
    return [(s.name, s.calls) for s in model.report]


def test_off_by_default_keeps_one_model():
    config = load(provider=LUNA)
    assert not config.route
    assert not isinstance(get_task_model(config, "write a python script"), TieredModel)


def test_settings_from_file_env_and_flags(tmp_path, monkeypatch):
    path = tmp_path / "c.toml"
    path.write_text(f'provider = "{LUNA}"\nroute = "auto"\nroute_max = "medium"\n', encoding="utf-8")
    assert load(path).route_specs() == [("small", LUNA), ("medium", TERRA)]
    monkeypatch.setenv("FLITLI_ROUTE_MAX", "strong")
    assert load(path).route_specs() == [("small", LUNA), ("medium", TERRA), ("strong", ASTRA)]
    assert load(path, route="off").route == ""
    for command in ("do", "live"):
        args = cli.build_parser().parse_args([command, "--route", "auto", "--route-max", "small",
                                              "--route-strong", "openai:x"])
        assert cli._route_args(args)["route_max"] == "small" and args.route_strong == "openai:x"
    for bad in ({"route": "yes please"}, {"route_max": "huge"}, {"route_medium": "openai"}):
        with pytest.raises(ConfigError, match="route"):
            load(path, **bad)


def test_tiers_by_vendor_and_no_vendor_without_a_key(monkeypatch):
    anthropic = load(provider="anthropic:claude-haiku-5-5", route="auto")
    assert [s for _, s in anthropic.route_specs()] == [
        "anthropic:claude-haiku-5-5", "anthropic:claude-sonnet-5-6", "anthropic:claude-opus-5-6"]
    mixed = {"provider": LUNA, "route": "auto", "route_strong": "anthropic:claude-opus-5-6"}
    assert load(**mixed).route_specs() == [("small", LUNA), ("medium", TERRA)]
    monkeypatch.setenv("CLAUDE_API_KEY", "test")
    assert load(**mixed).route_specs()[-1] == ("strong", "anthropic:claude-opus-5-6")
    # a vendor without built-in tiers has its own model only
    assert load(provider="ollama:qwen3", route="auto").route_specs() == [("small", "ollama:qwen3")]
    # no usable small tier: the chosen model alone
    assert load(provider=LUNA, route="auto", route_max="small",
                route_small="gemini:x").route_specs() == [("small", LUNA)]


@pytest.mark.parametrize("task", [
    "open notepad", "नोटपैड खोलो", "open VS Code", "close the game", "create a folder called Demo",
    "search for flights to Delhi and then tell me the cheapest", "what is the weather in Surat today",
])
def test_everyday_requests_start_small(task):
    assert starting_tier(task) == "small"


@pytest.mark.parametrize("task", [
    "write a python script that renames my photos", "make a snake game", "एक गेम बनाओ",
    "open the report and then copy the table, then mail it", "1. open a\n2. copy b\n3. paste c",
])
def test_multi_step_and_code_requests_start_medium(task):
    assert starting_tier(task) == "medium"


def test_ceiling_holds_through_repeated_failure(tmp_path):
    config = load(provider=LUNA, route="auto", route_max="small")
    small = Scripted(LUNA, "no idea")
    model = TieredModel([small], [t for t, _ in config.route_specs()], task="write a python script")
    run_agent(model, tmp_path)
    assert names(model) == [(LUNA, 15)]  # the turn limit, all on the small model


def test_unusable_reply_moves_up_one_tier_and_keeps_the_conversation(tmp_path):
    model, (small, medium, strong) = tiered(small=["I cannot"], medium=['write "ok.txt" <<EOF\nx\nEOF\ndone "ok"'])
    result = run_agent(model, tmp_path)
    assert result.done and names(model) == [(LUNA, 1), (TERRA, 1)] and not strong.seen
    assert [m.role for m in medium.seen[0]] == ["system", "user", "assistant", "user"]
    assert result.cost_inr == pytest.approx(cost_inr(LUNA, 1000, 100, 50) + cost_inr(TERRA, 1000, 100, 50))
    assert result.input_tokens == 2000 and model.name == TERRA
    stats = model.report[0]
    assert (stats.input_tokens, stats.output_tokens, stats.cached_tokens) == (1000, 100, 50)
    assert stats.cost_inr == pytest.approx(cost_inr(LUNA, 1000, 100, 50)) and stats.ms >= 0


def test_empty_replies_reach_the_strong_tier_one_step_at_a_time(tmp_path):
    model, _ = tiered(small=[""], medium=[""], strong=['write "ok.txt" <<EOF\nx\nEOF\ndone "ok"'])
    assert run_agent(model, tmp_path).done
    assert names(model) == [(LUNA, 1), (TERRA, 1), (ASTRA, 1)]


def test_repeated_step_moves_up_before_the_agent_gives_up(tmp_path):
    model, _ = tiered(small=['tree "."'], medium=['done "ok"'])
    assert run_agent(model, tmp_path).done
    assert names(model) == [(LUNA, 2), (TERRA, 1)]


def results(*bodies):
    messages = [Message("system", "s"), Message("user", "t")]
    for i, body in enumerate(bodies):
        messages += [Message("assistant", f"run \"c{i}\""), Message("user", f"Results:\n\n[1] run \"c{i}\"\n{body}")]
    return messages


def test_failed_actions_twice_move_up_and_the_new_model_gets_two_tries():
    model, (small, medium, strong) = tiered()
    collect(model, results("exit 1\nnot found"))
    collect(model, results("exit 1\nnot found", "exit 0\nfine"))
    assert not medium.seen
    failing = ["exit 1\nnot found", "could not do it on screen: nothing there"]
    collect(model, results(*failing))
    assert model.name == TERRA
    collect(model, results(*failing, "exit 2"))  # its first failure
    assert model.name == TERRA and not strong.seen
    collect(model, results(*failing, "exit 2", "exit 2"))
    assert model.name == ASTRA
    assert collect(model, [Message("user", "next")]) and model.name == LUNA  # a new conversation


def test_a_refusal_by_the_user_is_not_a_failure():
    model, _ = tiered()
    collect(model, results("the user said no; do not run it.", "the user said no; do not run it."))
    assert model.name == LUNA


def test_a_higher_model_that_cannot_answer_hands_back():
    model, (small, medium, _) = tiered(task="write a python script")
    medium.error = "HTTP 404: no such model"
    assert collect(model, [Message("user", "write a python script")]) == 'done "ok"'
    assert model.name == LUNA and model.report[0].cost_inr == 0.0
    collect(model, results("exit 1", "exit 1"))
    assert len(medium.seen) == 1  # not tried again in this task
    assert model.turn_cost_inr == pytest.approx(cost_inr(LUNA, 1000, 100, 50))


def test_a_started_reply_is_never_asked_again():
    model, (small, medium, _) = tiered(task="make a snake game")
    medium.error, medium.say_first = "network problem", True
    with pytest.raises(ModelError):
        collect(model, [Message("user", "make a snake game")])
    assert not small.seen and len(medium.seen) == 1 and model.turn_cost_inr is None


def test_warmed_model_is_reused(monkeypatch):
    warmed = Scripted(LUNA)
    monkeypatch.setattr(llm, "get_model", lambda spec, config: Scripted(spec))
    model = get_task_model(load(provider=LUNA, route="auto"), "open notepad", warmed=warmed)
    assert model.models[0] is warmed and model.tier == "small"


def test_new_prices_and_doctor(capsys, monkeypatch):
    for spec, price in ((ASTRA, (8.0, 40.0, 0.4)), ("anthropic:claude-sonnet-5-6", (2.0, 10.0, 0.1)),
                        ("anthropic:claude-opus-5-6", (4.0, 20.0, 0.2))):
        found = lookup_price(spec)
        assert (found.input_per_m, found.output_per_m, found.cached_per_m) == price
    monkeypatch.setenv("FLITLI_PROVIDER", LUNA)
    monkeypatch.setenv("FLITLI_ROUTE", "auto")
    monkeypatch.setenv("FLITLI_ROUTE_MAX", "small")
    assert cli.main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "up to small" in out and "gpt-6.3-astra  (not used: above route_max = small)" in out


@pytest.mark.parametrize("model", ["claude-sonnet-5-6", "claude-opus-5-6"])
def test_claude_5_6_is_not_told_to_disable_thinking(model, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    adapter = get_model(f"anthropic:{model}", load())
    assert adapter.reasoning_steps() == [{"output_config": {"effort": "low"}}, {}]


class SSE(socketserver.BaseRequestHandler):
    """A slow event stream, served from another thread."""

    def handle(self):
        self.request.recv(65536)
        parts = [b'data: {"choices":[{"delta":{"content":"a"}}]}\n\n'] * 20 + [b"data: [DONE]\n\n"]
        with contextlib.suppress(OSError):
            self.request.sendall(b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\n"
                                 b"transfer-encoding: chunked\r\n\r\n")
            for part in parts:
                self.request.sendall(b"%x\r\n%s\r\n" % (len(part), part))
                time.sleep(0.002)
            self.request.sendall(b"0\r\n\r\n")


@pytest.mark.parametrize("how", ["close", "cancel", "full"])
def test_a_stopped_stream_leaves_no_reader_behind(how, caplog, recwarn):
    """A real local socket, so httpx's whole chain of readers is in play."""

    async def main(port):
        config = load(base_urls={"local": f"http://127.0.0.1:{port}/v1"})
        async with httpx.AsyncClient(trust_env=False) as client:
            stream = get_model("local:x", config, client=client).stream([Message("user", "hi")])
            if how == "close":
                await stream.__anext__()
                await stream.aclose()
                return

            async def read():
                async for _ in stream:
                    pass

            task = asyncio.create_task(read())
            if how == "cancel":
                await asyncio.sleep(0.01)
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), SSE) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(main(server.server_address[1]))  # stopped, not shut down
        finally:
            loop.close()
            server.shutdown()
    gc.collect()
    left = [str(w.message) for w in recwarn if "never awaited" in str(w.message)]
    assert not left and "Task was destroyed" not in caplog.text


def test_launcher_routes_at_the_small_ceiling():
    from main import live_args

    def settings(*args):
        parsed = cli.build_parser().parse_args(live_args(args))
        return load(provider=parsed.provider, **cli._route_args(parsed))

    assert settings().route_specs() == [("small", LUNA)]
    assert settings("--route-max", "strong").route_specs()[-1] == ("strong", ASTRA)
    assert not settings("--provider", "openai:gpt-6.1-sol").route  # a chosen model is used as it is


def test_earlier_tasks_do_not_make_a_small_request_medium():
    from flitli.lanes import with_context
    from flitli.llm.tiers import starting_tier

    history = [("Create a python script and then run it and then email the result", "done")]
    assert starting_tier(with_context("Open Notepad", history)) == "small"
    assert starting_tier(with_context("Write a python game", [("Open Notepad", "done")])) == "medium"
    cut = 'Open Notepad\n\n(The user said this while you were speaking a reply during an earlier task, "write a game".)'
    assert starting_tier(cut) == "small"
