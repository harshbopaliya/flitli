"""`flitli doctor --speed`: how long the slow parts of one task take here.

Times one short model call (the only call that leaves this computer), one
read of the front window's controls (Windows) and one screenshot. Nothing is
clicked, typed or sent anywhere else; the screenshot stays in memory.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from dataclasses import asdict, dataclass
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


def screenshot() -> None:  # pragma: no cover - needs a screen
    try:
        import mss  # noqa: F401
        import PIL  # noqa: F401
    except ImportError:
        raise Skip('needs the screen extra: pip install -e ".[screen]"') from None
    from .screen import capture

    capture.take()


def run(cfg: Config, model=None, elements: Callable[[], None] | None = None,
        shot: Callable[[], None] | None = None) -> list[Row]:
    return [*model_rows(cfg, model), timed("elements", elements or read_elements),
            timed("screenshot", shot or screenshot)]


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
