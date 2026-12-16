"""A scripted model for demos and tests: no key, no network.

Replies come from FLITLI_FAKE_REPLIES (turns separated by a line with
three dashes), else a short demo that lists the home folder and finishes."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import AsyncIterator

from .base import Message, Usage

DEMO = ['say "Demo: I will look at your home folder."\ntree "~"', 'done "Demo finished. Pick a real model with --provider to do real tasks."']


@dataclass
class Fake:
    model: str = "demo"
    replies: list[str] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    seen: list[list[Message]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.replies:
            script = os.environ.get("FLITLI_FAKE_REPLIES", "")
            self.replies = [r.strip() for r in script.split("\n---\n")] if script else list(DEMO)

    @property
    def name(self) -> str:
        return f"fake:{self.model}"

    async def warm(self) -> None:
        """Nothing to connect to."""

    async def stream(self, messages: list[Message], max_tokens: int = 1500) -> AsyncIterator[str]:
        self.seen.append(list(messages))
        yield self.replies.pop(0) if self.replies else 'done "The script ran out of replies."'
