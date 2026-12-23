"""`flitli eval` (#22): does the task really get done? Numbers, not claims.

Everyday file tasks (data/eval_tasks.json), each written in 10 languages, are
run in a fresh, throwaway sandbox folder per task, and afterwards the folder
itself is checked: the new folder exists, the PDFs moved, the zip holds the
photos, the answer names the right file. A task passes only when the check
passes; the model saying "done" is not enough.

Each run gives, per model: tasks passed, median seconds per task, model calls
and cost; and the pass rate per language and per task. `--markdown` writes
them as the BENCHMARKS.md table. `--dry-run` replays each task's scripted
steps with no model, which tests the suite itself offline (and in CI).

Safety: the agent works inside the sandbox. A question it asks (to overwrite,
delete or run a risky command) is answered yes only when every path it names
is inside the sandbox and it installs or downloads nothing; anything else is
answered no, and the task goes on without it.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import os
import re
import statistics
import sys
import tempfile
import time
import unicodedata
import zipfile
from dataclasses import asdict, dataclass, field
from importlib import resources
from pathlib import Path
from typing import Callable

from .config import Config

NO_WORDS = ("install", "winget", "brew ", "pip ", "npm ", "choco", "download", "curl", "wget", "http://", "https://",
            "invoke-webrequest", "shutdown", "format ", "registry", "reg add", "sudo")


@dataclass
class EvalTask:
    name: str
    text: dict[str, str]  # language -> the task as a person would say it
    check: dict
    setup: dict[str, str] = field(default_factory=dict)  # path -> content ("@N": N bytes)
    fake: list[dict] = field(default_factory=list)  # scripted steps for --dry-run


@dataclass
class Result:
    model: str
    task: str
    language: str
    passed: bool
    done: bool  # the agent said it finished
    why: str  # what the check found wrong ("" when passed)
    seconds: float
    turns: int
    input_tokens: int = 0
    output_tokens: int = 0
    cost_inr: float | None = 0.0
    asked: list[str] = field(default_factory=list)  # questions the agent asked, with the answer


def load_suite(path: str | Path | None = None) -> tuple[list[EvalTask], list[str]]:
    """(tasks, languages) from a suite file (default: the bundled one)."""
    if path:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    else:
        data = json.loads((resources.files("flitli") / "data" / "eval_tasks.json").read_text(encoding="utf-8"))
    tasks = [EvalTask(t["name"], dict(t["text"]), dict(t.get("check") or {}), dict(t.get("setup") or {}),
                      list(t.get("fake") or [])) for t in data["tasks"]]
    return tasks, list(data.get("languages") or sorted({lang for t in tasks for lang in t.text}))


# ------------------------------------------------------------ the sandbox
def prepare(folder: Path, setup: dict[str, str]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for rel, content in setup.items():
        path = folder / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if content.startswith("@") and content[1:].isdigit():
            path.write_bytes(b"x" * int(content[1:]))
        else:
            path.write_text(content, encoding="utf-8")


_ABS = re.compile(r"(?:[A-Za-z]:[\\/][^\s\"'`]*|(?<![\w.])/[^\s\"'`]+|~[\\/]?[^\s\"'`]*)")


def sandbox_safe(question: str, root: Path) -> bool:
    """Yes to a question only when every absolute path in it is inside `root`
    and it installs, downloads or changes nothing outside the sandbox."""
    low = question.lower()
    if any(word in low for word in NO_WORDS):
        return False
    base = os.path.normcase(str(root.resolve()))
    for hit in _ABS.findall(question):
        hit = hit.rstrip(".,;:)?")
        if hit.startswith("~"):
            return False
        try:
            path = os.path.normcase(str(Path(hit).resolve()))  # Windows short names (RUNNER~1) become long ones
        except (OSError, ValueError):
            return False
        if not (path == base or path.startswith(base + os.sep)):
            return False
    return True


# ------------------------------------------------------------ checks
def _digits(text: str) -> str:
    """Indian-script digits (४, ৪, ௪...) as 0-9, so "४" counts as "4"."""
    return "".join(str(unicodedata.digit(c)) if c.isdigit() and not c.isascii() else c for c in text)


def _said(summary: str, words: list[str]) -> bool:
    text = _digits(summary).lower()
    for word in words:
        w = word.lower()
        if w.isdigit():
            if re.search(rf"(?<!\d){re.escape(w)}(?!\d)", text):
                return True
        elif w in text:
            return True
    return False


def check(folder: Path, rules: dict, summary: str) -> str:
    """What is wrong with the folder and the answer after the task ("" when right)."""
    problems: list[str] = []
    for rel in rules.get("dirs", []):
        if not (folder / rel).is_dir():
            problems.append(f"no folder {rel}")
    for rel, needles in (rules.get("files") or {}).items():
        path = folder / rel
        if not path.is_file():
            problems.append(f"no file {rel}")
            continue
        text = path.read_text(encoding="utf-8", errors="replace").lower()
        problems += [f"{rel} lacks {n!r}" for n in needles if n.lower() not in text]
    for rel, needles in (rules.get("absent_text") or {}).items():
        path = folder / rel
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace").lower()
            problems += [f"{rel} has {n!r}" for n in needles if n.lower() in text]
    problems += [f"{rel} is still there" for rel in rules.get("missing", []) if (folder / rel).exists()]
    for a, b in rules.get("same", []):
        pa, pb = folder / a, folder / b
        if not (pa.is_file() and pb.is_file()) or pa.read_bytes() != pb.read_bytes():
            problems.append(f"{b} is not a copy of {a}")
    for rel, members in (rules.get("zip") or {}).items():
        try:
            with zipfile.ZipFile(folder / rel) as z:
                names = [n.replace("\\", "/") for n in z.namelist()]
        except (OSError, zipfile.BadZipFile):
            problems.append(f"{rel} is not a zip file")
            continue
        problems += [f"{rel} lacks {m}" for m in members if not any(n.endswith(m) for n in names)]
    for rel, want in (rules.get("csv") or {}).items():
        try:
            rows = list(csv.reader(io.StringIO((folder / rel).read_text(encoding="utf-8-sig"))))
        except OSError:
            problems.append(f"no file {rel}")
            continue
        rows = [[c.strip() for c in r] for r in rows if any(c.strip() for c in r)]
        header = [c.lower() for c in rows[0]] if rows else []
        if [h.lower() for h in want.get("header", [])] != header[: len(want.get("header", []))]:
            problems.append(f"{rel} header is {rows[0] if rows else 'empty'}")
        if want.get("row") and [c.lower() for c in want["row"]] not in [[c.lower() for c in r] for r in rows[1:]]:
            problems.append(f"{rel} has no row {', '.join(want['row'])}")
    if rules.get("said") and not _said(summary, rules["said"]):
        problems.append(f"the answer {summary[:80]!r} doesn't say {rules['said'][0]}")
    if rules.get("not_said") and _said(summary, rules["not_said"]):
        problems.append(f"the answer {summary[:80]!r} names a wrong one")
    return "; ".join(problems)


# ------------------------------------------------------------ running
def scripted_replies(task: EvalTask) -> list[str]:
    """The agent replies that do `task` (for --dry-run): python steps run with
    this Python, write steps write a file, then done."""
    exe = sys.executable.replace("\\", "/")
    prefix = f'& "{exe}"' if sys.platform == "win32" else f'"{exe}"'
    out = []
    for step in task.fake:
        if "python" in step:
            out.append("run " + json.dumps(f'{prefix} -c "{step["python"]}"'))
        elif "write" in step:
            path, content = step["write"]
            out.append(f'write "{path}" <<EOF\n{content}\nEOF')
        elif "done" in step:
            # twice: an English answer to an Indian language is asked for again
            out += ["done " + json.dumps(step["done"])] * 2
    return out or ['done "ok"']


def run_one(model, task: EvalTask, language: str, folder: Path, model_name: str = "") -> Result:
    from .hands import agent as agent_mod
    from .hands.filetree import FileTree

    prepare(folder, task.setup)
    asked: list[str] = []

    def confirm(question: str) -> bool:
        yes = sandbox_safe(question, folder)
        asked.append(f"{'yes' if yes else 'no'}: {question.splitlines()[0][:120]}")
        return yes

    hooks = agent_mod.Hooks(confirm=confirm, say=lambda _: None, gui=lambda goal: "no screen steps in flitli eval")
    data = folder.parent / f".data-{folder.name}"
    agent = agent_mod.DoAgent(model, hooks, str(data), language=language, cwd=str(folder),
                              tree=FileTree(data, [folder]), new_place=str(folder))
    start = time.perf_counter()
    try:
        outcome = asyncio.run(agent.run(task.text[language]))
    except Exception as exc:  # a model error fails this task, not the run
        from .cli import friendly

        return Result(model_name, task.name, language, False, False, f"error: {friendly(exc)}",
                      round(time.perf_counter() - start, 3), 0, asked=asked)
    seconds = time.perf_counter() - start
    wrong = check(folder, task.check, outcome.summary or "")
    return Result(model_name, task.name, language, not wrong, outcome.done, wrong, round(seconds, 3),
                  outcome.turns, outcome.input_tokens, outcome.output_tokens,
                  outcome.model_cost_inr if (outcome.input_tokens or outcome.output_tokens) else 0.0, asked)


def run_suite(cfg: Config, specs: list[str], tasks: list[EvalTask], languages: list[str], *,
              dry_run: bool = False, model_factory: Callable[[str, EvalTask], object] | None = None,
              progress: Callable[[Result], None] | None = None) -> list[Result]:
    """Every task in every language, for each model in `specs`."""
    from .llm import Fake, get_model

    results: list[Result] = []
    with tempfile.TemporaryDirectory(prefix="flitli-eval-") as tmp:
        root = Path(tmp)
        n = 0
        for spec in specs:
            for task in tasks:
                for lang in languages:
                    if lang not in task.text:
                        continue
                    n += 1
                    if model_factory is not None:
                        model = model_factory(spec, task)
                    elif dry_run:
                        model = Fake(replies=scripted_replies(task))
                    else:
                        model = get_model(spec, cfg)
                    result = run_one(model, task, lang, root / f"t{n}", spec)
                    results.append(result)
                    if progress is not None:
                        progress(result)
    return results


# ------------------------------------------------------------ reporting
def summarize(results: list[Result]) -> dict:
    by_model: dict[str, list[Result]] = {}
    for r in results:
        by_model.setdefault(r.model, []).append(r)
    out = {}
    for model, rs in by_model.items():
        costs = [r.cost_inr for r in rs]
        out[model] = {
            "tasks": len(rs),
            "passed": sum(r.passed for r in rs),
            "said_done_but_wrong": sum(r.done and not r.passed for r in rs),
            "median_s": round(statistics.median([r.seconds for r in rs]), 2) if rs else 0.0,
            "turns": sum(r.turns for r in rs),
            "cost_inr": round(sum(costs), 2) if all(c is not None for c in costs) else None,
            "by_language": _rates(rs, "language"),
            "by_task": _rates(rs, "task"),
        }
    return out


def _rates(rs: list[Result], key: str) -> dict[str, str]:
    groups: dict[str, list[Result]] = {}
    for r in rs:
        groups.setdefault(getattr(r, key), []).append(r)
    return {k: f"{sum(x.passed for x in v)}/{len(v)}" for k, v in groups.items()}


def table(results: list[Result]) -> str:
    """The results as Markdown: one row per model, then pass rates per language and per task."""
    summary = summarize(results)
    if not summary:
        return "No results."
    lines = ["| Model | Passed | Said done but wrong | Median time per task | Cost |",
             "|---|---|---|---|---|"]
    for model, s in summary.items():
        cost = "unknown" if s["cost_inr"] is None else f"₹{s['cost_inr']:.2f}"
        rate = 100 * s["passed"] / s["tasks"] if s["tasks"] else 0
        lines.append(f"| `{model}` | {s['passed']}/{s['tasks']} ({rate:.0f}%) | {s['said_done_but_wrong']} "
                     f"| {s['median_s']:.1f} s | {cost} |")
    for key, title in (("by_language", "Language"), ("by_task", "Task")):
        names = list(dict.fromkeys(k for s in summary.values() for k in s[key]))
        lines += ["", f"| {title} | " + " | ".join(f"`{m}`" for m in summary) + " |",
                  "|---|" + "---|" * len(summary)]
        lines += [f"| {name} | " + " | ".join(s[key].get(name, "-") for s in summary.values()) + " |" for name in names]
    return "\n".join(lines)


def main(cfg: Config, specs: list[str], *, languages: list[str] | None = None, task_names: list[str] | None = None,
         suite: str | None = None, dry_run: bool = False, output: str | None = None, markdown: str | None = None,
         use_json: bool = False) -> int:
    tasks, langs = load_suite(suite)
    if task_names:
        unknown = sorted(set(task_names) - {t.name for t in tasks})
        if unknown:
            print(f"flitli eval: no task named {', '.join(unknown)}; tasks: {', '.join(t.name for t in tasks)}",
                  file=sys.stderr)
            return 2
        tasks = [t for t in tasks if t.name in task_names]
    if languages:
        langs = [lang for lang in langs if lang in languages] or languages
    specs = specs or (["fake:dry-run"] if dry_run else [cfg.model_spec()])
    total = len(specs) * sum(1 for t in tasks for lang in langs if lang in t.text)
    if not use_json:
        print(f"flitli eval: {total} runs ({len(tasks)} tasks x {len(langs)} languages x {len(specs)} "
              f"model{'s' if len(specs) > 1 else ''}), each in a throwaway folder.", flush=True)

    def tick(r: Result) -> None:
        if not use_json:
            mark = "pass" if r.passed else "FAIL"
            print(f"  {mark}  {r.model}  {r.task} [{r.language}]  {r.seconds:.1f} s" + (f"  ({r.why})" if r.why else ""),
                  flush=True)

    results = run_suite(cfg, specs, tasks, langs, dry_run=dry_run, progress=tick)
    data = {"dry_run": dry_run, "summary": summarize(results), "results": [asdict(r) for r in results]}
    if output:
        Path(output).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    md = table(results)
    if markdown:
        Path(markdown).write_text(markdown_page(md, dry_run), encoding="utf-8")
    print(json.dumps(data, indent=2, ensure_ascii=False) if use_json else "\n" + md)
    return 0


def markdown_page(md: str, dry_run: bool) -> str:
    when = time.strftime("%Y-%m-%d")
    note = ("This is a dry run: scripted steps, no model. It checks the suite itself.\n\n" if dry_run else "")
    return (f"# Benchmarks\n\nMade with `flitli eval` on {when}. Every task runs in a fresh, throwaway folder in "
            "each of 10 languages, and passes only when the folder afterwards shows it was done (or the answer "
            "is right). Saying \"done\" is not enough. The tasks are in `src/flitli/data/eval_tasks.json`.\n\n"
            f"{note}{md}\n\nTo add your numbers: `flitli eval --provider <model> --provider <model> --markdown "
            "BENCHMARKS.md`.\n")
