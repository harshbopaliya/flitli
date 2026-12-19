"""Undo the last task (#15): files a task created, moved, renamed, replaced or
binned go back. Offline: real files in a temporary folder, scripted models."""

from __future__ import annotations

import asyncio
import os
import sys

import pytest

from flitli import cli, llm
from flitli.config import load
from flitli.hands import journal as journal_mod
from flitli.hands.agent import DoAgent, Hooks
from flitli.hands.filetree import FileTree
from flitli.hands.journal import Change, Journal, diff, is_undo, last, listing, undo
from flitli.live import Live
from flitli.llm.fake import Fake


def downloads(tmp_path, n=14):
    d = tmp_path / "Downloads"
    d.mkdir()
    for i in range(n):
        (d / f"bill-{i:02d}.pdf").write_bytes(b"%PDF-" + str(i).encode())
    (d / "photo.jpg").write_bytes(b"jpg")
    return d


def move_pdfs_command(folder) -> str:
    py = sys.executable.replace("\\", "/")
    code = ("import pathlib,shutil; d=pathlib.Path(r'%s'); (d/'PDFs').mkdir(); "
            "[shutil.move(str(p), str(d/'PDFs'/p.name)) for p in d.glob('*.pdf')]") % str(folder)
    return f'& "{py}" -c "{code}"' if sys.platform == "win32" else f'"{py}" -c "{code}"'


def agent(tmp_path, replies, j, confirm=lambda q: True):
    hooks = Hooks(confirm=confirm, say=lambda s: None)
    return DoAgent(Fake(replies=replies), hooks, str(tmp_path / "data"), cwd=str(tmp_path),
                   tree=FileTree(tmp_path / ".idx", roots=[tmp_path]), journal=j)  # hidden: not listed


def test_after_a_task_moves_14_pdfs_undo_puts_them_back(tmp_path):
    d = downloads(tmp_path)
    j = Journal(str(tmp_path / "data"), roots=[str(d)])
    out = asyncio.run(agent(tmp_path, [f"run <<EOF\n{move_pdfs_command(d)}\nEOF", 'done "moved"'], j)
                      .run("put the PDFs in Downloads into a folder called PDFs"))
    assert out.done and len(list((d / "PDFs").glob("*.pdf"))) == 14
    saved = last(tmp_path / "data")
    kinds = sorted(c.kind for c in saved.changes)
    assert kinds.count("moved") == 14 and kinds.count("created") == 1  # 14 files, the new folder
    assert cli.undo_last(load(data_dir=str(tmp_path / "data")), yes=True) == 0
    assert sorted(p.name for p in d.glob("*.pdf")) == [f"bill-{i:02d}.pdf" for i in range(14)]
    assert not (d / "PDFs").exists() and (d / "photo.jpg").exists()
    assert last(tmp_path / "data") is None  # undone once; nothing left to undo


def test_a_replaced_file_and_a_binned_file_come_back(tmp_path):
    (tmp_path / "notes.txt").write_text("old", encoding="utf-8")
    (tmp_path / "draft.txt").write_text("keep me", encoding="utf-8")
    asked = []
    j = Journal(str(tmp_path / "data"), roots=[str(tmp_path)])
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "x").write_text("data dir", encoding="utf-8")  # Flitli's own folder is left alone
    out = asyncio.run(agent(tmp_path, ['write "notes.txt" <<EOF\nnew\nEOF\ntrash "draft.txt"', 'done "ok"'], j,
                            confirm=lambda q: asked.append(q) or True).run("tidy"))
    assert out.done and (tmp_path / "notes.txt").read_text(encoding="utf-8") == "new\n"
    assert not (tmp_path / "draft.txt").exists() and any("Flitli's bin" in q for q in asked)
    report = undo(last(tmp_path / "data"))
    assert all(what == "undone" for _, what, _ in report), report
    assert (tmp_path / "notes.txt").read_text(encoding="utf-8") == "old"
    assert (tmp_path / "draft.txt").read_text(encoding="utf-8") == "keep me"


def test_trash_without_a_yes_deletes_nothing(tmp_path):
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    a = agent(tmp_path, [], Journal(str(tmp_path / "data")), confirm=lambda q: False)
    assert a.trash("a.txt") == "the user said no; nothing was deleted." and (tmp_path / "a.txt").exists()
    assert a.trash("missing.txt").endswith("does not exist")


def test_what_cannot_come_back_says_why(tmp_path):
    (tmp_path / "made.txt").write_text("x", encoding="utf-8")
    j = Journal(str(tmp_path / "data"), task="t")
    j.changes = [Change("gone", str(tmp_path / "old.txt")),
                 Change("created", str(tmp_path / "made.txt"), mtime_ns=1),  # edited after the task
                 Change("moved", str(tmp_path / "nowhere.txt"), str(tmp_path / "was.txt"))]
    report = {c.kind: (what, why) for c, what, why in undo(j)}
    assert report["gone"] == ("skipped", "a command deleted it and Flitli has no copy; look in the Recycle Bin")
    assert report["created"] == ("skipped", "it was changed after the task")
    assert report["moved"] == ("skipped", "it is not there any more")
    assert (tmp_path / "made.txt").exists()


