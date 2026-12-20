"""One speed setting (#130): what fast, balanced and smart set, hand-set
values winning, the prompt-cache switch, which model answered each reply,
and flitli bench comparing the three. Offline."""

from __future__ import annotations

import sys
import types

import pytest

from flitli import bench, cli
from flitli.config import SPEED_TABLE, SPEEDS, ConfigError, load
from flitli.llm import Router, get_model
from flitli.llm.base import Message
from flitli.llm.fake import Fake
from flitli.screen.watch import QUIET_S, Watcher
from flitli.ui import effects as fx


@pytest.fixture
def keys(monkeypatch):
    for env in ("ANTHROPIC_API_KEY", "CLAUDE_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "SARVAM_API_KEY",
                "OPENAI_API_KEY", "FLITLI_PROVIDER", "FLITLI_SCREEN", "FLITLI_REASONING", "FLITLI_SPEED",
                "FLITLI_SCREEN_FAST", "FLITLI_PROMPT_CACHE"):
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setenv("FLITLI_CONFIG", "/nonexistent/flitli.toml")

    def use(*names):
        for name in names:
            monkeypatch.setenv(name, "x")
    return use


@pytest.mark.parametrize("speed,brain,reasoning,settle,quiet,flight", [
    ("fast", "anthropic:claude-haiku-5-5", "off", 0.4, 0.2, 0.6),
    ("balanced", "anthropic:claude-haiku-5-5", "off", 0.7, 0.35, 1.0),
    ("smart", "anthropic:claude-sonnet-5-5", "medium", 0.9, 0.5, 1.0),
])
def test_each_speed_sets_model_thinking_and_pace(keys, speed, brain, reasoning, settle, quiet, flight):
    keys("ANTHROPIC_API_KEY")
    cfg = load(speed=speed)
    assert cfg.speed == speed and cfg.model_spec() == brain and cfg.screen_spec() == brain
    assert cfg.reasoning == reasoning
    pace = cfg.speed_settings()
    assert (pace.settle_s, pace.quiet_s, pace.flight) == (settle, quiet, flight)


def test_balanced_is_the_default_and_matches_today(keys):
    keys("ANTHROPIC_API_KEY")
    cfg = load()
    assert cfg.speed == "balanced" and cfg.reasoning == "off" and cfg.screen_fast_spec() == ""
    assert cfg.model_spec() == "anthropic:claude-haiku-5-5"
    assert SPEED_TABLE["balanced"].settle_s == 0.7 and SPEED_TABLE["balanced"].quiet_s == QUIET_S


def test_fast_routes_routine_screen_steps_to_a_small_model_when_there_is_one(keys):
    keys("GEMINI_API_KEY")
    assert load(speed="fast").screen_fast_spec() == "gemini:gemini-2.5-flash"
    assert load(speed="balanced").screen_fast_spec() == ""
    assert load(speed="smart").screen_fast_spec() == ""
    keys("ANTHROPIC_API_KEY")  # Claude's screen model is already the small one
    assert load(speed="fast").screen_fast_spec() == ""


def test_hand_set_values_win_over_the_speed(keys, monkeypatch):
    keys("ANTHROPIC_API_KEY", "GEMINI_API_KEY")
    cfg = load(speed="smart", provider="gemini:gemini-3.5-flash", reasoning="off", screen="anthropic:claude-haiku-5-5")
    assert cfg.model_spec() == "gemini:gemini-3.5-flash" and cfg.reasoning == "off"
    assert cfg.screen_spec() == "anthropic:claude-haiku-5-5"
    monkeypatch.setenv("FLITLI_REASONING", "high")
    assert load(speed="fast").reasoning == "high"
    monkeypatch.delenv("FLITLI_REASONING")
    assert load(speed="fast", screen_fast="anthropic:claude-haiku-4-5").screen_fast_spec() == "anthropic:claude-haiku-4-5"
    # with_speed (flitli bench) keeps what was set by hand
    assert load(reasoning="low").with_speed("smart").reasoning == "low"
    assert load().with_speed("smart").reasoning == "medium"
    with pytest.raises(ConfigError):
        load().with_speed("turbo")


