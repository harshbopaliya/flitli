"""flitli do acting while the model is still writing (issue #82): the
incremental StreamParser matches parse() for any chunking, the first step
starts before the answer ends, a half-written block waits for its closing line,
a cut-off reply runs its finished steps once and not the open block, and a
finished step is not run again after a dropped connection. No network, no
sleeps."""

from __future__ import annotations

import asyncio
import json
import sys

from flitli.hands.agent import Action, DoAgent, Hooks, StreamParser, parse
from flitli.hands.checkpoint import Checkpoint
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
    'say "hi"\ndone "ठीक है"',
    'say "a"\nwrite "f.py" <<EOF\nimport os\nx = 1\nEOF\nrun "python f.py"\ndone "हो गया"',
    'excel "b.xlsx" <<EOF\nSheet1!A1 = 1\nEOF\ndone "ok"',
    'draw "here" <<EOF\ncircle 10 10 5\nEOF',
    '- say "one"\n* run "echo hi"\n1. done "fin"',
    'write "a.py" <<EOF\nprint(1)',                         # cut off mid block
    "run @'\nline one\ndone here\n'@ | Set-Content x.txt\nsay \"hi\"",
    'blah prose\nsay "only action"\nmore prose',
    'done "no trailing newline"',                           # last line, no newline
    'write "c.txt" <<END\nalpha\nbeta\nEND',                # block ends at EOF, no newline after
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
        seen: list = []

        async def stream(self, messages, max_tokens=8000):
            yield 'say "shuru"\n'
            marks["said_after_say"] = list(said)                        # spoken already?
            yield 'write "f.txt" <<EOF\nhello\n'
            marks["file_before_close"] = (tmp_path / "f.txt").exists()  # block still open
            yield "EOF\n"
            marks["file_after_close"] = (tmp_path / "f.txt").exists()   # closing line arrived
            yield 'done "हो गया"'

    agent = DoAgent(Model(), hooks, str(tmp_path / "data"), language="hi",
                    cwd=str(tmp_path), tree=tree)
    out = asyncio.run(agent.run("task"))

    assert marks["said_after_say"] == ["shuru"]     # first step ran before the answer ended
    assert marks["file_before_close"] is False      # a half-written block never runs
    assert marks["file_after_close"] is True        # it runs only after its closing line
    assert out.done and out.summary == "हो गया"
    assert (tmp_path / "f.txt").read_text() == "hello\n"


def test_a_cut_off_reply_runs_finished_steps_once_and_not_the_open_block(tmp_path):
    said: list[str] = []
    hooks = Hooks(confirm=lambda q: True, say=said.append)
    tree = FileTree(tmp_path / "data", roots=[tmp_path])
    cut = 'write "a.txt" <<EOF\nhi\nEOF\nwrite "b.txt" <<EOF\nhalf'   # second block never closes
    model = _Scripted([cut, 'done "ठीक है"'])
    agent = DoAgent(model, hooks, str(tmp_path / "data"), language="hi",
                    cwd=str(tmp_path), tree=tree)
    out = asyncio.run(agent.run("t"))

    assert (tmp_path / "a.txt").read_text() == "hi\n"   # finished step ran, exactly once
    assert not (tmp_path / "b.txt").exists()            # the open block never ran
    assert out.done


def test_a_finished_streamed_step_does_not_run_again_after_a_drop(tmp_path):
    # Steps now run before the reply ends, so a drop mid-reply must not re-run
    # the steps that already finished when the task resumes (#82, #90).
    py = sys.executable.replace("\\", "/")
    inner = "open('log.txt','a').write('x')"  # appends, so a second run would show
    cmd = f'& "{py}" -c "{inner}"' if sys.platform == "win32" else f'"{py}" -c "{inner}"'
    step1 = "run " + json.dumps(cmd)
    data = str(tmp_path / "data")
    hooks = Hooks(confirm=lambda q: True, say=lambda s: None)
    tree = FileTree(tmp_path / "data", roots=[tmp_path])

    class Drop:  # streams step1 (it runs), then the connection drops
        async def stream(self, messages, max_tokens=8000):
            yield step1 + "\n"
            raise RuntimeError("connection dropped")

    cp = Checkpoint.new(data)
    agent1 = DoAgent(Drop(), hooks, data, language="hi", cwd=str(tmp_path), tree=tree, checkpoint=cp)
    try:
        asyncio.run(agent1.run("append once"))
    except RuntimeError:
        pass
    assert (tmp_path / "log.txt").read_text() == "x"   # ran once in the first session
    assert cp.ran == [step1]                            # recorded as a finished streamed step

    class Resend:  # "continue": the model sends the same reply again
        async def stream(self, messages, max_tokens=8000):
            yield step1 + '\ndone "ठीक है"'

    cp2 = Checkpoint.read(cp.path)
    agent2 = DoAgent(Resend(), hooks, data, language="hi", cwd=str(tmp_path), tree=tree, checkpoint=cp2)
    out = asyncio.run(agent2.run("continue"))

    assert out.done
    assert (tmp_path / "log.txt").read_text() == "x"   # the finished step was not run a second time


class _Scripted:
    def __init__(self, replies):
        self.replies = list(replies)
        self.seen = []

    async def stream(self, messages, max_tokens=8000):
        self.seen.append(list(messages))
        yield self.replies.pop(0)
