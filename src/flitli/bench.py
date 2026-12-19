"""`flitli doctor --speed`: how long the slow parts of one task take here.

Times one short model call (the only call that leaves this computer), one
read of the front window's controls (Windows) and one screenshot. Nothing is
clicked, typed or sent anywhere else; the screenshot stays in memory.
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from importlib import resources
from pathlib import Path
from typing import Callable

from .config import Config

PROMPT = "Reply with the single word: ok"
SLOW_MS = {"model": 1500, "elements": 400, "screenshot": 300}  # past these a part feels slow
TIPS = {
    "model": "Try a faster model or one closer to you (--provider), or check your connection.",
    "elements": "The front app has a very large control tree; a simpler window reads faster.",
    "screenshot": "A smaller or single screen is faster to capture.",
}
LABELS = {"model": "model reply (1 short call)", "first_word": "  first word of reply",
          "elements": "read on-screen controls", "screenshot": "one screenshot"}


@dataclass
class Row:
    part: str  # model, first_word, elements, screenshot
    ms: float | None  # None when skipped or failed
    status: str  # "ok", "skipped: why" or "failed: why"


def timed(part: str, fn: Callable[[], object]) -> Row:
    start = time.perf_counter()
    try:
        fn()
    except Skip as why:
        return Row(part, None, f"skipped: {why}")
    except Exception as exc:
        from .cli import friendly

        return Row(part, None, f"failed: {friendly(exc)}")
    return Row(part, (time.perf_counter() - start) * 1000, "ok")


class Skip(Exception):
    """This part can't run here (not an error)."""


def model_rows(cfg: Config, model=None) -> list[Row]:
    """One short model call: total time and time to the first word."""
    from .llm import Message, get_model

    first: list[float] = []

    async def call() -> None:
        m = model if model is not None else get_model(cfg.model_spec(), cfg)
        start = time.perf_counter()
        async for _ in m.stream([Message("user", PROMPT)], max_tokens=16):
            if not first:
                first.append((time.perf_counter() - start) * 1000)

    row = timed("model", lambda: asyncio.run(call()))
    if row.status != "ok":
        return [row]
    return [row, Row("first_word", first[0] if first else None, "ok" if first else "failed: no reply")]


def read_elements() -> None:  # pragma: no cover - needs Windows
    if sys.platform != "win32":
        raise Skip("reading app controls works on Windows")
    try:
        import comtypes  # noqa: F401
    except ImportError:
        raise Skip('needs the screen extra: pip install -e ".[screen]"') from None
    from .screen.elements import Reader

    Reader().snapshot()


def screenshot(fmt: str = "jpeg") -> None:  # pragma: no cover - needs a screen
    try:
        import mss  # noqa: F401
        import PIL  # noqa: F401
    except ImportError:
        raise Skip('needs the screen extra: pip install -e ".[screen]"') from None
    from .screen import capture

    capture.take(fmt=fmt)


def run(cfg: Config, model=None, elements: Callable[[], None] | None = None,
        shot: Callable[[], None] | None = None) -> list[Row]:
    return [*model_rows(cfg, model), timed("elements", elements or read_elements),
            timed("screenshot", shot or (lambda: screenshot(cfg.screenshot_format)))]


def verdict(rows: list[Row]) -> str:
    """One plain sentence about the slowest part."""
    measured = [r for r in rows if r.ms is not None and r.part in SLOW_MS]
    if not measured:
        return "Nothing could be timed; see the reasons above."
    worst = max(measured, key=lambda r: r.ms or 0.0)
    name = LABELS[worst.part].split(" (")[0]
    if (worst.ms or 0.0) < SLOW_MS[worst.part]:
        return f"All good: the slowest part is {name} at {worst.ms:.0f} ms, which is quick."
    return f"The slowest part is {name} at {worst.ms:.0f} ms. {TIPS[worst.part]}"


def report(rows: list[Row], model_name: str = "") -> str:
    lines = ["Speed check: makes one small model call" + (f" to {model_name}" if model_name else "")
             + "; nothing is clicked or typed.", ""]
    for r in rows:
        ms = f"{r.ms:8.0f} ms" if r.ms is not None else " " * 11
        lines.append(f"  {LABELS[r.part]:<28}{ms}  {'' if r.status == 'ok' else r.status}".rstrip())
    lines += ["", verdict(rows)]
    return "\n".join(lines)


def as_json(rows: list[Row], model_name: str = "") -> str:
    return json.dumps({"model": model_name, "model_calls_at_most": 1, "parts": [asdict(r) for r in rows],
                       "verdict": verdict(rows)}, ensure_ascii=False)


def main(cfg: Config, use_json: bool = False) -> int:
    try:
        model_name = cfg.model_spec()
    except Exception:
        model_name = ""
    rows = run(cfg)
    print(as_json(rows, model_name) if use_json else report(rows, model_name))
    return 0 if all(not r.status.startswith("failed") for r in rows) else 1


