"""flitli doctor --live (#174): try each live voice service for real.

Fixes for the live talkers (Gemini Live, OpenAI Realtime, Sarvam) can only be
proven against the real servers. This opens each talker whose key is set,
sends one short text turn, and reports whether it started, what it said,
whether its own audio came (#168), and how long that took. A failure shows the
server's own error line, so it can be reported as it is."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass

LANES = ("gemini-live", "openai-live", "sarvam")
NAMES = {"gemini-live": "Gemini Live", "openai-live": "OpenAI Realtime", "sarvam": "Sarvam"}
PROMPT = "This is a connection test. Reply with exactly one word: OK"
TIMEOUT_S = 25.0


@dataclass
class Check:
    lane: str
    model: str = ""
    ok: bool = False
    skipped: str = ""  # why it was not tried (no key)
    error: str = ""
    reply: str = ""
    open_ms: float = 0.0
    reply_ms: float = 0.0
    audio_s: float = 0.0  # seconds of the talker's own voice that came

    def line(self) -> str:
        name = NAMES.get(self.lane, self.lane) + (f" ({self.model})" if self.model else "")
        if self.skipped:
            return f"  {name}: not tried, {self.skipped}"
        if not self.ok:
            return f"  {name}: FAILED. {self.error}"
        said = f'replied "{self.reply[:60]}"' if self.reply else "replied with no words"
        voice = f", {self.audio_s:.1f} s of its own voice" if self.audio_s else ""
        return f"  {name}: OK, connected in {self.open_ms:.0f} ms, {said} in {self.reply_ms:.0f} ms{voice}"


def _model_of(talker) -> str:
    model = getattr(talker, "model", "")
    return model if isinstance(model, str) else str(getattr(model, "name", "") or "")


async def _try(talker, timeout_s: float) -> Check:
    check = Check("", _model_of(talker))
    start = time.perf_counter()
    try:
        await asyncio.wait_for(talker.open(), timeout_s)
        check.open_ms = (time.perf_counter() - start) * 1000
        asked = time.perf_counter()
        heard = await asyncio.wait_for(talker.say(PROMPT), timeout_s)
        check.reply_ms = (time.perf_counter() - asked) * 1000
        check.reply = " ".join((heard.reply or "").split())
        audio = getattr(heard, "audio", None)
        if audio is not None:
            await asyncio.to_thread(audio.wait, 5.0)
            check.audio_s = audio.samples() / max(1, audio.rate)
        check.ok = bool(check.reply or check.audio_s or heard.calls)
        if not check.ok:
            check.error = "it connected but sent no reply"
    except asyncio.TimeoutError:
        check.error = f"no answer in {timeout_s:g} s"
    except Exception as exc:  # the server's own words, as plain as they come
        from ..cli import friendly

        check.error = friendly(exc)
    finally:
        try:
            await asyncio.wait_for(talker.close(), 5.0)
        except Exception:
            pass
    return check


def run(cfg, lanes=LANES, make=None, timeout_s: float = TIMEOUT_S) -> list[Check]:
    """Try each lane in `lanes` whose keys are set. `make(cfg, lane)` builds
    its talker (tests pass fakes)."""
    from .talker import lane_ready, make_talker

    make = make or (lambda cfg, lane: make_talker(cfg, cfg.language, lane))
    out = []
    for lane in lanes:
        if not lane_ready(cfg, lane):
            needs = {"gemini-live": "GEMINI_API_KEY", "openai-live": "OPENAI_API_KEY",
                     "sarvam": "SARVAM_API_KEY and a model key"}[lane]
            out.append(Check(lane, skipped=f"no {needs}"))
            continue
        try:
            talker = make(cfg, lane)
        except Exception as exc:
            from ..cli import friendly

            out.append(Check(lane, error=friendly(exc)))
            continue
        talker.on_audio = None  # nothing plays here: only measured
        check = asyncio.run(_try(talker, timeout_s))
        check.lane = lane
        out.append(check)
    return out


def main(cfg, lanes=LANES, make=None) -> int:
    print("Trying each live voice service with one short text turn (a fraction of a rupee each):")
    checks = run(cfg, lanes, make)
    for c in checks:
        print(c.line(), flush=True)
    failed = [c for c in checks if not c.ok and not c.skipped]
    tried = [c for c in checks if not c.skipped]
    if not tried:
        print("No live voice service has a key set.")
        return 1
    return 1 if failed else 0
