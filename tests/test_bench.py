"""Offline timing benchmark tests (`flitli bench`)."""

from __future__ import annotations

import json
import time

import pytest

from flitli import bench, cli
from flitli.config import load
from flitli.llm.fake import Fake


def test_bench_dry_run_cli(tmp_path, capsys):
    out_file = tmp_path / "bench.json"
    code = cli.main(["bench", "--dry-run", "--output", str(out_file)])
    assert code == 0
    stdout = capsys.readouterr().out
    assert "Median:" in stdout and "p90:" in stdout and "s/step" in stdout
    data = json.loads(out_file.read_text(encoding="utf-8"))
    assert data["dry_run"] is True
    assert data["summary"]["count"] >= 5
    assert all("total_s" in s for s in data["steps"])
    serialized = json.dumps(data)
    assert "API_KEY" not in serialized and "screenshot" not in serialized.lower()


def test_bench_known_delays_median_and_p90():
    tasks = [
        {"name": "fast", "task": "t1", "speech": True, "fake_replies": ['done "ok"']},
        {"name": "gui", "task": "t2", "fake_replies": ['gui "click"', 'done "ok"']},
    ]

    class DelayedFake(Fake):
        def __init__(self, delay_s: float, replies: list[str]):
            super().__init__(replies=replies)
            self.delay_s = delay_s

        async def stream(self, messages, max_tokens: int = 1500):
            time.sleep(self.delay_s)
            yield self.replies.pop(0)

    def make_model(item):
        delay = 0.02 if item["name"] == "fast" else 0.04
        return DelayedFake(delay, list(item["fake_replies"]))

    results = bench.run_suite(
        load(None, provider="fake"),
        tasks,
        dry_run=True,
        model_factory=make_model,
        stt_fn=lambda item: (time.sleep(0.01), item["task"])[1],
        ui_read_fn=lambda: time.sleep(0.015),
    )
    steps = results["steps"]
    assert len(steps) == 3
    assert steps[0]["speech_s"] >= 0.008 and steps[0]["model_s"] >= 0.015
    assert steps[1]["ui_read_s"] >= 0.010 and steps[1]["model_s"] >= 0.030
    totals = [s["total_s"] for s in steps]
    assert results["summary"]["median_s"] == pytest.approx(bench.percentile(totals, 50.0), abs=1e-6)
    assert results["summary"]["p90_s"] == pytest.approx(bench.percentile(totals, 90.0), abs=1e-6)


def test_bench_compare_runs(tmp_path, capsys):
    before = tmp_path / "before.json"
    after = tmp_path / "after.json"
    before.write_text(json.dumps({"model": "m1", "summary": {"median_s": 1.0, "p90_s": 2.0}}), encoding="utf-8")
    after.write_text(json.dumps({"model": "m2", "summary": {"median_s": 0.5, "p90_s": 1.5}}), encoding="utf-8")
    assert cli.main(["bench", "--compare", str(before), str(after)]) == 0
    out = capsys.readouterr().out
    assert "1.000 s ->   0.500 s" in out and "-0.500 s (-50.0%)" in out
    assert "2.000 s ->   1.500 s" in out and "-0.500 s (-25.0%)" in out


def test_bench_live_declines_risky_run(monkeypatch):
    from flitli.hands import shell

    ran: list[str] = []
    monkeypatch.setattr(shell, "run", lambda cmd, cwd=None: ran.append(cmd) or shell.ShellResult(cmd, 0, "ok"))

    tasks = [{"name": "risky", "task": "delete important file"}]
    results = bench.run_suite(
        load(None, provider="fake"),
        tasks,
        dry_run=False,
        model_factory=lambda _: Fake(replies=['run "rm important.txt"', 'done "declined"']),
    )
    assert ran == []
    assert results["dry_run"] is False
    assert results["summary"]["declined"] == 1
    assert results["steps"][0]["declined"] is True
    assert len(results["declined_prompts"]) == 1
    assert "rm important.txt" in results["declined_prompts"][0]