def test_speed_from_env_file_and_flags(keys, monkeypatch, tmp_path):
    keys("ANTHROPIC_API_KEY")
    monkeypatch.setenv("FLITLI_SPEED", "Fast")
    assert load().speed == "fast"
    monkeypatch.setenv("FLITLI_SPEED", "turbo")
    with pytest.raises(ConfigError):
        load()
    monkeypatch.delenv("FLITLI_SPEED")
    f = tmp_path / "config.toml"
    f.write_text('speed = "smart"\nprompt_cache = false\n', encoding="utf-8")
    cfg = load(str(f))
    assert cfg.speed == "smart" and cfg.prompt_cache is False
    parser = cli.build_parser()
    assert parser.parse_args(["do", "--speed", "fast", "hi"]).speed == "fast"
    assert parser.parse_args(["live", "--speed", "smart"]).speed == "smart"
    assert parser.parse_args(["bench", "--speed", "fast", "--speed", "smart"]).speed == ["fast", "smart"]
    assert SPEEDS == ("fast", "balanced", "smart")


def test_prompt_cache_switch(keys):
    keys("ANTHROPIC_API_KEY", "OPENAI_API_KEY")
    long = [Message("system", "rules " * 2000), Message("user", "a"), Message("assistant", "b"), Message("user", "c")]
    on = get_model("anthropic:claude-haiku-5-5", load()).payload(long, 100)
    off = get_model("anthropic:claude-haiku-5-5", load(prompt_cache=False)).payload(long, 100)
    assert "cache_control" in str(on) and "cache_control" not in str(off)
    on = get_model("openai:gpt-5-mini", load()).payload(long, 100)
    off = get_model("openai:gpt-5-mini", load(prompt_cache=False)).payload(long, 100)
    assert "prompt_cache_key" in on and "prompt_cache_key" not in off


def test_the_router_logs_which_model_answered_and_cache_hits():
    import asyncio

    fast, strong = Fake("small", replies=["a", "b"]), Fake("big", replies=["c"])
    fast.usage.cached_tokens = 0
    r = Router(fast=fast, strong=strong)

    async def go():
        async for _ in r.stream([Message("user", "x")]):
            pass
        strong.usage.cached_tokens = 900
        async for _ in r.stream([Message("user", "y")], hard=True):
            pass

    asyncio.run(go())
    assert r.answers == [("fake:small", 0), ("fake:big", 900)]


def test_bench_compares_the_three_speeds(keys, capsys):
    tasks = [{"name": "t1", "task": "make a note", "fake_replies": ['done "ok"']},
             {"name": "t2", "task": "open a folder", "fake_replies": ['done "ok"']}]
    runs = [bench.run_suite(c, tasks, dry_run=True)
            for c in bench.combos(load(provider="fake"), None, None, list(SPEEDS), fill=False)]
    assert [r["speed"] for r in runs] == ["fast", "balanced", "smart"]
    assert [r["reasoning"] for r in runs] == ["off", "off", "medium"]
    s = runs[0]["summary"]
    assert s["models"] == {"fake:demo": 2} and s["cache_hits"] == 0 and s["done"] == 2
    table = bench.compare_many(runs)
    assert "fast" in table and "smart" in table and "2/2" in table
    assert "Answered by: fake:demo x2" in bench.format_bench_table(runs[0])


def test_bench_counts_cache_hits_per_reply():
    class Cached(Fake):
        async def stream(self, messages, max_tokens=1500):
            self.usage.cached_tokens = 500
            async for chunk in super().stream(messages, max_tokens):
                yield chunk

    results = bench.run_suite(load(provider="fake"), [{"name": "t", "task": "x"}],
                              model_factory=lambda item: Cached(replies=['done "ok"']))
    assert results["summary"]["cache_hits"] == 1 and results["tasks"][0]["models"] == {"fake:demo": 1}


def test_pointer_pace_and_watcher_quiet_time(monkeypatch):
    assert fx.flight_ms((0, 0), (0, 0)) == 260
    assert fx.flight_ms((0, 0), (0, 0), scale=0.6) == 156
    monkeypatch.setattr(fx, "FLIGHT_SCALE", 0.6)
    assert fx.flight_ms((0, 0), (9999, 0)) == 420
    assert Watcher(grab=lambda: None).quiet_s == QUIET_S
    assert Watcher(grab=lambda: None, quiet_s=0.2).quiet_s == 0.2


def test_doctor_shows_the_speed(keys, monkeypatch, capsys):
    keys("ANTHROPIC_API_KEY")
    monkeypatch.setitem(sys.modules, "sounddevice", types.ModuleType("sounddevice"))
    monkeypatch.setenv("FLITLI_SPEED", "smart")
    assert cli.main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "Speed: smart" in out and "reasoning medium" in out and "Prompt cache: on" in out
