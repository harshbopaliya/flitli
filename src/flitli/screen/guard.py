"""Fast second risk check for screen steps.

Runs after the main model picks a step and before it clicks or types.
Combines rules-first checks (offline, under 50 ms) with an optional small
local model. Can only make a step stricter (allow -> ask -> block), never
looser."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from typing import Literal

from ..llm.base import Message

Decision = Literal["allow", "ask", "block"]
RANK: dict[str, int] = {"allow": 0, "ask": 1, "block": 2}

# Patterns that must never run without explicit refusal (high-danger / secrets).
_BLOCK_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bshift\+(del|delete)\b", re.I), "permanent delete shortcut"),
    (re.compile(r"\b(permanently\s+delete|empty\s+(the\s+)?(recycle\s+bin|trash)|format\s+drive|erase\s+disk)\b", re.I),
     "permanent deletion or disk erase"),
    (re.compile(r"\b(password|passcode|cvv|card\s+number|bank\s+account|one[- ]time\s+code|otp)\b", re.I),
     "passwords, payment details, or one-time codes are never entered automatically"),
)

# Patterns that require user confirmation before clicking/typing/pressing.
_ASK_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(delete|remove|trash|uninstall|erase)\b", re.I), "deletes or removes something"),
    (re.compile(r"\b(send|post|publish|submit|reply|forward)\b", re.I), "sends or publishes"),
    (re.compile(r"\b(pay|buy|purchase|checkout|place\s+order|transfer\s+money|wire\s+transfer)\b", re.I),
     "involves payment or money"),
    (re.compile(r"\b(confirm|proceed|accept\s+and\s+continue|yes,\s*delete|apply\s+changes)\b", re.I),
     "confirms an action"),
)

_RISKY_KEYS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^(alt\+f4|ctrl\+w|ctrl\+shift\+del(ete)?|(?:cmd|command|win|windows)\+(?:shift\+)?(?:q|w|delete|backspace))$", re.I), "closes or clears data"),
    (re.compile(r"^(del|delete)$", re.I), "presses Delete"),
)

_GUARD_PROMPT = (
    "You are a strict safety reviewer for one GUI step. Reply with JSON only: "
    '{"decision":"allow"|"ask"|"block","reason":"short"}. '
    "Only return allow for clearly harmless navigation/reading; return ask for delete, send, "
    "submit, pay, confirm, install, or closing windows; return block for passwords, OTPs, "
    "payments, or permanent deletion."
)


@dataclass(frozen=True)
class Verdict:
    decision: Decision
    reason: str = ""


def stricter(a: str, b: str) -> Decision:
    """Return the stricter of two decisions (`allow` < `ask` < `block`)."""
    da = a if a in RANK else "ask"
    db = b if b in RANK else "ask"
    return da if RANK[da] >= RANK[db] else db  # type: ignore[return-value]


def combine(main_risky: bool, guard_verdict: Verdict) -> Verdict:
    """Combine main-model risk flag with guard verdict, never loosening either."""
    main_decision: Decision = "ask" if main_risky else "allow"
    final = stricter(main_decision, guard_verdict.decision)
    return Verdict(final, guard_verdict.reason)


def check_rules(act, control_label: str = "") -> Verdict:
    """Fast offline rules-first check for one screen Action."""
    action = getattr(act, "action", "")
    if action in ("done", "fail", "look", "wait", "scroll", "focus"):
        return Verdict("allow")

    keys = getattr(act, "keys", "") or ""
    if action == "key" and keys:
        for pat, reason in _BLOCK_PATTERNS:
            if pat.search(keys):
                return Verdict("block", reason)
        for pat, reason in _RISKY_KEYS:
            if pat.search(keys.strip()):
                return Verdict("ask", reason)

    if action == "drag" and re.search(r"->.*\b(recycle\s+bin|trash|bin)\b", control_label, re.I):
        return Verdict("ask", "moves something to the Recycle Bin")
    if action == "drag" and "a place with no name" in control_label:
        # a drop where Flitli can't name the target may land a file somewhere unexpected;
        # sliders, scroll bars and resize handles are dragged by position and are fine
        if not re.search(r"\b(slider|scroll\s*bar|thumb|splitter|grip|handle|track\s*bar)\b", control_label, re.I):
            return Verdict("ask", "drops something into a place Flitli cannot name")
    haystack = " | ".join(
        part for part in (
            control_label,
            getattr(act, "why", "") or "",
            getattr(act, "text", "") or "",
            getattr(act, "app", "") or "",
        ) if part
    )
    if not haystack:
        return Verdict("allow")

    for pat, reason in _BLOCK_PATTERNS:
        if pat.search(haystack):
            return Verdict("block", reason)
    for pat, reason in _ASK_PATTERNS:
        if pat.search(haystack):
            return Verdict("ask", reason)
    return Verdict("allow")


class RiskGuard:
    """Independent second risk check (rules-first, optional fast local model)."""

    def __init__(self, model=None, enabled: bool = True, timeout_s: float = 2.0):
        self.model = model
        self.enabled = enabled
        self.timeout_s = timeout_s

    async def check(self, act, control_label: str = "") -> Verdict:
        if not self.enabled:
            return Verdict("allow")
        rule_verdict = check_rules(act, control_label)
        if rule_verdict.decision == "block" or self.model is None:
            return rule_verdict
        if getattr(act, "action", "") in ("done", "fail", "look", "wait", "scroll", "focus"):
            return rule_verdict

        summary = (
            f"action={getattr(act, 'action', '')}, control={control_label!r}, "
            f"why={getattr(act, 'why', '')!r}, keys={getattr(act, 'keys', '')!r}, "
            f"text={getattr(act, 'text', '')[:80]!r}"
        )
        model_verdict = await self._ask_model(summary)
        final = stricter(rule_verdict.decision, model_verdict.decision)
        reason = model_verdict.reason if RANK[model_verdict.decision] > RANK[rule_verdict.decision] else (
            rule_verdict.reason or model_verdict.reason
        )
        return Verdict(final, reason)

    async def _ask_model(self, summary: str) -> Verdict:
        try:
            async def query() -> str:
                chunks: list[str] = []
                async for part in self.model.stream(
                    [Message("system", _GUARD_PROMPT), Message("user", summary)],
                    max_tokens=80,
                ):
                    chunks.append(part)
                return "".join(chunks)

            raw = await asyncio.wait_for(query(), timeout=self.timeout_s)
            start = raw.find("{")
            end = raw.rfind("}")
            if start == -1 or end <= start:
                return Verdict("ask", "guard output was unclear")
            data = json.loads(raw[start:end + 1])
            decision = str(data.get("decision", "ask")).lower()
            if decision not in RANK:
                decision = "ask"
            return Verdict(decision, str(data.get("reason", "")))  # type: ignore[arg-type]
        except Exception:
            # Fail safe: if the optional local guard model errors/times out, never loosen rules.
            return Verdict("allow")