# ------------------------------------------------------------ speed and cost per task
class CountingFake(Fake):
    """A fake that reports tokens like a real provider and waits a little."""

    def __init__(self, replies, delay_s=0.0, tokens=(1000, 50), model="demo"):
        super().__init__(model=model, replies=replies)
        self.delay_s, self.tokens = delay_s, tokens

    async def stream(self, messages, max_tokens: int = 1500):
        time.sleep(self.delay_s)
        self.usage.input_tokens, self.usage.output_tokens = self.tokens
        yield self.replies.pop(0) if self.replies else 'done "ok"'


def test_suite_reports_time_tokens_and_cost_per_task(monkeypatch):
    monkeypatch.setenv("FLITLI_INR_PER_USD", "100")
    tasks = [{"name": "two-steps", "task": "t", "fake_replies": ['say "hi"', 'done "ok"']}]

    class Priced(CountingFake):
        @property
        def name(self):
            return "anthropic:claude-haiku-5-5"

    results = bench.run_suite(load(None, provider="fake"), tasks, dry_run=True,
                              model_factory=lambda item: Priced(list(item["fake_replies"]), delay_s=0.01))
    task = results["tasks"][0]
    assert task["model_calls"] == 2 and task["done"] is True
    assert task["input_tokens"] == 2000 and task["output_tokens"] == 100
    assert task["first_word_s"] >= 0.008 and task["total_s"] >= task["model_s"] >= 0.016
    # Haiku 5.5: $0.10 / $0.50 per 1M tokens, at ₹100 a dollar
    assert task["cost_inr"] == pytest.approx((2000 * 0.10 + 100 * 0.50) / 1_000_000 * 100)
    summary = results["summary"]
    assert summary["tasks"] == 1 and summary["model_calls_per_task"] == 2
    assert summary["cost_per_task_inr"] == pytest.approx(task["cost_inr"], abs=1e-6)
    assert results["reasoning"] == "off"
    table = bench.format_bench_table(results)
    assert "Median:" in table and "s/task" in table and "Tokens: 2,000 in / 100 out" in table and "per task" in table


def test_unknown_price_is_named_not_zero():
    tasks = [{"name": "t", "task": "t", "fake_replies": ['done "ok"']}]

    class Unpriced(CountingFake):
        @property
        def name(self):
            return "together:some/new-model"

    results = bench.run_suite(load(None, provider="fake"), tasks, dry_run=True,
                              model_factory=lambda item: Unpriced(list(item["fake_replies"])))
    assert results["tasks"][0]["cost_inr"] is None and results["summary"]["cost_inr"] is None
    assert "price unknown" in bench.format_bench_table(results)


def test_bench_compares_providers_and_reasoning_in_one_run(monkeypatch, tmp_path, capsys):
    made = []

    def fake_get_model(spec, cfg, client=None):
        made.append((spec, cfg.reasoning))
        return CountingFake(['done "ok"'], model=spec.split(":", 1)[1])

    monkeypatch.setattr("flitli.llm.get_model", fake_get_model)
    tasks = tmp_path / "tasks.json"
    tasks.write_text(json.dumps([{"name": "one", "task": "say hi"}]), encoding="utf-8")
    out_file = tmp_path / "runs.json"
    code = cli.main(["bench", "--tasks", str(tasks), "--provider", "fake:a", "--provider", "fake:b",
                     "--reasoning", "off", "--reasoning", "default", "-o", str(out_file)])
    assert code == 0
    assert made == [("fake:a", "off"), ("fake:a", "default"), ("fake:b", "off"), ("fake:b", "default")]
    text = capsys.readouterr().out
    assert "Compare" in text and "Fastest:" in text and text.count("fake:a") >= 2
    data = json.loads(out_file.read_text(encoding="utf-8"))
    assert [(r["model"], r["reasoning"]) for r in data["runs"]] == [
        ("fake:a", "off"), ("fake:a", "default"), ("fake:b", "off"), ("fake:b", "default")]
