"""flitli do confirms a task really worked before saying done (issue #84):
the files a write step named must be on disk, and not empty unless the model
wrote them empty on purpose. This builds on the done-held-back checks already
in the action loop; it does not add a second path. Offline, no model call, no
network."""

from __future__ import annotations

import asyncio

from flitli.hands.agent import DoAgent, Hooks
from flitli.hands.filetree import FileTree


class _Scripted:
    def __init__(self, replies):
        self.replies = list(replies)
        self.seen = []

    async def stream(self, messages, max_tokens=8000):
        self.seen.append(list(messages))
        yield self.replies.pop(0)


def _run(tmp_path, replies, confirm=True):
    said: list[str] = []
    hooks = Hooks(confirm=lambda q: confirm, say=said.append)
    tree = FileTree(tmp_path / "data", roots=[tmp_path])
    model = _Scripted(replies)
    agent = DoAgent(model, hooks, str(tmp_path / "data"), language="hi",
                    cwd=str(tmp_path), tree=tree)
    out = asyncio.run(agent.run("task"))
    return agent, model, out, said


def _agent(tmp_path):
    return DoAgent(None, Hooks(confirm=lambda q: True, say=lambda s: None),
                   str(tmp_path / "data"), language="hi", cwd=str(tmp_path),
                   tree=FileTree(tmp_path / "data", roots=[tmp_path]))


def test_check_written_flags_missing_and_lost_content_not_empty_on_purpose(tmp_path):
    agent = _agent(tmp_path)
    assert agent._check_written() is None                      # nothing written yet

    good = tmp_path / "good.py"
    good.write_text("print(1)\n")
    emptied = tmp_path / "emptied.txt"
    emptied.write_text("")                                     # had content at write, now empty
    on_purpose = tmp_path / "blank.txt"
    on_purpose.write_text("")                                  # written empty on purpose
    gone = tmp_path / "gone.txt"                               # never created

    agent._written = {good: True}
    assert agent._check_written() is None                      # real file passes

    agent._written = {on_purpose: False}
    assert agent._check_written() is None                      # empty on purpose is fine

    agent._written = {emptied: True}
    assert "emptied.txt is empty" in agent._check_written()    # content written, then lost

    agent._written = {gone: True, good: True}
    msg = agent._check_written()
    assert "gone.txt was never created" in msg and "good.py" not in msg


def test_done_accepts_a_file_written_empty_on_purpose(tmp_path):
    replies = ['write "todo.txt" <<EOF\nEOF\ndone "ठीक है"']  # deliberately empty, then done
    agent, model, out, said = _run(tmp_path, replies)

    assert out.done                                            # not refused
    assert len(model.seen) == 1                                # no extra turn, no loop
    assert (tmp_path / "todo.txt").exists()


def test_done_passes_straight_through_when_the_file_is_good(tmp_path):
    replies = ['write "a.txt" <<EOF\nhello\nEOF\ndone "ठीक है"']
    agent, model, out, said = _run(tmp_path, replies)

    assert out.done
    assert len(model.seen) == 1
    assert (tmp_path / "a.txt").read_text() == "hello\n"
