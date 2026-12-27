"""Learned skills: a goal that went well runs again with no model call, by
control kind and name, and hands back to the model when the screen differs."""

import json

from flitli.llm.fake import Fake
from flitli.screen.agent import ScreenAgent, ScreenHooks
from flitli.screen.capture import Shot
from flitli.screen.elements import Snapshot
from flitli.screen.skills import RETIRE_AFTER, SkillBook, Step, goal_key
from test_screen import FakeControl, FakeReader, pick, raw


def shot():
    return Shot(b"\x89PNG fake", width=1000, height=500, scale=2.0, left=10, top=0)


def notepad():
    return Snapshot("Untitled - Notepad", pick([raw("Button", "New tab", (10, 10, 60, 30)),
                                                raw("Edit", "Text editor", (10, 60, 800, 400)),
                                                raw("MenuItem", "File", (80, 10, 40, 20))]))


def run(goal, replies, book, reader=None, control=None):
    model = Fake(replies=[json.dumps(r) for r in replies])
    reader = reader or FakeReader(notepad())
    c = control or FakeControl()
    a = ScreenAgent(model, shot, c, ScreenHooks(), language="Hindi", settle_s=0,
                    reader_factory=lambda: reader, skills=book)
    return a.run(goal), model, c


TASK = [{"actions": [{"action": "click", "target": 1, "why": "new tab"},
                     {"action": "type", "text": "I am Flitli", "why": "write"}]},
        {"action": "done", "summary": "Written in a new tab."}]


def test_a_goal_done_once_runs_again_with_no_model_call(tmp_path):
    book = SkillBook(str(tmp_path))
    first, model, c1 = run("Write I am Flitli in a new Notepad tab", TASK, book)
    assert first == "Written in a new tab." and len(model.seen) == 2
    skill = book.find("write i am flitli in a new notepad tab.", "Notepad")  # case and full stop don't matter
    assert [s.action for s in skill.steps] == ["click", "type"] and skill.steps[0].name == "New tab"
    again, model2, c2 = run("Write I am Flitli in a new Notepad tab", [], book)
    assert again == "Written in a new tab."
    assert model2.seen == []  # no model call at all
    assert c2.calls == c1.calls  # the same clicks and typing
    assert book.find("Write I am Flitli in a new Notepad tab", "Notepad").uses == 1


def test_a_control_that_moved_is_found_again_by_its_name(tmp_path):
    book = SkillBook(str(tmp_path))
    run("new tab please", TASK, book)
    moved = Snapshot("Untitled - Notepad", pick([raw("MenuItem", "File", (80, 10, 40, 20)),
                                                 raw("Edit", "Text editor", (10, 60, 800, 400)),
                                                 raw("Button", "New tab", (500, 10, 60, 30))]))
    result, model, c = run("new tab please", [], book, reader=FakeReader(moved))
    assert model.seen == [] and c.calls[0][:3] == ("click", 530, 25)  # its new place


def test_a_missing_control_hands_the_rest_to_the_model(tmp_path):
    book = SkillBook(str(tmp_path))
    run("new tab please", TASK, book)
    bare = Snapshot("Untitled - Notepad", pick([raw("Edit", "Text editor", (10, 60, 800, 400))]))
    result, model, c = run("new tab please", [{"action": "fail", "summary": "no tab button"}], book,
                           reader=FakeReader(bare))
    assert "no tab button" in result and c.calls == []
    assert 'found no Button "New tab"' in model.seen[0][-1].content  # the model is told why
    assert book.find("new tab please", "Notepad").failures == 1


def test_a_skill_that_fails_twice_is_dropped(tmp_path):
    book = SkillBook(str(tmp_path))
    book.learn("g", "Notepad", [Step("click", "Button", "Gone")], "ok")
    for _ in range(RETIRE_AFTER):
        book.failed("g", "Notepad")
    assert book.find("g", "Notepad") is None


def test_risky_or_pixel_steps_are_never_learned(tmp_path):
    book = SkillBook(str(tmp_path))
    run("click somewhere", [{"action": "click", "x": 100, "y": 50, "why": "there"},
                            {"action": "done", "summary": "ok"}], book)
    run("send it", [{"action": "click", "target": 1, "why": "send", "risky": True},
                    {"action": "done", "summary": "sent"}], book)
    assert book.find("click somewhere", "Notepad") is None and book.find("send it", "Notepad") is None


def test_another_app_in_front_does_not_use_the_skill(tmp_path):
    book = SkillBook(str(tmp_path))
    run("new tab please", TASK, book)
    paint = Snapshot("Untitled - Paint", pick([raw("Button", "New tab", (10, 10, 60, 30))]))
    _, model, _ = run("new tab please", [{"action": "done", "summary": "nothing to do"}], book,
                      reader=FakeReader(paint))
    assert len(model.seen) == 1  # asked the model as usual


def test_a_damaged_file_is_ignored(tmp_path):
    (tmp_path / "skills.json").write_text("{not json", encoding="utf-8")
    book = SkillBook(str(tmp_path))
    assert book.find("x", "Notepad") is None
    book.learn("x", "Notepad", [Step("key", keys="ctrl+n")], "ok")
    assert book.find("x", "Notepad").steps[0].keys == "ctrl+n"


def test_goal_key_ignores_case_spacing_and_end_marks():
    assert goal_key("  Open   the File menu! ", "Notepad") == goal_key("open the file menu", "notepad")
    assert goal_key("फ़ाइल खोलो।", "Notepad") == goal_key("फ़ाइल खोलो", "Notepad")
