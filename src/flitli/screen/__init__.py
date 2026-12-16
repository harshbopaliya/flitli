"""The screen agent: for apps with no command line, Titli looks at the
screen, and moves the mouse and types like a person, one step at a time."""

from .agent import Action, ScreenAgent, parse_action

__all__ = ["Action", "ScreenAgent", "parse_action"]
