"""The doer's `start` action (hands/program.py): real programs are run, but no
window opens. The desktop is faked, and on Windows the program's console is
made hidden."""

from __future__ import annotations

import subprocess
import sys
import time
import webbrowser

import pytest

from flitli.hands import program

WINDOW_PROGRAM = "if False:\n    import tkinter\n"  # counts as a window program, opens nothing
REAL_PYTHON_FOR = program.python_for


@pytest.fixture(autouse=True)
def no_desktop(monkeypatch):
    if sys.platform == "win32":
        monkeypatch.setattr(subprocess, "CREATE_NEW_CONSOLE", subprocess.CREATE_NO_WINDOW)
    monkeypatch.setattr(program, "_windows", lambda: {})
    monkeypatch.setattr(program, "_to_front", lambda hwnd: None)
    monkeypatch.setattr(program, "_keep_front", lambda *a: None)
    monkeypatch.setattr(program, "python_for", lambda script: sys.executable)
    monkeypatch.setattr(program, "PRINT_S", 60.0)  # ends as soon as the program does
    monkeypatch.setattr(program, "WINDOW_S", 2.0)
    monkeypatch.setattr(program, "SETTLE_S", 0.1)
    started: list[subprocess.Popen] = []
    real = subprocess.Popen

    class Recorded(real):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            started.append(self)

    monkeypatch.setattr(subprocess, "Popen", Recorded)
    program._running.clear()
    yield started
    for script in list(program._running):
        program._close(script)
    for proc in started:
        proc.wait(timeout=30)


@pytest.fixture
def folder(tmp_path):
    made = tmp_path / "my folder (1)"
    made.mkdir()
    return made


def write(folder, source, name="my app.py", encoding="utf-8"):
    path = folder / name
    path.write_text(source, encoding=encoding)
    return path


def test_a_printing_program_in_a_path_with_spaces_gives_back_what_it_printed(folder):
    script = write(folder, "import os\nprint('नमस्ते from', os.path.basename(os.getcwd()))\n")
    said = program.start(str(script))
    assert said.startswith(program.PRINTED), said
    assert "नमस्ते from my folder (1)" in said


def test_a_program_that_prints_nothing_says_so(folder):
    assert "(nothing)" in program.start(write(folder, "x = 1\n"))


def test_long_output_keeps_the_end(folder):
    said = program.start(write(folder, "print('a' * 9000)\nprint('the end')\n"))
    assert "...\n" in said and "the end" in said and len(said) < program.KEEP_CHARS + 200


def test_a_missing_file_and_a_folder_are_reported(folder):
    for path in (folder / "no such.py", folder):
        assert program.start(path) == f"could not start it: there is no file {path}"
    assert not program._running


def test_other_kinds_of_file_are_refused(folder):
    assert "not .txt; use run" in program.start(write(folder, "x", "notes.txt"))


def test_a_web_page_opens_in_the_browser(folder, monkeypatch):
    opened = []
    monkeypatch.setattr(webbrowser, "open", opened.append)
    page = write(folder, "<p>hi</p>", "my page.html")
    assert program.start(page) == "my page.html is open in the web browser"
    assert opened == [page.resolve().as_uri()] and "%20" in opened[0]


def test_a_syntax_error_is_reported_without_running(folder, no_desktop):
    said = program.start(write(folder, "def (:\n"))
    assert said.startswith("could not start it: SyntaxError"), said
    assert not no_desktop


def test_a_file_saved_with_a_byte_order_mark_runs(folder):
    said = program.start(write(folder, "print('fine')\n", encoding="utf-8-sig"))
    assert said.startswith(program.PRINTED) and "fine" in said, said


def test_a_program_that_fails_at_once_gives_the_traceback(folder):
    said = program.start(write(folder, "raise ValueError('broken here')\n"))
    assert said.startswith("could not run it, it stopped with an error"), said
    assert "ValueError: broken here" in said and not program._running


def test_sys_exit_with_a_message_keeps_the_message(folder):
    said = program.start(write(folder, "import sys\nsys.exit('no settings file')\n"))
    assert said.startswith("could not run it") and "no settings file" in said, said


def test_sys_exit_zero_is_success(folder):
    said = program.start(write(folder, "import sys\nprint('done')\nsys.exit(0)\n"))
    assert said.startswith(program.PRINTED), said


def test_a_python_that_cannot_be_started_is_reported(folder, monkeypatch):
    monkeypatch.setattr(program, "python_for", lambda script: str(folder / "gone" / "python"))
    for source in ("print(1)\n", WINDOW_PROGRAM):
        assert program.start(write(folder, source)).startswith("could not start it with "), source


def test_no_python_is_reported(folder, monkeypatch):
    monkeypatch.setattr(program, "python_for", lambda script: "")
    assert "Python is not installed" in program.start(write(folder, "print(1)\n"))


def test_a_relative_path_is_run_with_a_full_one(folder, monkeypatch):
    write(folder, "print('here')\n")
    asked = []
    monkeypatch.setattr(program, "python_for", lambda script: asked.append(script) or sys.executable)
    monkeypatch.chdir(folder.parent)
    assert "here" in program.start(f"{folder.name}/my app.py")
    assert asked[0].is_absolute()


def test_stop_ends_the_wait_and_a_new_start_closes_the_earlier_copy(folder, no_desktop):
    script = write(folder, "import time\ntime.sleep(120)\n")
    began = time.monotonic()
    said = program.start(script, stopped=lambda: True)
    assert time.monotonic() - began < 30
    assert said.startswith("it is running in its own window"), said
    first = program._running[str(script.resolve())]
    program.start(script, stopped=lambda: True)
    first.wait(timeout=30)
    assert program._running[str(script.resolve())] is not first


def test_a_window_program_that_shows_its_window_is_brought_to_front(folder, monkeypatch):
    looks = []
    monkeypatch.setattr(program, "_windows", lambda: {7: "My Game"} if looks.append(1) or len(looks) > 1 else {})
    monkeypatch.setattr(program, "_owner", lambda hwnd: "python")
    fronted = []
    monkeypatch.setattr(program, "_to_front", fronted.append)
    said = program.start(write(folder, WINDOW_PROGRAM + "import time\ntime.sleep(120)\n"))
    assert said == 'it is running: its window "My Game" is in front of the user'
    assert fronted == [7]


@pytest.mark.parametrize("body, expected", [
    ("raise RuntimeError('no display')\n", "RuntimeError: no display"),
    ("", "it ended by itself at once"),
])
def test_a_window_program_that_ends_at_once(folder, monkeypatch, body, expected):
    monkeypatch.setattr(program, "WINDOW_S", 60.0)
    said = program.start(write(folder, WINDOW_PROGRAM + body))
    assert said.startswith("could not") and expected in said, said


def test_stopping_a_window_program_does_not_wait_for_its_window(folder, monkeypatch):
    monkeypatch.setattr(program, "WINDOW_S", 60.0)
    began = time.monotonic()
    said = program.start(write(folder, WINDOW_PROGRAM + "import time\ntime.sleep(120)\n"), stopped=lambda: True)
    assert time.monotonic() - began < 30 and said.startswith("it is running"), said


def test_the_projects_own_python_is_used(folder):
    own = folder / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    own.parent.mkdir(parents=True)
    own.write_bytes(b"")
    assert REAL_PYTHON_FOR(folder / "my app.py") == str(own)
