from __future__ import annotations

import asyncio

import pytest

from flitli import cli, llm
from flitli.config import ConfigError, load
from flitli.hands.agent import DoAgent, Hooks
from flitli.hands.filetree import FileTree
from flitli.llm import Fake, Message, ModelError, get_task_model
from flitli.llm.pricing import cost_inr
from flitli.live import Live, Turn

MAIN = "anthropic:claude-sonnet-5-5"
FAST = "anthropic:claude-haiku-5-5"


class PricedModel(Fake):
    def __init__(self, name, reply, failure=None):
        super().__init__(replies=[reply])
        self.spec = name
        self.failure = failure

    @property
    def name(self):
        return self.spec

    async def stream(self, messages, max_tokens=1500):
        self.seen.append(list(messages))
        self.usage.input_tokens = 1000
        self.usage.output_tokens = 100
        self.usage.cached_tokens = 50
        if self.failure == "before":
            raise ModelError("network problem")
        yield self.replies[0]
        if self.failure == "after":
            raise ModelError("network problem")


def test_configuration_is_explicit_and_same_vendor(tmp_path, monkeypatch):
    assert load(provider=MAIN).model_candidates("open notepad") == [MAIN]
    config = load(provider=MAIN, task_fast=FAST)
    for task in ("open notepad", "नोटपैड खोलो", "નોટપેડ ખોલો", "नोटपॅड उघडा"):
        assert config.model_candidates(task) == [FAST, MAIN]
    for task in ("open notepad and then write the report", "नोटपैड खोलो और फिर लिखो"):
        assert config.model_candidates(task) == [MAIN]
    assert load(provider=MAIN, task_fast=FAST, reasoning="high").model_candidates("hi") == [MAIN]
    assert load(provider=MAIN, task_fast="claude:claude-haiku-5-5").model_candidates("hi") == [FAST, MAIN]
    for provider, fast in ((None, FAST), (MAIN, "openai:gpt-5-mini"), (MAIN, "anthropic")):
        with pytest.raises(ConfigError, match="task_fast"):
            load(provider=provider, task_fast=fast)

    path = tmp_path / "config.toml"
    path.write_text(f'provider = "{MAIN}"\ntask_fast = "{FAST}"\n', encoding="utf-8")
    assert load(path).task_fast == FAST
    monkeypatch.setenv("FLITLI_TASK_FAST", MAIN)
    assert load(path).model_candidates("hi") == [MAIN]
    assert load(path, task_fast=FAST).model_candidates("hi") == [FAST, MAIN]

    for command in ("do", "live"):
        args = cli.build_parser().parse_args([command, "--provider", MAIN, "--task-fast", FAST])
        assert args.task_fast == FAST


def route(monkeypatch, fast, main, task="open notepad"):
    monkeypatch.setattr(llm, "get_model", lambda spec, config: {FAST: fast, MAIN: main}[spec])
    return get_task_model(load(provider=MAIN, task_fast=FAST), task)


def run_agent(model, tmp_path, task="open notepad"):
    agent = DoAgent(model, Hooks(confirm=lambda _: False, say=lambda _: None), str(tmp_path / "data"),
                    cwd=str(tmp_path), tree=FileTree(tmp_path / "data", [tmp_path]))
    return asyncio.run(agent.run(task))


def test_first_turn_cost_and_followup_cost_are_priced_by_their_models(monkeypatch, tmp_path):
    fast = PricedModel(FAST, 'say "hello"')
    main = PricedModel(MAIN, 'done "finished"')
    result = run_agent(route(monkeypatch, fast, main), tmp_path)
    assert result.done and len(fast.seen) == len(main.seen) == 1
    assert result.cost_inr == pytest.approx(cost_inr(FAST, 1000, 100, 50) + cost_inr(MAIN, 1000, 100, 50))


def test_pre_output_failure_uses_same_provider_and_both_costs(monkeypatch, tmp_path):
    fast = PricedModel(FAST, "unused", failure="before")
    main = PricedModel(MAIN, 'done "finished"')
    result = run_agent(route(monkeypatch, fast, main), tmp_path)
    assert result.done and len(fast.seen) == len(main.seen) == 1
    assert result.cost_inr == pytest.approx(cost_inr(FAST, 1000, 100, 50) + cost_inr(MAIN, 1000, 100, 50))
    assert result.input_tokens == 2000 and result.output_tokens == 200 and result.cached_tokens == 100


def test_partial_answer_never_replays_and_image_uses_main(monkeypatch):
    fast = PricedModel(FAST, "partial", failure="after")
    main = PricedModel(MAIN, 'done "finished"')

    async def collect(model, message):
        return [chunk async for chunk in model.stream([message])]

    model = route(monkeypatch, fast, main)
    with pytest.raises(ModelError):
        asyncio.run(collect(model, Message("user", "open notepad")))
    assert len(fast.seen) == 1 and not main.seen
    model = route(monkeypatch, fast, main)
    asyncio.run(collect(model, Message("user", "open notepad", [b"image"])))
    assert len(fast.seen) == len(main.seen) == 1


def test_unknown_usage_is_visible_in_task_cost(monkeypatch, tmp_path):
    class Unreported(PricedModel):
        async def stream(self, messages, max_tokens=1500):
            raise ModelError("network problem")
            yield  # async generator

    fast = Unreported(FAST, "unused")
    main = PricedModel(MAIN, 'done "finished"')
    result = run_agent(route(monkeypatch, fast, main), tmp_path)
    assert result.done and result.cost_inr is None and "model" in result.cost_missing


def test_live_doer_uses_the_fast_model(monkeypatch, tmp_path):
    fast = PricedModel(FAST, 'done "finished"')
    main = PricedModel(MAIN, 'done "main"')
    monkeypatch.setattr(llm, "get_model", lambda spec, config: {FAST: fast, MAIN: main}[spec])
    config = load(provider=MAIN, task_fast=FAST, language="en", translate="no", lanes=False)
    events = []
    live = Live(config, events.append, speak=False, cwd=str(tmp_path), screen=False, lanes=False)
    live.turn = Turn(start=0.0)
    live._run_doer("open notepad", "en", lanes=None)
    assert live.turn.doer.done and len(fast.seen) == 1 and not main.seen


def test_cli_do_uses_the_fast_model(monkeypatch, tmp_path, capsys):
    fast = PricedModel(FAST, 'done "finished"')
    main = PricedModel(MAIN, 'done "main"')
    monkeypatch.setattr(llm, "get_model", lambda spec, config: {FAST: fast, MAIN: main}[spec])
    assert cli.main(["do", "--provider", MAIN, "--task-fast", FAST, "--no-screen", "--no-translate",
                     "--cwd", str(tmp_path), "open notepad"]) == 0
    assert len(fast.seen) == 1 and not main.seen
    assert "finished" in capsys.readouterr().out


def test_task_fast_keeps_conversation_on_primary(monkeypatch):
    from flitli.config import Config
    from flitli.voice.talker import make_talker
    monkeypatch.setenv("SARVAM_API_KEY", "test")
    cfg = Config(provider="ollama:primary", task_fast="ollama:small")
    assert make_talker(cfg, "gu", "sarvam").model.name == "ollama:primary"
