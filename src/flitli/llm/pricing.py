"""Approximate per-token model pricing and INR formatting for task summaries.

Rates are USD per 1 million tokens by default (or native INR where a vendor
bills directly in rupees, converted from USD at FLITLI_INR_PER_USD / DEFAULT_INR_PER_USD)."""

from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass

from ..config import split_spec

DEFAULT_INR_PER_USD = 85.0
FREE_VENDORS = frozenset({"fake", "ollama", "lmstudio", "vllm", "local"})
# Only strip dated snapshots (`-20250929`, `-2024-11-20`) or tag suffixes (`:latest`).
# Arbitrary model variants (e.g. `o3-ultra`) must not inherit base-model prices.
_SNAPSHOT_SUFFIX = re.compile(r"(?:-(?:\d{8}|\d{4}-\d{2}-\d{2})|:[^:]+)$")


@dataclass(frozen=True)
class ModelPrice:
    input_per_m: float  # per 1M uncached input tokens (in `currency`)
    output_per_m: float  # per 1M output tokens (in `currency`)
    cached_per_m: float | None = None  # per 1M cached input tokens (None = no cached discount)
    currency: str = "USD"

    @property
    def effective_cached_per_m(self) -> float:
        return self.input_per_m if self.cached_per_m is None else self.cached_per_m


PRICES: dict[str, ModelPrice] = {
    # OpenAI — Checked 2026-12-18 from https://openai.com/api/pricing/
    "gpt-6.1-terra": ModelPrice(1.00, 5.00, 0.05),
    "gpt-6.1-sol": ModelPrice(2.00, 10.00, 0.10),
    "gpt-6-luna": ModelPrice(0.10, 0.50, 0.01),
    "gpt-5": ModelPrice(1.25, 10.00, 0.125),
    "gpt-5-mini": ModelPrice(0.25, 2.00, 0.025),
    "gpt-4.1": ModelPrice(2.00, 8.00, 0.50),
    "gpt-4o": ModelPrice(2.50, 10.00, 1.25),
    "o3": ModelPrice(2.00, 8.00, 0.50),
    "o3-mini": ModelPrice(1.10, 4.40, 0.55),
    "o4-mini": ModelPrice(1.10, 4.40, 0.275),
    # Anthropic Claude — Checked 2026-12-18 from https://www.anthropic.com/pricing
    "claude-opus-5-5": ModelPrice(4.00, 20.00, 0.20),
    "claude-sonnet-5-5": ModelPrice(2.00, 10.00, 0.10),
    "claude-haiku-5-5": ModelPrice(0.10, 0.50, 0.01),
    "claude-opus-4-5": ModelPrice(5.00, 25.00, 0.50),
    "claude-sonnet-4-5": ModelPrice(3.00, 15.00, 0.30),
    "claude-haiku-4-5": ModelPrice(1.00, 5.00, 0.10),
    # Google Gemini — Checked 2026-12-18 from https://ai.google.dev/gemini-api/docs/pricing
    "gemini-3.5-flash": ModelPrice(1.50, 9.00),
    "gemini-2.5-pro": ModelPrice(1.25, 10.00),
    "gemini-2.5-flash": ModelPrice(0.30, 2.50, 0.03),
    "gemini-2.0-flash": ModelPrice(0.10, 0.40),
    # Sarvam AI — Checked 2026-12-18 from https://www.sarvam.ai/api-pricing
    # Billed directly in INR; Sarvam adapter does not report cached_tokens so cached_per_m=None.
    "sarvam-105b": ModelPrice(10.00, 25.00, None, currency="INR"),
    "sarvam-105b-conversations": ModelPrice(10.00, 25.00, None, currency="INR"),
    # DeepSeek — Checked 2026-12-18 from https://api-docs.deepseek.com/quick_start/pricing (peak rates)
    "deepseek-flash": ModelPrice(0.30, 1.20),
    "deepseek-v4-pro": ModelPrice(1.32, 3.96),
    # Mistral — Checked 2026-12-18 from https://mistral.ai/pricing
    "mistral-large-latest": ModelPrice(0.70, 2.10),
    "mistral-small-latest": ModelPrice(0.15, 0.60),
}


def inr_per_usd() -> float:
    raw = os.environ.get("FLITLI_INR_PER_USD", "").strip()
    if raw:
        try:
            value = float(raw)
            if math.isfinite(value) and value > 0:
                return value
        except ValueError:
            pass
    return DEFAULT_INR_PER_USD


def lookup_price(spec: str) -> ModelPrice | None:
    """Return the ModelPrice for a `vendor:model` spec (or bare model name), or None if unknown."""
    if not spec or not spec.strip():
        return None
    vendor, model = split_spec(spec)
    if vendor in FREE_VENDORS:
        return ModelPrice(0.0, 0.0, 0.0)
    if not model and ":" not in spec:
        model = vendor
    name = model.strip().lower()
    if not name:
        return None
    candidates = [name]
    if "/" in name:
        candidates.append(name.rsplit("/", 1)[-1])
    for candidate in candidates:
        if candidate in PRICES:
            return PRICES[candidate]
    for candidate in candidates:
        base = _SNAPSHOT_SUFFIX.sub("", candidate)
        if base != candidate and base in PRICES:
            return PRICES[base]
    return None


def cost_inr(spec: str, input_tokens: int, output_tokens: int, cached_tokens: int = 0) -> float | None:
    """Compute approximate task cost in INR, or None when the model is not in the price table."""
    price = lookup_price(spec)
    if price is None:
        return None
    total_in = max(0, input_tokens)
    cached = min(max(0, cached_tokens), total_in)
    uncached = total_in - cached
    out = max(0, output_tokens)
    total = (
        uncached * price.input_per_m
        + cached * price.effective_cached_per_m
        + out * price.output_per_m
    ) / 1_000_000.0
    return total if price.currency == "INR" else total * inr_per_usd()


def format_inr(amount: float) -> str:
    """Format an INR amount cleanly, keeping sub-paisa cloud costs visible."""
    if amount <= 0:
        return "₹0.00"
    if round(amount, 2) >= 0.01:
        return f"₹{amount:.2f}"
    return f"₹{amount:.4f}"
