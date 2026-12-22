"""flitli live: the flow behind the floating bar (no window, no network)."""

from __future__ import annotations

import threading

from conftest import last_state

from flitli.config import load
from flitli.live import Live, pretty_step


def _live(tmp_path, monkeypatch, replies, stt="fake:Desktop par notes.txt banao"):
    monkeypatch.setenv("FLITLI_FAKE_REPLIES", "\n---\n".join(replies))
    cfg = load(None, provider="fake", stt=stt)
    events: list[tuple] = []
    return Live(cfg, events.append, speak=False, cwd=str(tmp_path)), events


def kinds(events):
    return [e[1] for e in events if e[0] == "state"]


def test_spoken_task_runs_and_reports_each_step(tmp_path, monkeypatch):
    live, events = _live(tmp_path, monkeypatch, ['write "notes.txt" <<EOF\nnamaste\nEOF', 'done "notes.txt bana di"'])
    live.work(pcm=b"\0\0" * 1600)
    assert ("heard", "Desktop par notes.txt banao") in events
    assert kinds(events) == ["hearing", "thinking", "acting", "speaking", "speaking", "done"]
    assert ("state", "speaking", f'Making the file "notes.txt" in {tmp_path}', "") in events  # name and place (#86)
    assert ("state", "acting", "Writing notes.txt", "Desktop par notes.txt banao") in events
    assert last_state(events)[2] == "notes.txt bana di"
    assert (tmp_path / "notes.txt").read_text(encoding="utf-8") == "namaste\n"


def test_question_waits_for_the_answer(tmp_path, monkeypatch):
    (tmp_path / "a.txt").write_text("old", encoding="utf-8")
    live, events = _live(tmp_path, monkeypatch, ['write "a.txt" <<EOF\nnew\nEOF', 'done "ok"'])
    posted = live.post

    def post(event):  # answer yes as soon as the bar would show the question
        posted(event)
        if event[:2] == ("state", "asking"):
            threading.Timer(0.05, live.answer, args=(True,)).start()

    live.post = post
    live.work(text="a.txt badlo")
    assert "asking" in kinds(events)
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "new\n"


def test_stop_during_a_question_runs_nothing_more(tmp_path, monkeypatch):
    (tmp_path / "a.txt").write_text("old", encoding="utf-8")
    live, events = _live(tmp_path, monkeypatch, ['write "a.txt" <<EOF\nnew\nEOF', 'done "ok"'])
    posted = live.post

    def post(event):
        posted(event)
        if event[:2] == ("state", "asking"):
            threading.Timer(0.05, live.stop).start()

    live.post = post
    live.work(text="a.txt badlo")
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "old"
    assert last_state(events)[1:3] == ("idle", "Stopped")


def test_nothing_heard_is_a_plain_message(tmp_path, monkeypatch):
    live, events = _live(tmp_path, monkeypatch, ['done "x"'], stt="fake:")
    live.work(pcm=b"\0\0")
    assert last_state(events)[1:3] == ("error", "I didn't catch that")


def test_pretty_steps_are_plain():
    assert pretty_step('write "C:/x/game/snake.py" <<EOF') == "Writing snake.py"
    assert pretty_step('write "a/b.py" <<EOF  (12 lines)') == "Writing b.py"
    assert pretty_step('browser open https://irctc.co.in') == "Opening https://irctc.co.in"
    assert pretty_step('app libreoffice --headless') == "Using libreoffice"
    assert pretty_step('run "New-Item x"').startswith("Running: New-Item")


def test_questions_are_answered_by_voice(tmp_path, monkeypatch):
    for heard, expected in (("haan ji, kar do", "new\n"), ("नहीं, मत करो", "old")):
        (tmp_path / "a.txt").write_text("old", encoding="utf-8")
        live, events = _live(tmp_path, monkeypatch, ['write "a.txt" <<EOF\nnew\nEOF', 'done "ok"'], stt=f"fake:{heard}")
        live.listen = lambda: b"\x01\x00" * 1600  # someone answered aloud
        live.work(text="a.txt badlo")
        assert (tmp_path / "a.txt").read_text(encoding="utf-8") == expected
        assert "asking" in kinds(events) and "listening" in kinds(events)


def test_yes_and_no_in_many_languages():
    from flitli.languages import is_yes

    for text in ("haan", "हाँ, कर दो", "હા", "yes please", "ji", "ஆம்"):
        assert is_yes(text), text
    for text in ("nahi", "नहीं", "ના", "no", "haan... nahi nahi", "", "pata nahi"):
        assert not is_yes(text), text


def test_overlay_module_loads_without_a_window():
    from importlib import resources

    import flitli.overlay as overlay

    assert overlay.SIZE > overlay.ICON
    assert (resources.files("flitli") / "data" / "mark-56.png").is_file()


def test_spoken_task_reuses_warmed_model_and_falls_back(tmp_path, monkeypatch):
    from flitli.llm.base import ModelError
    from flitli.llm.fake import Fake

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-1")
    monkeypatch.setenv("GEMINI_API_KEY", "sk-gem-1")

    warmed_calls = []

    class NamedFake(Fake):
        @property
        def name(self) -> str:
            return self.model

    class WarmedPrimary(NamedFake):
        async def warm(self):
            warmed_calls.append("warmed")

        async def stream(self, messages, max_tokens=1500):
            raise ModelError("HTTP 429: overloaded")
            yield ""

    class BackupModel(NamedFake):
        pass

    made = []

    def fake_get_model(spec, cfg, client=None):
        made.append(spec)
        if spec == "anthropic:claude-haiku-5-5":
            return WarmedPrimary(model=spec)
        if spec == "gemini:gemini-3.5-flash":
            return BackupModel(model=spec, replies=['done "spoken fallback ok"'])
        raise AssertionError(f"unexpected spec {spec}")

    monkeypatch.setattr("flitli.llm.get_model", fake_get_model)
    cfg = load(None, stt="fake:convert report.docx and then email it")
    events: list[tuple] = []
    live = Live(cfg, events.append, speak=False, screen=False, cwd=str(tmp_path))

    # _warm() warms anthropic:claude-haiku-5-5; spoken task reuses it cleanly and falls back to Gemini.
    live._warm()
    assert warmed_calls == ["warmed"]
    made.clear()
    live.work(pcm=b"\0\0" * 1600)

    # Reused warmed primary instead of creating a duplicate instance for anthropic:claude-haiku-5-5.
    assert made == ["gemini:gemini-3.5-flash"]
    assert any(
        e[:2] == ("state", "acting") and "anthropic:claude-haiku-5-5 failed; switched to gemini:gemini-3.5-flash" in e[2]
        for e in events
    )
    assert last_state(events)[:3] == ("state", "done", "spoken fallback ok")

    # Spoken task using warmed primary directly succeeds without instantiating another primary model.
    live2 = Live(cfg, events.append, speak=False, screen=False, cwd=str(tmp_path))
    monkeypatch.setattr("flitli.llm.get_model", lambda spec, c, client=None: (
        made.append(spec) or NamedFake(model=spec, replies=['done "warmed direct ok"'])
    ))
    made.clear()
    live2._warm()
    assert made == ["anthropic:claude-haiku-5-5"]
    made.clear()
    live2.work(pcm=b"\0\0" * 1600)
    # Long task reuses warmed anthropic:claude-haiku-5-5; only backup candidate is instantiated lazily by get_task_model
    assert "anthropic:claude-haiku-5-5" not in made
    assert last_state(events)[:3] == ("state", "done", "warmed direct ok")
