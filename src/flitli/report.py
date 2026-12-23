"""What one request took: time, tokens and rupees, however it ended.

`build` reads the timing of the turn, the doer's Outcome (also a stopped
one's) and the voice tally. The live app shows `line()` under the reply and
keeps each report as one line of JSON in <data_dir>/reports.jsonl, on this
computer only. `flitli report` prints the last ones.

A price that is not known is named, never counted as zero."""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

FILE = "reports.jsonl"
KEEP = 500  # reports kept in the file
LABEL_CHARS = 60


@dataclass
class Part:
    """One stage or model of a request."""

    name: str  # "listening", "talker", "doer", "screen", "speaking", "translating", "voice session"
    model: str = ""
    calls: int = 0
    input_tokens: int = 0  # cached ones included
    output_tokens: int = 0
    cached_tokens: int = 0
    amount: str = ""  # "3.2 s" of audio or "48 chars" of speech
    ms: float = 0.0
    inr: float | None = 0.0  # None: it ran, but its price is unknown


@dataclass
class Report:
    request: str = ""
    how: str = ""  # reflex, talker, agent, undo or "" (nothing understood)
    result: str = ""  # done, stopped, failed or nothing heard
    heard_ms: float = 0.0  # from the end of speech (or from the typed request) to the words
    first_ms: float = 0.0  # to the first thing the person saw or heard
    total_ms: float = 0.0
    parts: list[Part] = field(default_factory=list)
    at: float = 0.0

    @property
    def tokens(self) -> int:
        return sum(p.input_tokens + p.output_tokens for p in self.parts)

    @property
    def inr(self) -> float:
        """The known prices added up."""
        return sum(p.inr for p in self.parts if p.inr is not None)

    @property
    def unknown(self) -> list[str]:
        return [p.name for p in self.parts if p.inr is None]

    def line(self) -> str:
        """One short line for the screen: "1.9 s to start · 6.2 s total · 2,410 tokens · ₹0.05"."""
        from .llm.pricing import format_inr

        out = []
        if self.first_ms:
            out.append(f"{self.first_ms / 1000:.1f} s to start")
        out += [f"{self.total_ms / 1000:.1f} s total", f"{self.tokens:,} tokens",
                format_inr(self.inr) if self.inr else "₹0"]
        if self.unknown:
            out.append(f"{', '.join(self.unknown)} price unknown")
        return " · ".join(out)

    def details(self) -> str:
        """Every stage, for `flitli report`."""
        from .llm.pricing import format_inr

        rows = [f"{self.request or '(no words)'}  [{self.result}, {self.how or '-'}]", f"  {self.line()}"]
        for p in self.parts:
            bits = [p.model] if p.model else []
            if p.calls:
                bits.append(f"{p.calls} call{'s' if p.calls != 1 else ''}")
            if p.input_tokens or p.output_tokens:
                cached = f" ({p.cached_tokens:,} cached)" if p.cached_tokens else ""
                bits.append(f"{p.input_tokens:,} in{cached}, {p.output_tokens:,} out")
            if p.amount:
                bits.append(p.amount)
            if p.ms:
                bits.append(f"{p.ms / 1000:.1f} s")
            bits.append("price unknown" if p.inr is None else format_inr(p.inr) if p.inr else "₹0")
            rows.append(f"    {p.name}: " + ", ".join(bits))
        return "\n".join(rows)


