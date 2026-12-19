"""A dropped connection mid-task can be resumed (#90). Offline: a fake model
that fails on a chosen turn, and a fake confirm."""

from __future__ import annotations

import asyncio
import json

import pytest

from flitli.hands import checkpoint as cp_mod
from flitli.hands.agent import DoAgent, Hooks
from flitli.hands.checkpoint import Checkpoint, is_continue, latest
from flitli.hands.filetree import FileTree
from flitli.llm.base import Message, ModelError


class Flaky:
    """Replies from a list; raises like a dropped connection on turn `fail_on`."""

    def __init__(self, replies, fail_on=None):
        self.replies = list(replies)
        self.fail_on = fail_on
        self.seen: list[list[tuple[str, str]]] = []

    async def stream(self, messages, max_tokens=1500):
        self.seen.append([(m.role, m.content) for m in messages])
        if self.fail_on is not None and len(self.seen) == self.fail_on:
            raise ModelError("the connection dropped")
        yield self.replies.pop(0)


def agent(tmp_path, model, cp, confirm=lambda q: True, asked=None):
    asked = asked if asked is not None else []
    hooks = Hooks(confirm=lambda q: asked.append(q) or confirm(q), say=lambda s: None)
    return DoAgent(model, hooks, str(tmp_path / "data"), cwd=str(tmp_path),
                   tree=FileTree(tmp_path / "data", roots=[tmp_path]), checkpoint=cp)


def write(name, text="x"):
    return f'write "{name}" <<EOF\n{text}\nEOF'


def test_a_drop_on_turn_3_leaves_a_file_and_continue_goes_on_from_turn_3(tmp_path):
    cp = Checkpoint.new(tmp_path / "data")
    first = Flaky([write("a.txt"), write("b.txt")], fail_on=3)
    with pytest.raises(ModelError):
        asyncio.run(agent(tmp_path, first, cp).run("make a, b and c"))
    assert cp.path.is_file()
    saved = Checkpoint.read(cp.path)
    assert saved.turn == 2 and saved.task == "make a, b and c" and len(saved.steps) == 2 and saved.started == ""
    assert [m.content for m in saved.messages] == [c for _, c in first.seen[2]]  # what turn 3 was sent

    again = Flaky([write("c.txt"), 'done "a, b and c are made"'])
    out = asyncio.run(agent(tmp_path, again, latest(tmp_path / "data")).run("continue"))
    assert out.done and out.turns == 4  # turns 3 and 4, numbered on from the first run
    resumed = again.seen[0]
    assert resumed[:-1] == first.seen[2][:-1]  # the same messages as the failed turn 3
    assert resumed[-1][1].startswith(first.seen[2][-1][1]) and "resumed after a dropped connection" in resumed[-1][1]
    assert sorted(p.name for p in tmp_path.glob("*.txt")) == ["a.txt", "b.txt", "c.txt"]
    assert out.steps[:2] == saved.steps
    assert not cp.path.exists() and latest(tmp_path / "data") is None  # finished: no file


def test_a_step_that_started_but_did_not_finish_is_asked_about(tmp_path):
    cp = Checkpoint.new(tmp_path / "data")
    cp.save("send the report", [Message("system", "s"), Message("user", "send the report")], [], 0)
    cp.start('run "python send.py"')
    asked: list[str] = []
    model = Flaky(['done "checked"'])
    asyncio.run(agent(tmp_path, model, latest(tmp_path / "data"), confirm=lambda q: False, asked=asked).run("continue"))
    assert len(asked) == 1 and "python send.py" in asked[0] and "may not have finished" in asked[0]
    note = model.seen[0][-1][1]
    assert "not to run it again" in note and "python send.py" in note
    assert not (tmp_path / "send.py").exists()


