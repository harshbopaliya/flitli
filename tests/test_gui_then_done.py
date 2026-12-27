"""A gui step and done in one reply (#207): done is said at once when the
screen step finished, and waits a turn when it did not. Offline: a scripted
model and a fake screen agent."""

from __future__ import annotations

import asyncio

import pytest

from flitli.hands.agent import DoAgent, Hooks
from flitli.hands.filetree import FileTree


class Scripted:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    async def stream(self, messages, max_tokens=8000):
        self.calls += 1
        yield self.replies.pop(0)


def run(tmp_path, replies, screen_says):
    said = []
    hooks = Hooks(confirm=lambda q: True, say=said.append, gui=lambda goal: screen_says)
    model = Scripted(replies)
    agent = DoAgent(model, hooks, str(tmp_path / "data"), language="en", cwd=str(tmp_path),
                    tree=FileTree(tmp_path / "data", roots=[tmp_path]))
    out = asyncio.run(agent.run("type hello in Notepad"))
    return out, model, said


def test_done_after_a_finished_screen_step_needs_no_second_call(tmp_path):
    out, model, said = run(tmp_path, ['gui "type hello in Notepad"\ndone "Typed hello in Notepad."'],
                           "typed hello in the Notepad window")
    assert out.done and said[-1] == "Typed hello in Notepad."
    assert model.calls == 1


@pytest.mark.parametrize("screen_says", [
    "could not do it on screen: Notepad is not open",
    "the user moved the mouse and took over, so nothing more was done on screen",
    "The confirmed screen action was sent, but its outcome could not be verified. Check the screen before continuing.",
    "blocked by safety guard: deletes files. Nothing more was done on screen.",
    "stopped after 20 screen steps without finishing",
    "Guidance only: no input was sent.",
])
def test_done_waits_when_the_screen_step_did_not_finish(tmp_path, screen_says):
    out, model, said = run(tmp_path, ['gui "type hello in Notepad"\ndone "Typed hello."',
                                      'cannot "The screen step did not finish."'], screen_says)
    assert model.calls == 2 and not out.done
    assert "Typed hello." not in said
