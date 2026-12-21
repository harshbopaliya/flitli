"""Offline checks for the live input bar, note tool and non-acting guidance."""

from types import SimpleNamespace

import pytest

from flitli.config import Config
from flitli.lanes import Call, Lanes
from flitli.live import Live
from flitli.llm.fake import Fake
from flitli.screen.agent import ScreenAgent, ScreenHooks
from flitli.screen.elements import Snapshot, Element
from flitli.ui.notes import note_options


def test_notes_keep_unicode_newlines_and_only_allow_style_fields():
    events = []
    lanes = Lanes(lambda *a: None, lambda *a: None, post=events.append)
    text = "નમસ્તે\nHello"
    lanes.run(Call("screen_note", {"text": text, "size": 999, "command": "ignored"}))
    lanes.run(Call("screen_note", {"background": "#112233"}))
    lanes.run(Call("screen_note", {"text": ""}))
    assert events == [("note", {"text": text, "size": 32}), ("note", {"background": "#112233"}),
                      ("note", {"text": ""})]
    with pytest.raises(ValueError):
        note_options({"foreground": "invalid"})


def test_correction_reaches_the_foreground_agent_once_and_never_approves():
    live = Live(Config(provider="fake"), lambda e: None, screen=False)
    assert not live.correct_text("too early")
    live._task = SimpleNamespace(done=lambda: False)
    live._asking = True
    assert not live.correct_text("yes")
    assert not live._answer.is_set()
    live._asking = False
    assert live.correct_text("જમણી બાજુ")
    assert live._hold()
    assert live._interject() == "જમણી બાજુ"
    assert not live._hold() and not live._interject()


@pytest.mark.parametrize("action", ["click", "guide", "type", "key"])
def test_guidance_cannot_issue_desktop_input(action):
    import json

    snap = Snapshot("Editor", [Element(1, "Button", "Save", (20, 30, 100, 40))])
    model = Fake(replies=[json.dumps(dict(action=action, target=1, why="Save here", keys="enter", text="x"))])
    shown = []
    agent = ScreenAgent(model, lambda: pytest.fail("unexpected screenshot"), None,
                        ScreenHooks(show=shown.append), controls_only=True, guide_only=True,
                        reader_factory=lambda: SimpleNamespace(snapshot=lambda: snap))
    result = agent.run("Where is Save?")
    if action == "guide":
        assert result == "Shown: Save here"
        assert {"kind": "guide", "box": (20, 30, 100, 40), "why": "Save here"} in shown
    else:
        assert result == "Guidance only: no input was sent."
    assert agent.steps == 0


def test_typing_progress_does_not_restart_animation():
    from flitli.ui.pointer import AgentPointer

    pointer = AgentPointer.__new__(AgentPointer)
    pointer._typing = None
    pointer.typed("hello", 1)
    original = pointer._typing
    pointer.typed("hello", 4)
    assert pointer._typing is original and original["sent"] == 4
