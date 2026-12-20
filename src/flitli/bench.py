"""`flitli doctor --speed`: how long the slow parts of one task take here.

Times one short model call (the only call that leaves this computer), one
read of the front window's controls (Windows) and one screenshot. Nothing is
clicked, typed or sent anywhere else; the screenshot stays in memory.

With several `--provider` (and `--reasoning`) values it times each model the
same way and compares them: time to the first word, total time, tokens and
cost of the call. `flitli bench` does the same for whole tasks.
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field, replace
from importlib import resources
from pathlib import Path
from statistics import median
from typing import Callable

from .config import Config

PROMPT = "Reply with the single word: ok"
PROMPT_TOKENS = 64  # room for a model that thinks first to still answer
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


@dataclass
class ModelCheck:
    """One model's short call: how fast and how much."""

    spec: str
    reasoning: str = ""
    first_word_ms: float | None = None  # time to the first word of the reply
    total_ms: float | None = None  # time to the whole reply
    input_tokens: int = 0
    output_tokens: int = 0
    cost_inr: float | None = None  # one call; None when the price is not known
    status: str = "ok"
    runs: int = 1


def check_model(cfg: Config, model=None, runs: int = 1) -> ModelCheck:
    """Time `runs` short calls to the configured model (or `model`); the
    times are the median of the runs, tokens and cost those of one call."""
    from .llm import Message, get_model
    from .llm.pricing import cost_inr

    try:
        spec = getattr(model, "name", "") if model is not None else cfg.model_spec()
    except Exception as exc:
        from .cli import friendly

        return ModelCheck("", cfg.reasoning, status=f"failed: {friendly(exc)}")
    check = ModelCheck(spec, cfg.reasoning, runs=max(1, runs))
    firsts: list[float] = []
    totals: list[float] = []

    async def call(m) -> None:
        usage = getattr(m, "usage", None)
        if usage is not None:
            usage.input_tokens = usage.output_tokens = 0
        start = time.perf_counter()
        first = None
        async for chunk in m.stream([Message("user", PROMPT)], max_tokens=PROMPT_TOKENS):
            if first is None and chunk:
                first = (time.perf_counter() - start) * 1000
        totals.append((time.perf_counter() - start) * 1000)
        if first is not None:
            firsts.append(first)

    async def all_runs() -> None:
        m = model if model is not None else get_model(spec, cfg)
        for _ in range(check.runs):
            await call(m)
        usage = getattr(m, "usage", None)
        check.input_tokens = getattr(usage, "input_tokens", 0) or 0
        check.output_tokens = getattr(usage, "output_tokens", 0) or 0

    row = timed("model", lambda: asyncio.run(all_runs()))
    if row.status != "ok":
        check.status = row.status
        return check
    check.total_ms = median(totals)
    check.first_word_ms = median(firsts) if firsts else None
    if not firsts:
        check.status = "failed: no reply"
    check.cost_inr = cost_inr(spec, check.input_tokens, check.output_tokens)
    return check


def rows_of(check: ModelCheck) -> list[Row]:
    if check.total_ms is None:
        return [Row("model", None, check.status)]
    return [Row("model", check.total_ms, "ok"),
            Row("first_word", check.first_word_ms, "ok" if check.first_word_ms is not None else "failed: no reply")]


def model_rows(cfg: Config, model=None) -> list[Row]:
    """One short model call: total time and time to the first word."""
    return rows_of(check_model(cfg, model))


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
    return run_checked(cfg, model, elements, shot)[0]


def run_checked(cfg: Config, model=None, elements: Callable[[], None] | None = None,
                shot: Callable[[], None] | None = None, runs: int = 1) -> tuple[list[Row], ModelCheck]:
    check = check_model(cfg, model, runs)
    return [*rows_of(check), *local_rows(cfg, elements, shot)], check