def test_a_finished_or_stopped_task_leaves_no_file(tmp_path):
    cp = Checkpoint.new(tmp_path / "data")
    asyncio.run(agent(tmp_path, Flaky([write("a.txt"), 'done "ok"']), cp).run("make a"))
    assert not cp.path.exists()

    cp = Checkpoint.new(tmp_path / "data")
    a = agent(tmp_path, Flaky([write("b.txt"), write("c.txt")]), cp)
    a.hooks.stopped = lambda: (tmp_path / "b.txt").exists()
    out = asyncio.run(a.run("make b and c"))
    assert out.summary == "Stopped by the user." and not cp.path.exists()

    class Hangs(Flaky):
        async def stream(self, messages, max_tokens=1500):
            self.seen.append(messages)
            if len(self.seen) == 2:
                await asyncio.sleep(10)
            yield self.replies.pop(0)

    cp = Checkpoint.new(tmp_path / "data")

    async def esc():
        task = asyncio.ensure_future(agent(tmp_path, Hangs([write("d.txt"), 'done "x"']), cp).run("make d"))
        while not cp.path.exists():
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(esc())
    assert not cp.path.exists()  # Esc: stopped, nothing to resume


def test_no_key_values_and_no_pictures_are_saved(tmp_path, monkeypatch):
    secret = "sk-test-" + "z" * 24
    monkeypatch.setenv("FAKE_PROVIDER_API_KEY", secret)
    cp = Checkpoint.new(tmp_path / "data")
    cp.save(f"use {secret}", [Message("system", "s"), Message("user", f"Results: {secret}", images=[b"\xff\xd8\xffjpeg"])],
            [f"run echo {secret}"], 1)
    raw = cp.path.read_text(encoding="utf-8")
    assert secret not in raw and "***" in raw
    assert "images" not in raw and "jpeg" not in raw
    assert json.loads(raw)["messages"][1] == {"role": "user", "content": "Results: ***"}


@pytest.mark.parametrize("said", ["continue", "Continue.", "please continue", "aage badho", "jaari rakho",
                                  "આગળ વધો", "जारी रखो", "carry on"])
def test_continue_in_the_words_people_use(said):
    assert is_continue(said)


@pytest.mark.parametrize("said", ["continue the video on YouTube", "Chrome kholo", "", "don't continue"])
def test_other_requests_are_new_tasks(said):
    assert not is_continue(said)


def test_latest_is_the_newest_recent_one(tmp_path):
    old, new = Checkpoint.new(tmp_path), Checkpoint.new(tmp_path)
    new.path = new.path.with_name("z-" + new.path.name)
    old.save("old", [Message("user", "old")], [], 1)
    new.save("new", [Message("user", "new")], [], 1)
    data = json.loads(old.path.read_text(encoding="utf-8"))
    data["saved_at"] -= 60
    old.path.write_text(json.dumps(data), encoding="utf-8")
    assert latest(tmp_path).task == "new"
    assert latest(tmp_path, now=new.saved_at + cp_mod.MAX_AGE_S + 1) is None
    (tmp_path / cp_mod.FOLDER / "broken.json").write_text("{not json", encoding="utf-8")
    assert latest(tmp_path).task == "new"


def test_flitli_do_continue_resumes_the_saved_task(tmp_path, monkeypatch, capsys):
    from flitli import cli
    from flitli.config import load
    from flitli.hands import agent as agent_mod

    data = load().data_dir
    saved = Checkpoint.new(data)
    saved.save("make e.txt", [Message("system", "s"), Message("user", "make e.txt")], [], 0)
    monkeypatch.setenv("FLITLI_FAKE_REPLIES", f'{write("e.txt")}\n---\ndone "made e.txt"')
    monkeypatch.setattr(agent_mod, "FileTree", lambda data_dir: FileTree(tmp_path / "idx", roots=[tmp_path]))
    assert cli.main(["do", "--provider", "fake", "--no-screen", "--cwd", str(tmp_path), "continue"]) == 0
    assert "Continuing: make e.txt" in capsys.readouterr().out
    assert (tmp_path / "e.txt").exists() and not saved.path.exists()
