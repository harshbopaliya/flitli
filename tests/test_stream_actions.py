"""flitli do acting while the model is still writing (issue #82): the
incremental StreamParser matches parse(), the first step starts before the
answer ends, a half-written block never runs, a cut-off reply leaves finished
steps untouched, and a failed step stops the steps after it. No network, no
sleeps."""

from __future__ import annotations

import asyncio

from flitli.hands.agent import Action, DoAgent, Hooks, StreamParser, parse
from flitli.hands.filetree import FileTree


def _fields(actions: list[Action]) -> list[tuple]:
    return [(a.verb, a.arg, a.body, a.cut_off, a.raw) for a in actions]


def _stream(reply: str, size: int) -> list[Action]:
    sp = StreamParser()
    out: list[Action] = []
    for i in range(0, len(reply), size):
        out += sp.feed(reply[i:i + size])
    out += sp.finish()
    return out


SAMPLES = [
    'say "hello"\ndone "ok"',
    'say "hi"\nwrite "a/b.py" <<EOF\nimport os\nx = 1\nEOF\nrun "python a/b.py"\ndone "done"',
    '- say "one"\n* run "echo hi"\n1. done "fin"',
    'write "a.py" <<EOF\nprint(1)',                       # cut off mid block
    "run @'\nline one\ndone here\n'@ | Set-Content x.txt\nsay \"hi\"",
    'blah blah prose\nsay "only action"\nmore prose',
    'done "no trailing newline"',                          # last line, no newline
    'write "c.txt" <<END\nalpha\nbeta\nEND',               # block ends at EOF, no newline after END
]


def test_streamparser_matches_parse_for_any_chunking():
    for reply in SAMPLES:
        want = _fields(parse(reply))
        for size in (1, 2, 3, 5, 7, 13, len(reply) or 1):
            assert _fields(_stream(reply, size)) == want, (reply, size)


def test_first_step_runs_before_the_answer_ends(tmp_path):
    said: list[str] = []
    hooks = Hooks(confirm=lambda q: True, say=said.append)
    tree = FileTree(tmp_path / "data", roots=[tmp_path])
    marks: dict = {}

    class Model:
        async def stream(self, messages, max_tokens=8000):
            yield 'say "shuru"\n'
            marks["said_after_say"] = list(said)                       # spoken already?
            yield 'write "f.txt" <<EOF\nhello\n'
            marks["file_before_close"] = (tmp_path / "f.txt").exists()  # block still open
            yield "EOF\n"
            marks["file_after_close"] = (tmp_path / "f.txt").exists()   # closing line arrived
            yield 'done "ho gaya"'

    agent = DoAgent(Model(), hooks, str(tmp_path / "data"), language="hi",
                    cwd=str(tmp_path), tree=tree)
    out = asyncio.run(agent.run("task"))

    assert marks["said_after_say"] == ["shuru"]     # first step ran before the answer ended
    assert marks["file_before_close"] is False      # a half-written block never runs
    assert marks["file_after_close"] is True        # it runs only after its closing line
    assert out.done and out.summary == "ho gaya"
    assert (tmp_path / "f.txt").read_text() == "hello\n"


def test_a_cut_off_reply_runs_finished_steps_once_and_not_the_open_block(tmp_path):
    said: list[str] = []
    hooks = Hooks(confirm=lambda q: True, say=said.append)
    tree = FileTree(tmp_path / "data", roots=[tmp_path])
    # first block closes, second block is cut off (closing line never comes)
    cut = 'write "a.txt" <<EOF\nhi\nEOF\nwrite "b.txt" <<EOF\nhalf'
    model = _Scripted([cut, 'done "ok"'])
    agent = DoAgent(model, hooks, str(tmp_path / "data"), language="hi",
                    cwd=str(tmp_path), tree=tree)
    out = asyncio.run(agent.run("t"))

    assert (tmp_path / "a.txt").read_text() == "hi\n"   # finished step ran, exactly once
    assert not (tmp_path / "b.txt").exists()            # the open block never ran
    assert out.done


def test_a_failed_step_stops_the_steps_after_it(tmp_path):
    said: list[str] = []
    hooks = Hooks(confirm=lambda q: True, say=said.append)
    tree = FileTree(tmp_path / "data", roots=[tmp_path])
    reply = 'run "exit 7"\nwrite "after.txt" <<EOF\nnope\nEOF'
    model = _Scripted([reply, 'done "ok"'])
    agent = DoAgent(model, hooks, str(tmp_path / "data"), language="hi",
                    cwd=str(tmp_path), tree=tree)
    out = asyncio.run(agent.run("t"))

    assert not (tmp_path / "after.txt").exists()   # the write after a failed run did not run
    assert out.done


class _Scripted:
    def __init__(self, replies):
        self.replies = list(replies)
        self.seen = []

    async def stream(self, messages, max_tokens=8000):
        self.seen.append(list(messages))
        yield self.replies.pop(0)