def _parts(outcome, usage) -> list[Part]:
    from .llm.pricing import cost_inr

    parts = []
    if outcome.stt_seconds:
        parts.append(Part("listening", usage.stt_vendor, amount=f"{outcome.stt_seconds:.1f} s of audio",
                          inr=outcome.listen_cost_inr))
    if outcome.session_seconds:
        parts.append(Part("voice session", usage.session_vendor,
                          amount=f"{sum(outcome.session_seconds):.1f} s of audio", inr=outcome.session_cost_inr))
    if usage.talker_calls:
        parts.append(Part("talker", usage.talker_calls[-1][0], len(usage.talker_calls),
                          sum(c[1] for c in usage.talker_calls), sum(c[2] for c in usage.talker_calls),
                          sum(c[3] for c in usage.talker_calls), inr=outcome.talker_cost_inr))
    models = getattr(outcome, "models", None) or []
    for m in models:  # with model tiers: what each one did
        parts.append(Part("doer", m.name, m.calls, m.input_tokens, m.output_tokens, m.cached_tokens, ms=m.ms,
                          inr=m.cost_inr))
    if not models and outcome.model_calls:
        parts.append(Part("doer", getattr(outcome, "model_name", ""), outcome.model_calls, outcome.input_tokens,
                          outcome.output_tokens, outcome.cached_tokens, ms=outcome.model_ms,
                          inr=outcome.model_cost_inr))
    if outcome.screen_input_tokens or outcome.screen_output_tokens:
        parts.append(Part("screen", "", 0, outcome.screen_input_tokens, outcome.screen_output_tokens,
                          ms=outcome.screen_ms, inr=outcome.screen_cost_inr))
    if outcome.translate_chars:
        tokens_in, tokens_out = usage.translate_input_tokens, usage.translate_output_tokens
        parts.append(Part("translating", usage.translate_model or usage.translate_vendor, 0, tokens_in, tokens_out,
                          amount=f"{outcome.translate_chars} chars", inr=outcome.translate_cost_inr))
    if outcome.tts_chars:
        parts.append(Part("speaking", usage.tts_vendor, amount=f"{outcome.tts_chars} chars",
                          inr=outcome.speak_cost_inr))
    for p in parts:  # a local or free model has a price of zero, not an unknown one
        if p.inr is None and p.model and (p.input_tokens or p.output_tokens):
            p.inr = cost_inr(p.model, p.input_tokens, p.output_tokens, p.cached_tokens)
    return parts


def build(turn, usage, request: str = "", result: str = "") -> Report:
    """The report of one live.Turn. `usage` is the voice tally of the same turn."""
    from .hands.agent import Outcome

    outcome = turn.doer
    if outcome is None:  # a reflex or the talker's own answer: no doer ran
        outcome = Outcome()
        outcome.add_voice_usage(usage)
    zero = turn.speech_end or turn.start

    def ms(at: float) -> float:
        return max(0.0, (at - zero) * 1000) if at else 0.0

    from .hands.checkpoint import _scrub

    words = " ".join(_scrub(request).split())
    return Report(words if len(words) <= LABEL_CHARS else words[:LABEL_CHARS] + "…", turn.what, result,
                  ms(turn.text), ms(turn.first), ms(turn.end), _parts(outcome, usage), time.time())


# ------------------------------------------------------------ on this computer
def save(report: Report, data_dir: str | Path) -> None:
    path = Path(data_dir) / FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    row = json.dumps(asdict(report), ensure_ascii=False)
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    if len(lines) < KEEP:
        with path.open("a", encoding="utf-8") as f:
            f.write(row + "\n")
        return
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join([*lines[-(KEEP - 1):], row]) + "\n", encoding="utf-8")
    tmp.replace(path)


def load(data_dir: str | Path, last: int = 10) -> list[Report]:
    path = Path(data_dir) / FILE
    if not path.is_file():
        return []
    out = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        try:
            data = json.loads(raw)
            data["parts"] = [Part(**p) for p in data.get("parts", [])]
            out.append(Report(**data))
        except (ValueError, TypeError, AttributeError):  # a damaged or newer line
            continue
    return out[-last:] if last > 0 else []


def summary(reports: list[Report]) -> str:
    """The middle values of several reports, to compare setups."""
    from statistics import median

    from .llm.pricing import format_inr

    if not reports:
        return ""
    first = [r.first_ms for r in reports if r.first_ms]
    text = f"{len(reports)} requests, middle values: "
    if first:
        text += f"{median(first) / 1000:.1f} s to start, "
    return text + (f"{median(r.total_ms for r in reports) / 1000:.1f} s total, "
                   f"{median(r.tokens for r in reports):,.0f} tokens. All together "
                   f"{format_inr(sum(r.inr for r in reports)) if any(r.inr for r in reports) else '₹0'}.")