# --------------------------------------------------------- step suite bench
@dataclass
class StepTiming:
    task: str
    step: int
    speech_s: float = 0.0
    plan_s: float = 0.0
    model_s: float = 0.0
    ui_read_s: float = 0.0
    action_s: float = 0.0
    total_s: float = 0.0
    declined: bool = False


def load_tasks(path: str | Path | None = None) -> list[dict]:
    """Load benchmark tasks from `path` or the bundled bench_tasks.json."""
    if path is not None:
        raw = Path(path).read_text(encoding="utf-8")
    else:
        raw = (resources.files("flitli") / "data" / "bench_tasks.json").read_text(encoding="utf-8")
    data = json.loads(raw)
    if not isinstance(data, list) or not data:
        raise ValueError("benchmark task list must be a non-empty JSON array")
    return data


def percentile(values: list[float], p: float) -> float:
    """Compute the p-th percentile (0-100) using linear interpolation."""
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * (max(0.0, min(100.0, p)) / 100.0)
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    frac = pos - lo
    return ordered[lo] * (1.0 - frac) + ordered[hi] * frac


def summarize_steps(steps: list[StepTiming]) -> dict:
    totals = [s.total_s for s in steps]
    n = len(steps) or 1
    return {
        "count": len(steps),
        "median_s": round(percentile(totals, 50.0), 6),
        "p90_s": round(percentile(totals, 90.0), 6),
        "avg_speech_s": round(sum(s.speech_s for s in steps) / n, 6),
        "avg_plan_s": round(sum(s.plan_s for s in steps) / n, 6),
        "avg_model_s": round(sum(s.model_s for s in steps) / n, 6),
        "avg_ui_read_s": round(sum(s.ui_read_s for s in steps) / n, 6),
        "avg_action_s": round(sum(s.action_s for s in steps) / n, 6),
        "declined": sum(1 for s in steps if s.declined),
    }


class _TimedProvider:
    """Wraps a model adapter to record wall time per stream() call."""

    def __init__(self, inner):
        self.inner = inner
        self.last_model_s: float = 0.0

    @property
    def name(self) -> str:
        return getattr(self.inner, "name", "unknown")

    @property
    def usage(self):
        return getattr(self.inner, "usage", None)

    async def stream(self, messages, max_tokens: int = 1500):
        start = time.perf_counter()
        try:
            async for chunk in self.inner.stream(messages, max_tokens=max_tokens):
                yield chunk
        finally:
            self.last_model_s = time.perf_counter() - start


def run_suite(
    cfg: Config,
    tasks: list[dict] | None = None,
    *,
    dry_run: bool = False,
    model_factory: Callable[[dict], object] | None = None,
    stt_fn: Callable[[dict], str] | None = None,
    ui_read_fn: Callable[[], None] | None = None,
) -> dict:
    """Run the benchmark task suite and record per-step stage timings."""
    from .hands import agent as agent_mod
    from .hands.filetree import FileTree
    from .llm import Fake, get_model
    from .llm.base import scrub

    items = tasks if tasks is not None else load_tasks()
    recorded: list[StepTiming] = []
    declined_prompts: list[str] = []
    model_label = "fake:dry-run" if dry_run else ""
    if not dry_run and model_factory is None:
        model_label = cfg.model_spec()

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        tree = FileTree(root / "data", [root])

        for item in items:
            task_name = str(item.get("name") or item.get("task") or "task")
            task_text = str(item.get("task") or "")
            speech_s = 0.0
            if item.get("speech"):
                t0 = time.perf_counter()
                if stt_fn is not None:
                    task_text = stt_fn(item) or task_text
                speech_s = time.perf_counter() - t0

            if model_factory is not None:
                raw_model = model_factory(item)
            elif dry_run:
                raw_model = Fake(replies=list(item.get("fake_replies") or ['done "ok"']))
            else:
                raw_model = get_model(cfg.model_spec(), cfg)
            if not model_label:
                model_label = getattr(raw_model, "name", "custom")

            timed_provider = _TimedProvider(raw_model)

            t_plan = time.perf_counter()
            step_counter = 0
            turn_action_index = 0
            step_declined = False

            def gui_hook(goal: str) -> str:
                if dry_run:
                    return "dry-run ui step"
                return "ok"

            def confirm_hook(question: str) -> bool:
                nonlocal step_declined
                step_declined = True
                declined_prompts.append(question)
                return False

            hooks = agent_mod.Hooks(
                confirm=confirm_hook,
                say=lambda _: None,
                gui=gui_hook,
            )

            class _TimedAgent(agent_mod.DoAgent):
                def execute(self, action):
                    nonlocal step_counter, turn_action_index, step_declined
                    step_counter += 1
                    step_speech = speech_s if step_counter == 1 else 0.0
                    step_plan = init_plan_s if step_counter == 1 else 0.0
                    step_model = timed_provider.last_model_s if turn_action_index == 0 else 0.0
                    turn_action_index += 1

                    ui_s = 0.0
                    if action.verb == "gui":
                        u0 = time.perf_counter()
                        if ui_read_fn is not None:
                            ui_read_fn()
                        elif not dry_run:
                            read_elements()
                        ui_s = time.perf_counter() - u0

                    step_declined = False
                    a0 = time.perf_counter()
                    result = super().execute(action)
                    action_s = time.perf_counter() - a0
                    total_s = step_speech + step_plan + step_model + ui_s + action_s
                    recorded.append(StepTiming(
                        task=task_name,
                        step=step_counter,
                        speech_s=round(step_speech, 6),
                        plan_s=round(step_plan, 6),
                        model_s=round(step_model, 6),
                        ui_read_s=round(ui_s, 6),
                        action_s=round(action_s, 6),
                        total_s=round(total_s, 6),
                        declined=step_declined,
                    ))
                    return result

            step_agent = _TimedAgent(
                timed_provider,
                hooks,
                str(root / "data"),
                language=str(item.get("language") or "en"),
                cwd=str(root),
                tree=tree,
            )
            init_plan_s = time.perf_counter() - t_plan

            async def _run_one():
                orig_stream = timed_provider.stream

                async def tracked_stream(messages, max_tokens: int = 1500):
                    nonlocal turn_action_index
                    turn_action_index = 0
                    async for c in orig_stream(messages, max_tokens=max_tokens):
                        yield c

                timed_provider.stream = tracked_stream  # type: ignore[method-assign]
                return await step_agent.run(task_text)

            asyncio.run(_run_one())

    return {
        "model": scrub(model_label),
        "dry_run": dry_run,
        "summary": summarize_steps(recorded),
        "declined_prompts": declined_prompts,
        "steps": [asdict(s) for s in recorded],
    }


