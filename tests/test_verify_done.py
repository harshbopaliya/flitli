"""Issue #84: Flitli checks a task really worked before it says done.

CLI agent: files named by a successful write must exist and not be empty when
done is written, else the problem goes back to the model and the task goes on.
All offline, no model call for the file checks."""

from __future__ import annotations

import asyncio

from flitli.hands import filetree
from flitli.hands.agent import DoAgent, Hooks
from flitli.hands.filetree import FileTree
from flitli.llm import Fake


def _agent(tmp_path, replies):
    return DoAgent(Fake(replies=replies), Hooks(confirm=lambda _: True, say=lambda _: None),
                   str(tmp_path / "data"), cwd=str(tmp_path),
                   tree=FileTree(tmp_path / "data", [tmp_path]))


# ------------------------------------------------- the offline file check
def test_check_written_passes_for_real_files_and_flags_bad_ones(tmp_path):
    agent = _agent(tmp_path, [])
    assert agent._check_written() is None  # nothing written yet: no check applies

    agent.write("good.txt", "hello")
    assert agent._check_written() is None  # a real, non-empty file passes, with no model call

    agent.write("empty.txt", "")
    problem = agent._check_written()
    assert problem is not None and "empty.txt" in problem and "empty" in problem

    agent.write("gone.txt", "x")
    (tmp_path / "gone.txt").unlink()  # vanished after a successful write
    problem = agent._check_written()
    assert problem is not None and "gone.txt" in problem


# ------------------------------------------------- done after a bad write
def test_done_after_empty_write_is_refused_then_finishes(tmp_path):
    # write an empty file, say done (refused), write real content, say done (accepted)
    agent = _agent(tmp_path, [
        'write "note.txt" <<EOF\nEOF',          # creates an empty file
        'done "saved"',                          # refused: the file is empty
        'write "note.txt" <<EOF\nhello\nEOF',    # now it has content
        'done "saved"',                          # accepted
    ])
    out = asyncio.run(agent.run("make note.txt"))
    assert out.done is True
    assert "hello" in (tmp_path / "note.txt").read_text()
    # the first done was refused and the task went on, so done ran twice
    assert sum(1 for step in out.steps if step.startswith("done")) == 2


def test_done_passes_straight_through_when_the_file_is_good(tmp_path):
    agent = _agent(tmp_path, ['write "ok.txt" <<EOF\nhi\nEOF', 'done "saved"'])
    out = asyncio.run(agent.run("make ok.txt"))
    assert out.done is True
    assert "hi" in (tmp_path / "ok.txt").read_text()
    assert sum(1 for step in out.steps if step.startswith("done")) == 1  # accepted first time, no extra turn
