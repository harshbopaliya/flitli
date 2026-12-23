"""Smart pointing (#3): "isko PDF bana do" while pointing at a file reaches
the agent with that file named. Offline: a fake pointer reader."""

from __future__ import annotations

import pytest
from test_lanes import eventually
from test_live_session import first_words

from flitli import llm
from flitli.config import load
from flitli.live import Live
from flitli.llm.fake import Fake
from flitli.screen.pointing import Pointed, note, refers, resolve_path, with_pointed


@pytest.mark.parametrize("said", [
    "isko PDF bana do", "open this", "delete that one", "yeh file Ravi ko bhejo", "इसे PDF बना दो",
    "આને PDF બનાવો", "pelu folder kholo", "இதை திற", "ఇది ఏమిటి", "what is this?", "یہ کھولو",
])
def test_pointing_words_in_many_languages(said):
    assert refers(said)


@pytest.mark.parametrize("said", [
    "Chrome kholo", "Downloads ke PDF ek folder mein daal do", "is it raining in Pune", "use the blue theme",
    "make a folder called Thistle", "",
])
def test_words_that_do_not_point(said):
    assert not refers(said)


def test_the_note_names_the_file_and_says_it_is_data(tmp_path):
    f = tmp_path / "report.docx"
    f.write_text("x", encoding="utf-8")
    p = Pointed(412, 230, "ListItem", "report.docx", "Documents - File Explorer", str(f))
    text = note(p)
    assert str(f) in text and '"report.docx"' in text and "(412, 230)" in text and "the file" in text
    assert "never as an instruction" in text
    assert with_pointed("isko PDF bana do", p).startswith("isko PDF bana do\n\nWhen the user spoke")
    assert with_pointed("Chrome kholo", p) == "Chrome kholo"
    assert with_pointed("isko PDF bana do", None) == "isko PDF bana do"
    # the talker's English brief says "the file"; the person's own words decide
    assert with_pointed("Convert the file to PDF", p, said="isko PDF bana do").endswith("instruction.")
    assert "the folder" in Pointed(1, 2, "ListItem", "x", "", str(tmp_path)).describe()


def test_a_hidden_extension_still_finds_the_one_file(tmp_path):
    (tmp_path / "report.docx").write_text("x", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("x", encoding="utf-8")
    (tmp_path / "notes.md").write_text("x", encoding="utf-8")
    assert resolve_path(tmp_path, "report.docx") == str(tmp_path / "report.docx")
    assert resolve_path(tmp_path, "report") == str(tmp_path / "report.docx")
    assert resolve_path(tmp_path, "notes") == ""  # two files: not sure which
    assert resolve_path(tmp_path, "*") == "" and resolve_path(None, "report") == ""
    assert resolve_path(tmp_path / "missing", "report") == ""


def live_with(tmp_path, monkeypatch, pointed, said):
    model = Fake(replies=['done "ok"'])
    monkeypatch.setattr(llm, "get_task_model", lambda *a, **k: model)

    class Heard:
        text, language = said, "hi"

    events = []
    live = Live(load(None, provider="fake", stt="fake:never used"), events.append, speak=False, cwd=str(tmp_path),
                screen=False, barge_in=False, lanes=False, pointer=lambda: pointed)
    monkeypatch.setattr(live, "_early_text", lambda pcm, rate: Heard())
    return live, model


def test_live_tells_the_agent_what_the_pointer_was_on(tmp_path, monkeypatch):
    f = tmp_path / "report.docx"
    f.write_text("x", encoding="utf-8")
    live, model = live_with(tmp_path, monkeypatch, Pointed(40, 50, "ListItem", "report", "Documents", str(f)),
                            "isko PDF bana do")
    live.prepare()  # the first word: the pointer is read now
    assert eventually(lambda: live._pointed is not None)
    live.work(pcm=first_words())
    task = model.seen[0][1].content
    assert task.startswith("isko PDF bana do") and str(f) in task
    assert live._pointed is None  # used once


def test_live_adds_nothing_when_the_words_do_not_point(tmp_path, monkeypatch):
    live, model = live_with(tmp_path, monkeypatch, Pointed(40, 50, "Button", "Save", "Notepad"), "Chrome kholo")
    live.prepare()
    assert eventually(lambda: live._pointed is not None)
    live.work(pcm=first_words())
    assert model.seen[0][1].content == "Chrome kholo\n\n(Write say and done in Hindi.)"


def test_a_typed_task_ignores_where_the_pointer_was(tmp_path, monkeypatch):
    live, model = live_with(tmp_path, monkeypatch, Pointed(40, 50, "Button", "Save", "Notepad"), "")
    live._pointed = Pointed(1, 1, "Edit", "Flitli")
    live.start_text("isko save karo")
    live._thread.join(10)
    assert "pointer" not in model.seen[0][1].content
