"""Builds the `gui` step for the main agent: the screen agent with the
person's model, language and yes/no question, or a plain reason why the
screen can't be used right now."""

from __future__ import annotations

import os
import sys
from functools import partial
from typing import Callable

from .. import languages
from ..config import Config, ConfigError
from .agent import ScreenAgent, ScreenHooks
from .audit import AuditLog
from .guard import RiskGuard
from .redact import DEFAULT_PRIVATE_APPS
from .skills import SkillBook


def screen_model(cfg: Config):
    """The screen agent's model. With `screen_fast` set (or speed fast), a Router: routine
    steps go to that small fast model, hard ones (screenshots, a bad answer)
    to the screen model."""
    from ..llm import Router, get_model

    strong = get_model(cfg.screen_spec(), cfg)
    fast_spec = cfg.screen_fast_spec()
    fast = get_model(fast_spec, cfg) if fast_spec else None
    return Router(fast=fast, strong=strong) if fast else strong


def make_gui(cfg: Config, language: str, confirm: Callable[[str], bool],
             log: Callable[[str], None] = lambda s: None,
             point: Callable[[int, int, str], None] = lambda x, y, why: None,
             stopped: Callable[[], bool] = lambda: False,
             show: Callable[[dict], None] = lambda e: None,
             dry_run: bool = False, hold: Callable[[], bool] = lambda: False,
             hide_overlay: Callable[[bool], None] | None = None,
             gate: Callable[[], bool] = lambda: True, guide_only: bool = False,
             live_screen=None, slow: Callable[[float], None] = lambda s: None) -> Callable[[str], str]:
    """A function goal -> result text, for Hooks.gui. It never raises: when
    the screen agent can't run, the result says why, so the main agent can
    tell the person (in their language) or find another way."""

    def unavailable(reason: str) -> Callable[[str], str]:
        return lambda goal: f"the screen agent can't run: {reason}"

    portable = sys.platform != "win32"
    controls_only = portable or cfg.controls_only
    try:
        import mss  # noqa: F401  (the screen extra)
        import PIL  # noqa: F401

        from ..llm import get_model
        from . import capture
        from .control import Windows
        from .elements import Reader, foreground_title
        from .stream import Stream, front_monitor, windows_by_monitor
        from .watch import Watcher

        if portable:
            from .portable import desktop

            control, reader = desktop()
        else:
            control, reader = Windows(), Reader
        model = get_model(cfg.screen or cfg.model_spec(), cfg) if controls_only else screen_model(cfg)
        guard_model = get_model(cfg.screen_guard_model, cfg) if (cfg.screen_guard and cfg.screen_guard_model) else None
        guard = RiskGuard(model=guard_model, enabled=cfg.screen_guard)
    except ConfigError as exc:
        return unavailable(str(exc))
    except (ImportError, RuntimeError) as exc:
        return unavailable(f'{exc}. Install it with: pip install -e ".[screen]"')
    pace = cfg.speed_settings()
    agent = ScreenAgent(model, partial(capture.take, fmt=cfg.screenshot_format), control,
                        ScreenHooks(point=point, confirm=confirm, log=log, stopped=stopped, show=show, hold=hold,
                                    gate=gate, slow=slow),
                        language=languages.name(language) if language else "English",
                        watcher=None if controls_only else Watcher(fmt=cfg.screenshot_format, quiet_s=pace.quiet_s),
                        reader_factory=reader, live_screen=live_screen, dry_run=dry_run, guard=guard,
                        controls_only=controls_only,
                        guide_only=guide_only,
                        typing_cps={"careful": 20, "quick": 150}.get(cfg.action_speed, 45),
                        private_apps=cfg.private_apps or DEFAULT_PRIVATE_APPS,
                        screen_debug=cfg.screen_debug,
                        debug_dir=f"{cfg.data_dir}/debug" if cfg.screen_debug else "",
                        front_title=foreground_title,
                        hide_overlay=hide_overlay, settle_s=pace.settle_s,
                        stream=None if controls_only else Stream(fmt=cfg.screenshot_format),
                        front_monitor=None if controls_only else front_monitor,
                        monitor_windows=windows_by_monitor,
                        drag_pause_s=max(0, int(getattr(cfg, "drag_pause_ms", 20))) / 1000,
                        instructions=cfg.standing().text if hasattr(cfg, "standing") else "",
                        audit=AuditLog(cfg.data_dir, enabled=bool(getattr(cfg, "audit_log", True))),
                        skills=None if dry_run or guide_only else
                        SkillBook(cfg.data_dir, enabled=os.environ.get("FLITLI_SKILLS", "1") != "0"))
    return agent.run
