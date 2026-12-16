"""Builds the `gui` step for the main agent: the screen agent with the
person's model, language and yes/no question, or a plain reason why the
screen can't be used right now."""

from __future__ import annotations

import os
import sys
from typing import Callable

from .. import languages
from ..config import Config, ConfigError
from .agent import ScreenAgent, ScreenHooks


def screen_model(cfg: Config):
    """The screen agent's model. With `screen_fast` set, a Router: routine
    steps go to that small fast model, hard ones (screenshots, a bad answer)
    to the screen model."""
    from ..llm import Router, get_model

    strong = get_model(cfg.screen_spec(), cfg)
    fast = get_model(cfg.screen_fast, cfg) if cfg.screen_fast else None
    for m in (strong, fast):
        if hasattr(m, "reasoning"):  # a screen step is a quick pick from a list: little thinking needed
            m.reasoning = os.environ.get("FLITLI_SCREEN_REASONING", "none")
    return Router(fast=fast, strong=strong) if fast else strong


def make_gui(cfg: Config, language: str, confirm: Callable[[str], bool],
             log: Callable[[str], None] = lambda s: None,
             point: Callable[[int, int, str], None] = lambda x, y, why: None,
             stopped: Callable[[], bool] = lambda: False,
             show: Callable[[dict], None] = lambda e: None) -> Callable[[str], str]:
    """A function goal -> result text, for Hooks.gui. It never raises: when
    the screen agent can't run, the result says why, so the main agent can
    tell the person (in their language) or find another way."""

    def unavailable(reason: str) -> Callable[[str], str]:
        return lambda goal: f"the screen agent can't run: {reason}"

    if sys.platform != "win32":
        return unavailable("it works on Windows for now")
    try:
        import mss  # noqa: F401  (the screen extra)
        import PIL  # noqa: F401

        from . import capture
        from .control import Windows
        from .elements import Reader
        from .watch import Watcher

        model = screen_model(cfg)
        control = Windows()
    except ConfigError as exc:
        return unavailable(str(exc))
    except (ImportError, RuntimeError) as exc:
        return unavailable(f'{exc}. Install it with: pip install -e ".[screen]"')
    agent = ScreenAgent(model, capture.take, control,
                        ScreenHooks(point=point, confirm=confirm, log=log, stopped=stopped, show=show),
                        language=languages.name(language) if language else "English",
                        watcher=Watcher(), reader_factory=Reader)
    return agent.run
