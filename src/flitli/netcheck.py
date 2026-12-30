"""flitli doctor --net: how long a new connection to each service takes on
this network, against one that is kept open (llm/warm.py, #211). It sends a
HEAD to each service's address, with no key, so nothing is charged.

    flitli doctor --net
    Model (the brain)  api.openai.com          new 812 ms   kept open 141 ms   saves 671 ms
    Speech-to-text     api.sarvam.ai           new 655 ms   kept open 120 ms   saves 535 ms
"""

from __future__ import annotations

import asyncio
import statistics
import time
from typing import Callable

import httpx

TRIES = 3
TIMEOUT = httpx.Timeout(10.0)


async def time_host(url: str, tries: int = TRIES, make: Callable[[], httpx.AsyncClient] | None = None) -> tuple[float, float]:
    """(median ms with a new connection each time, median ms on one kept-open connection) for a HEAD to `url`."""
    make = make or (lambda: httpx.AsyncClient(timeout=TIMEOUT))
    fresh = []
    for _ in range(tries):
        async with make() as client:
            start = time.perf_counter()
            await client.head(url)
            fresh.append((time.perf_counter() - start) * 1000)
    kept = []
    async with make() as client:
        await client.head(url)  # opens the connection
        for _ in range(tries):
            start = time.perf_counter()
            await client.head(url)
            kept.append((time.perf_counter() - start) * 1000)
    return statistics.median(fresh), statistics.median(kept)


def hosts(cfg) -> list[tuple[str, str]]:
    """(what it is, its address) for the services this setup calls over HTTPS."""
    from .llm import get_model
    from .llm.base import origin

    found: list[tuple[str, str]] = []
    picks = [("Model (the brain)", lambda: get_model(cfg.model_spec(), cfg)),
             ("Screen model", lambda: get_model(cfg.screen_spec(), cfg))]
    for label, make in picks:
        try:
            url = getattr(make(), "base_url", "") or ""
        except Exception:  # no key or no model: nothing to time
            continue
        if url.startswith("https://"):
            found.append((label, origin(url)))
    try:
        from .voice.stt import make_stt

        url = getattr(make_stt(cfg.stt_spec(), cfg), "base_url", "") or ""
        if url.startswith("https://"):
            found.append(("Speech-to-text", origin(url)))
    except Exception:
        pass
    seen, out = set(), []
    for label, url in found:
        if url not in seen:
            seen.add(url)
            out.append((label, url))
    return out


def main(cfg, printer=print, timer=time_host) -> int:
    targets = hosts(cfg)
    if not targets:
        printer("No service to time: set a model's key first (flitli doctor shows which keys are found).")
        return 1
    printer("Time to reach each service (a HEAD with no key, median of 3):")
    worst = 0
    for label, url in targets:
        host = httpx.URL(url).host
        try:
            new, kept = asyncio.run(timer(url))
        except Exception as exc:  # unreachable from here
            printer(f"  {label:<18} {host:<36} could not reach it ({type(exc).__name__})")
            worst = 1
            continue
        printer(f"  {label:<18} {host:<36} new {new:4.0f} ms   kept open {kept:4.0f} ms   saves {max(0.0, new - kept):4.0f} ms")
    printer("flitli live keeps these connections open between tasks (keep_warm), so each task saves about that much.")
    return worst
