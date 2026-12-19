"""Builds the `gui` step for the main agent: the screen agent with the
person's model, language and yes/no question, or a plain reason why the
screen can't be used right now."""

from __future__ import annotations

from typing import Callable

from .. import languages
from ..config import Config, ConfigError
from .agent import ScreenAgent, ScreenHooks
from .guard import RiskGuard
from .redact import DEFAULT_PRIVATE_APPS


def missing() -> str:
    """System libraries this computer lacks for the screen agent, with how to
    install them, or "". Only Linux uses system libraries directly."""
    from .elements import _system

    other = _system()
    return other.missing() if other and hasattr(other, "missing") else ""


def problem() -> str:
    """Why the screen agent can't run on this computer, or "" (for `flitli doctor`)."""
    from .elements import _system

    other = _system()
    return (other.problem() if other else "") or missing()


def screen_model(cfg: Config):
    """The screen agent's model. With `screen_fast` set, a Router: routine
    steps go to that small fast model, hard ones (screenshots, a bad answer)
    to the screen model."""
    from ..llm import Router, get_model

    strong = get_model(cfg.screen_spec(), cfg)
    fast = get_model(cfg.screen_fast, cfg) if cfg.screen_fast else None
    return Router(fast=fast, strong=strong) if fast else strong


def make_gui(cfg: Config, language: str, confirm: Callable[[str], bool],
             log: Callable[[str], None] = lambda s: None,
             point: Callable[[int, int, str], None] = lambda x, y, why: None,
             stopped: Callable[[], bool] = lambda: False,
             show: Callable[[dict], None] = lambda e: None,
             dry_run: bool = False) -> Callable[[str], str]:
    """A function goal -> result text, for Hooks.gui. It never raises: when
    the screen agent can't run, the result says why, so the main agent can
    tell the person (in their language) or find another way."""

    def unavailable(reason: str) -> Callable[[str], str]:
        return lambda goal: f"the screen agent can't run: {reason}"

    try:
        import mss  # noqa: F401  (the screen extra)
        import PIL  # noqa: F401

        from ..llm import get_model
        from . import capture
        from .control import make_control
        from .elements import foreground_title, make_reader
        from .watch import Watcher

        why = missing()
        if why:  # say how to install them, rather than fail later with no list of controls
            return unavailable(why)
        model = screen_model(cfg)
        guard_model = get_model(cfg.screen_guard_model, cfg) if (cfg.screen_guard and cfg.screen_guard_model) else None
        guard = RiskGuard(model=guard_model, enabled=cfg.screen_guard)
        control = make_control()
    except ConfigError as exc:
        return unavailable(str(exc))
    except ImportError as exc:
        return unavailable(f'{exc}. Install it with: pip install -e ".[screen]"')
    except RuntimeError as exc:  # a missing permission, a Wayland session, ...
        return unavailable(str(exc))
    agent = ScreenAgent(model, capture.take, control,
                        ScreenHooks(point=point, confirm=confirm, log=log, stopped=stopped, show=show),
                        language=languages.name(language) if language else "English",
                        watcher=Watcher(), reader_factory=make_reader, dry_run=dry_run, guard=guard,
                        private_apps=cfg.private_apps or DEFAULT_PRIVATE_APPS,
                        screen_debug=cfg.screen_debug,
                        debug_dir=f"{cfg.data_dir}/debug" if cfg.screen_debug else "",
                        front_title=foreground_title)
    return agent.run