def format_bench_table(results: dict) -> str:
    """Format benchmark step timings plus median and p90 seconds per step."""
    summary = results["summary"]
    mode = "dry-run (offline)" if results.get("dry_run") else "live"
    lines = [
        f"Benchmark ({mode}, model: {results.get('model', '')})",
        "",
        f"  {'Task':<16} {'Step':>4}  {'Speech':>8}  {'Plan':>8}  {'Model':>8}  {'UI Read':>8}  {'Action':>8}  {'Total':>8}",
        "  " + "-" * 74,
    ]
    for s in results.get("steps", []):
        lines.append(
            f"  {s['task'][:16]:<16} {s['step']:>4}  "
            f"{s['speech_s']:>7.3f}s  {s['plan_s']:>7.3f}s  {s['model_s']:>7.3f}s  "
            f"{s['ui_read_s']:>7.3f}s  {s['action_s']:>7.3f}s  {s['total_s']:>7.3f}s"
        )
    lines += [
        "",
        f"Steps: {summary['count']}  |  Median: {summary['median_s']:.3f} s/step  |  p90: {summary['p90_s']:.3f} s/step",
    ]
    if summary.get("declined"):
        lines.append(f"Declined confirmations: {summary['declined']} (unsafe actions blocked)")
    return "\n".join(lines)


def compare_runs(before: dict, after: dict) -> str:
    """Compare median and p90 seconds/step between two saved benchmark JSON runs."""
    b = before.get("summary", {})
    a = after.get("summary", {})
    lines = [
        f"Compare: {before.get('model', 'before')} -> {after.get('model', 'after')}",
        "",
    ]
    for label, key in (("Median s/step", "median_s"), ("p90 s/step", "p90_s")):
        v0 = float(b.get(key, 0.0))
        v1 = float(a.get(key, 0.0))
        delta = v1 - v0
        pct = f" ({(delta / v0) * 100:+.1f}%)" if v0 > 0 else ""
        lines.append(f"  {label:<15} {v0:>7.3f} s -> {v1:>7.3f} s  ({delta:+.3f} s{pct})")
    return "\n".join(lines)


def bench_main(
    cfg: Config,
    *,
    dry_run: bool = False,
    tasks_path: str | None = None,
    output_path: str | None = None,
    use_json: bool = False,
    compare_paths: list[str] | None = None,
) -> int:
    if compare_paths:
        before = json.loads(Path(compare_paths[0]).read_text(encoding="utf-8"))
        after = json.loads(Path(compare_paths[1]).read_text(encoding="utf-8"))
        print(compare_runs(before, after))
        return 0
    tasks = load_tasks(tasks_path)
    results = run_suite(cfg, tasks, dry_run=dry_run)
    if output_path:
        out_file = Path(output_path)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(results, indent=2, ensure_ascii=False) if use_json else format_bench_table(results))
    return 0
