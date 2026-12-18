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