def local_rows(cfg: Config, elements: Callable[[], None] | None = None,
               shot: Callable[[], None] | None = None) -> list[Row]:
    """The parts that run on this computer: the control read and a screenshot."""
    return [timed("elements", elements or read_elements),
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


def money(cost: float | None) -> str:
    from .llm.pricing import format_inr

    return "price unknown" if cost is None else format_inr(cost)


def report(rows: list[Row], model_name: str = "", check: ModelCheck | None = None) -> str:
    lines = ["Speed check: makes one small model call" + (f" to {model_name}" if model_name else "")
             + "; nothing is clicked or typed.", ""]
    for r in rows:
        ms = f"{r.ms:8.0f} ms" if r.ms is not None else " " * 11
        lines.append(f"  {LABELS[r.part]:<28}{ms}  {'' if r.status == 'ok' else r.status}".rstrip())
    if check is not None and check.total_ms is not None:
        lines.append(f"  {'tokens in / out':<28}{check.input_tokens:>5} / {check.output_tokens:<5}"
                     f"  cost {money(check.cost_inr)}  (reasoning {check.reasoning})")
    lines += ["", verdict(rows)]
    return "\n".join(lines)


def as_json(rows: list[Row], model_name: str = "", check: ModelCheck | None = None) -> str:
    data = {"model": model_name, "model_calls_at_most": 1, "parts": [asdict(r) for r in rows], "verdict": verdict(rows)}
    if check is not None:
        data.update(reasoning=check.reasoning, input_tokens=check.input_tokens, output_tokens=check.output_tokens,
                    cost_inr=check.cost_inr)
    return json.dumps(data, ensure_ascii=False)


def combos(cfg: Config, providers: list[str] | None, reasonings: list[str] | None,
           speeds: list[str] | None = None, fill: bool = True) -> list[Config]:
    """One config per (speed, provider, reasoning) to compare. A speed sets
    the model and reasoning (config.SPEED_TABLE) unless a provider or
    reasoning is given too. With `fill`, each config names its model."""
    out = []
    for speed in speeds or [None]:
        base = cfg.with_speed(speed) if speed else cfg
        for spec in providers or [None]:
            for level in reasonings or [None]:
                c = replace(base, provider=spec or (base.model_spec() if fill else base.provider))
                out.append(replace(c, reasoning=level) if level else c)
    return out


def compare_report(checks: list[ModelCheck], local: list[Row]) -> str:
    """A table of several models: first word, whole reply, tokens and cost."""
    runs = max((c.runs for c in checks), default=1)
    lines = [f"Speed check: {len(checks)} models, one short call each" + (f" (median of {runs})" if runs > 1 else "")
             + "; nothing is clicked or typed.", "",
             f"  {'Model':<36} {'Reasoning':<9} {'First word':>10} {'Total':>9} {'Tokens in/out':>14}  Cost"]
    for c in checks:
        if c.total_ms is None:
            lines.append(f"  {c.spec[:36]:<36} {c.reasoning:<9} {c.status}")
            continue
        first = f"{c.first_word_ms:.0f} ms" if c.first_word_ms is not None else "none"
        lines.append(f"  {c.spec[:36]:<36} {c.reasoning:<9} {first:>10} {c.total_ms:>6.0f} ms "
                     f"{f'{c.input_tokens} / {c.output_tokens}':>14}  {money(c.cost_inr)}")
    for r in local:
        ms = f"{r.ms:.0f} ms" if r.ms is not None else ""
        lines.append(f"  {LABELS[r.part]:<36} {ms:>9}  {'' if r.status == 'ok' else r.status}".rstrip())
    lines += ["", compare_verdict(checks)]
    return "\n".join(lines)


def compare_verdict(checks: list[ModelCheck]) -> str:
    timed_ok = [c for c in checks if c.first_word_ms is not None]
    if not timed_ok:
        return "No model answered; see the reasons above."
    fast = min(timed_ok, key=lambda c: c.first_word_ms or 0.0)
    line = f"Fastest to the first word: {fast.spec} (reasoning {fast.reasoning}) at {fast.first_word_ms:.0f} ms."
    priced = [c for c in timed_ok if c.cost_inr is not None]
    if priced:
        cheap = min(priced, key=lambda c: c.cost_inr or 0.0)
        line += f" Cheapest call: {cheap.spec} (reasoning {cheap.reasoning}) at {money(cheap.cost_inr)}."
    return line


def main(cfg: Config, use_json: bool = False, providers: list[str] | None = None,
         reasonings: list[str] | None = None, runs: int = 1) -> int:
    try:
        configs = combos(cfg, providers, reasonings)
    except Exception:
        configs = []
    if len(configs) <= 1:
        one = configs[0] if configs else cfg
        model_name = one.provider if configs else ""
        rows, check = run_checked(one, runs=runs)
        print(as_json(rows, model_name, check) if use_json else report(rows, model_name, check))
        return 0 if all(not r.status.startswith("failed") for r in rows) else 1
    checks = [check_model(c, runs=runs) for c in configs]
    local = local_rows(cfg)
    if use_json:
        print(json.dumps({"models": [asdict(c) for c in checks], "parts": [asdict(r) for r in local],
                          "verdict": compare_verdict(checks)}, ensure_ascii=False))
    else:
        print(compare_report(checks, local))
    return 0 if any(c.status == "ok" for c in checks) else 1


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


@dataclass
class TaskTiming:
    """One whole task: wall time, model calls, tokens and cost."""

    task: str
    total_s: float = 0.0  # from the task text to the last step
    model_calls: int = 0
    first_word_s: float = 0.0  # average wait for the first word of each model reply
    model_s: float = 0.0  # all model replies together
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    cost_inr: float | None = 0.0  # None when the model's price is not known
    done: bool = False
    models: dict = field(default_factory=dict)  # model name -> replies it gave (a router answers with two)
    cache_hits: int = 0  # replies whose prompt start came from the provider's cache


def summarize_tasks(tasks: list[TaskTiming]) -> dict:
    n = len(tasks) or 1
    calls = sum(t.model_calls for t in tasks)
    known = [t.cost_inr for t in tasks if t.cost_inr is not None]
    cost = sum(known) if len(known) == len(tasks) and tasks else None
    firsts = [t.first_word_s for t in tasks if t.model_calls]
    return {
        "tasks": len(tasks),
        "done": sum(1 for t in tasks if t.done),
        "median_task_s": round(percentile([t.total_s for t in tasks], 50.0), 6),
        "avg_first_word_s": round(sum(firsts) / len(firsts), 6) if firsts else 0.0,
        "model_calls": calls,
        "model_calls_per_task": round(calls / n, 3),
        "input_tokens": sum(t.input_tokens for t in tasks),
        "output_tokens": sum(t.output_tokens for t in tasks),
        "cached_tokens": sum(t.cached_tokens for t in tasks),
        "cost_inr": round(cost, 6) if cost is not None else None,
        "cost_per_task_inr": round(cost / n, 6) if cost is not None else None,
        "cache_hits": sum(t.cache_hits for t in tasks),
        "models": _count_models(tasks),
    }


def _count_models(tasks: list[TaskTiming]) -> dict:
    out: dict = {}
    for t in tasks:
        for name, n in t.models.items():
            out[name] = out.get(name, 0) + n
    return out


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
        self.calls: list[tuple[float, float]] = []  # (first word s, whole reply s) per call
        self.answers: list[tuple[str, int]] = []  # (model that answered, cached input tokens) per call

    @property
    def name(self) -> str:
        return getattr(self.inner, "name", "unknown")

    @property
    def usage(self):
        return getattr(self.inner, "usage", None)

    async def stream(self, messages, max_tokens: int = 1500):
        start = time.perf_counter()
        first = None
        try:
            async for chunk in self.inner.stream(messages, max_tokens=max_tokens):
                if first is None:
                    first = time.perf_counter() - start
                yield chunk
        finally:
            self.last_model_s = time.perf_counter() - start
            self.calls.append((self.last_model_s if first is None else first, self.last_model_s))
            active = getattr(self.inner, "last", None) or self.inner  # a router or fallback names who answered
            usage = getattr(self.inner, "usage", None)
            self.answers.append((str(getattr(active, "name", "unknown")), int(getattr(usage, "cached_tokens", 0) or 0)))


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
    task_times: list[TaskTiming] = []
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
            t_task = time.perf_counter()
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

            outcome = asyncio.run(_run_one())
            calls = timed_provider.calls
            task_times.append(TaskTiming(
                task=task_name,
                total_s=round(time.perf_counter() - t_task, 6),
                model_calls=len(calls),
                first_word_s=round(sum(c[0] for c in calls) / len(calls), 6) if calls else 0.0,
                model_s=round(sum(c[1] for c in calls), 6),
                input_tokens=outcome.input_tokens,
                output_tokens=outcome.output_tokens,
                cached_tokens=outcome.cached_tokens,
                cost_inr=outcome.model_cost_inr if (outcome.input_tokens or outcome.output_tokens) else 0.0,
                done=outcome.done,
                models=_tally(timed_provider.answers),
                cache_hits=sum(1 for _, cached in timed_provider.answers if cached > 0),
            ))

    return {
        "model": scrub(model_label),
        "reasoning": cfg.reasoning,
        "speed": cfg.speed,
        "dry_run": dry_run,
        "summary": {**summarize_steps(recorded), **summarize_tasks(task_times)},
        "tasks": [asdict(t) for t in task_times],
        "declined_prompts": declined_prompts,
        "steps": [asdict(s) for s in recorded],
    }


def _tally(answers: list[tuple[str, int]]) -> dict:
    out: dict = {}
    for name, _ in answers:
        out[name] = out.get(name, 0) + 1
    return out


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
    if results.get("tasks"):
        lines += ["", f"  {'Task':<16} {'Total':>8}  {'Calls':>5}  {'1st word':>8}  {'Tokens in/out':>15}  Cost",
                  "  " + "-" * 66]
        for t in results["tasks"]:
            lines.append(f"  {t['task'][:16]:<16} {t['total_s']:>7.3f}s  {t['model_calls']:>5}  {t['first_word_s']:>7.3f}s  "
                         f"{t['input_tokens']:>7,} / {t['output_tokens']:<6,}  {money(t['cost_inr'])}")
        lines += ["", f"Tasks: {summary['tasks']} ({summary['done']} done)  |  Median: {summary['median_task_s']:.3f} s/task  |  "
                      f"First word: {summary['avg_first_word_s']:.3f} s  |  Model calls: {summary['model_calls_per_task']:g}/task",
                  f"Tokens: {summary['input_tokens']:,} in / {summary['output_tokens']:,} out  |  "
                  f"Cost: {money(summary['cost_inr'])}" + (f" ({money(summary['cost_per_task_inr'])} per task)"
                                                          if summary['cost_inr'] is not None else "")]
        if summary.get("models"):
            lines.append("Answered by: " + ", ".join(f"{name} x{n}" for name, n in summary["models"].items())
                         + f"  |  Prompt cache hits: {summary.get('cache_hits', 0)} of {summary['model_calls']} replies")
    return "\n".join(lines)


def compare_many(runs: list[dict]) -> str:
    """One line per model and reasoning setting, so whole-task speed and cost read side by side."""
    lines = ["Compare", "", f"  {'Speed':<8} {'Model':<32} {'Reasoning':<9} {'s/task':>8} {'1st word':>9} {'calls':>6} "
                            f"{'done':>7} {'tokens/task':>12}  Cost/task"]
    for r in runs:
        s_ = r["summary"]
        n = s_.get("tasks") or 1
        tokens = (s_.get("input_tokens", 0) + s_.get("output_tokens", 0)) / n
        done = f"{s_.get('done', 0)}/{s_.get('tasks', 0)}"
        lines.append(f"  {r.get('speed', ''):<8} {str(r.get('model', ''))[:32]:<32} {r.get('reasoning', ''):<9} "
                     f"{s_.get('median_task_s', 0.0):>7.2f}s {s_.get('avg_first_word_s', 0.0):>8.2f}s "
                     f"{s_.get('model_calls_per_task', 0):>6g} {done:>7} {tokens:>12,.0f}  "
                     f"{money(s_.get('cost_per_task_inr'))}")
    ok = [r for r in runs if r["summary"].get("tasks")]
    if ok:
        best = min(ok, key=lambda r: r["summary"].get("median_task_s", 0.0))
        lines += ["", f"Fastest: {best.get('model')} (reasoning {best.get('reasoning')}) at "
                      f"{best['summary'].get('median_task_s', 0.0):.2f} s per task."]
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
    providers: list[str] | None = None,
    reasonings: list[str] | None = None,
    speeds: list[str] | None = None,
) -> int:
    if compare_paths:
        before = json.loads(Path(compare_paths[0]).read_text(encoding="utf-8"))
        after = json.loads(Path(compare_paths[1]).read_text(encoding="utf-8"))
        print(compare_runs(before, after))
        return 0
    tasks = load_tasks(tasks_path)
    if dry_run and not (providers or reasonings or speeds):
        configs = [cfg]
    else:
        configs = combos(cfg, providers, reasonings, speeds, fill=not dry_run)
    runs = [run_suite(c, tasks, dry_run=dry_run) for c in configs]
    results: dict = runs[0] if len(runs) == 1 else {"runs": runs}
    if output_path:
        out_file = Path(output_path)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    if use_json:
        print(json.dumps(results, indent=2, ensure_ascii=False))
    else:
        print("\n\n".join(format_bench_table(r) for r in runs) + ("\n\n" + compare_many(runs) if len(runs) > 1 else ""))
    return 0