def test_a_new_file_goes_to_the_bin_not_away(tmp_path):
    j = Journal(str(tmp_path / "data"), roots=[str(tmp_path / "work")])
    (tmp_path / "work").mkdir()
    j.begin("make a file")
    j.ready()
    (tmp_path / "work" / "new.txt").write_text("hello", encoding="utf-8")
    j.finish()
    (c, what, _), = undo(last(tmp_path / "data"))
    assert what == "undone" and not (tmp_path / "work" / "new.txt").exists()
    kept = list((j.folder / "bin").rglob("new.txt"))
    assert len(kept) == 1 and kept[0].read_text(encoding="utf-8") == "hello"


def test_renames_are_found_by_size_and_time_when_there_is_no_file_id():
    before = {"/d/a.txt": ("f", 0, 5, 100), "/d/b.txt": ("f", 0, 7, 200)}
    after = {"/d/renamed.txt": ("f", 0, 5, 100), "/d/b.txt": ("f", 0, 7, 200), "/d/new.txt": ("f", 0, 1, 300)}
    changes = {(c.kind, c.path, c.source) for c in diff(before, after)}
    assert changes == {("moved", "/d/renamed.txt", "/d/a.txt"), ("created", "/d/new.txt", "")}
    assert journal_mod.describe(Change("moved", "/d/renamed.txt", "/d/a.txt")) == "renamed /d/a.txt -> renamed.txt"


def test_a_task_that_changes_nothing_saves_nothing(tmp_path):
    (tmp_path / "w").mkdir()
    j = Journal(str(tmp_path / "data"), roots=[str(tmp_path / "w")])
    asyncio.run(agent(tmp_path, ['done "nothing to do"'], j).run("hi"))
    assert last(tmp_path / "data") is None and not j.path.exists()


def test_listing_skips_hidden_and_tool_folders(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "x").write_text("x", encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    assert list(listing([tmp_path])) == [os.path.join(str(tmp_path), "a.txt")]


@pytest.mark.parametrize("said", ["undo", "Undo that", "wapas karo", "पहले जैसा कर दो", "પાછું કરો", "please undo"])
def test_undo_in_the_words_people_use(said):
    assert is_undo(said)


@pytest.mark.parametrize("said", ["undo the commit in git and push", "Chrome kholo", "wapas aao", ""])
def test_other_requests_are_tasks(said):
    assert not is_undo(said)


def test_flitli_undo_asks_first_and_a_no_changes_nothing(tmp_path, capsys):
    d = downloads(tmp_path, n=2)
    j = Journal(str(tmp_path / "data"), roots=[str(d)], task="rename")
    j.begin("rename")
    j.ready()
    (d / "bill-00.pdf").rename(d / "january.pdf")
    j.finish()
    cfg = load(data_dir=str(tmp_path / "data"))
    assert cli.undo_last(cfg, ask=lambda q: False) == 1
    assert (d / "january.pdf").exists() and "Nothing was changed." in capsys.readouterr().out
    assert cli.undo_last(cfg, ask=lambda q: True) == 0
    assert (d / "bill-00.pdf").exists() and not (d / "january.pdf").exists()
    assert cli.undo_last(cfg) == 0 and "Nothing to undo" in capsys.readouterr().out


def test_saying_undo_in_live_asks_then_puts_files_back(tmp_path, monkeypatch):
    d = downloads(tmp_path, n=3)
    cfg = load(None, provider="fake", data_dir=str(tmp_path / "data"))
    j = Journal(cfg.data_dir, roots=[str(d)], task="move")
    j.begin("move")
    j.ready()
    (d / "PDFs").mkdir()
    for p in list(d.glob("*.pdf")):
        p.rename(d / "PDFs" / p.name)
    j.finish()
    monkeypatch.setattr(llm, "get_task_model", lambda *a, **k: pytest.fail("undo needs no model"))
    events: list[tuple] = []
    live = None

    def post(e):
        events.append(e)
        if e[:2] == ("state", "asking"):
            live.answer(True)  # a click on the butterfly means yes

    live = Live(cfg, post, speak=False, cwd=str(tmp_path), screen=False, barge_in=False, lanes=False)
    live.work(text="wapas karo")
    assert sorted(p.name for p in d.glob("*.pdf")) == ["bill-00.pdf", "bill-01.pdf", "bill-02.pdf"]
    assert any(e[:3] == ("state", "done", "Undid 4 of 4 changes") for e in events)
    asking = next(e for e in events if e[:2] == ("state", "asking"))
    assert "Undo the last task's 4 changes?" in asking[2]
