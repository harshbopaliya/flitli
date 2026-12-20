"""Names and places when creating files and folders (#86). Offline: scripted
models and a temporary Desktop."""

from __future__ import annotations

import asyncio

import pytest

from flitli import cli
from flitli.hands import names
from flitli.hands.agent import DoAgent, Hooks, system_prompt
from flitli.hands.filetree import FileTree
from flitli.hands.names import add_word, load_words, made_folders, remove_word, unclear
from flitli.llm.fake import Fake


def agent(tmp_path, replies, confirm=lambda q: True, new_place=None, words=None):
    said, asked = [], []
    hooks = Hooks(confirm=lambda q: asked.append(q) or confirm(q), say=said.append)
    a = DoAgent(Fake(replies=replies), hooks, str(tmp_path / ".data"), cwd=str(tmp_path),
                tree=FileTree(tmp_path / ".idx", roots=[tmp_path]), new_place=new_place, words=words)
    return a, said, asked


@pytest.mark.parametrize("name, expected", [
    ("Ed", True), ("x", True), ("123", True), ("Ed.txt", True), ("Demo", False), ("Rajkot Traders", False),
    ("डेमो", False), ("notes.txt", False), ("Q3", True),
])
def test_unclear_names(name, expected):
    assert unclear(name) is expected


def test_folders_a_simple_command_makes():
    assert made_folders('mkdir "Demo"') == ["Demo"]
    assert made_folders("mkdir -p a/b c") == ["a/b", "c"]
    assert made_folders('New-Item -ItemType Directory -Path "C:\\Users\\me\\Desktop\\Demo"') == ["C:/Users/me/Desktop/Demo"]
    assert made_folders('New-Item -Path "x/Report" -ItemType Directory') == ["x/Report"]
    assert made_folders("md Ed; echo done") == ["Ed"]
    assert made_folders('echo "mkdir is a command"') == [] and made_folders("ls") == []
    assert made_folders('mkdir "$HOME/x"') == []


def test_the_default_place_and_the_first_message(tmp_path):
    desk = tmp_path / "Desktop"
    desk.mkdir()
    a, said, asked = agent(tmp_path, ['write "Shopping list.txt" <<EOF\nmilk\nEOF', 'done "ok"'], new_place=str(desk))
    asyncio.run(a.run("ek shopping list banao"))
    assert (desk / "Shopping list.txt").exists() and not (tmp_path / "Shopping list.txt").exists()
    assert said[0] == f'Making the file "Shopping list.txt" in {desk}'  # name and place come first
    assert asked == []
    prompt = system_prompt("", {}, False, "", str(tmp_path), new_place=str(desk))
    assert f"new folders and documents go in\n  {desk}" in prompt and "say its name and where it goes" in prompt


def test_the_name_is_not_said_twice(tmp_path):
    a, said, _ = agent(tmp_path, ['say "Demo naam ka folder bana raha hoon"\nwrite "Demo/a b.txt" <<EOF\nx\nEOF',
                                  'done "ok"'])
    asyncio.run(a.run("Demo folder banao"))
    assert said == ["Demo naam ka folder bana raha hoon", 'Making the file "a b.txt" in ' + str(tmp_path / "Demo"), "ok"]


def test_an_unclear_folder_name_asks_and_a_no_makes_nothing(tmp_path):
    a, said, asked = agent(tmp_path, ['run "mkdir Ed"', 'done "asked"'], confirm=lambda q: False)
    asyncio.run(a.run("Ed folder banao"))
    assert len(asked) == 1 and 'called "Ed"' in asked[0] and "misheard" in asked[0]
    assert not (tmp_path / "Ed").exists()


def test_a_clear_name_does_not_ask(tmp_path):
    a, said, asked = agent(tmp_path, ['write "Demo/notes.txt" <<EOF\nx\nEOF', 'done "ok"'])
    asyncio.run(a.run("Demo folder mein notes banao"))
    assert asked == [] and (tmp_path / "Demo" / "notes.txt").exists()


def test_saved_words_are_in_the_prompt_and_stay_in_a_local_file(tmp_path, monkeypatch):
    path = tmp_path / "words.txt"
    monkeypatch.setattr(names, "WORDS_FILE", path)
    assert add_word("Rajkot  Traders") and not add_word("Rajkot Traders") and add_word("Bhavik")
    assert load_words() == ["Rajkot Traders", "Bhavik"] and path.read_text(encoding="utf-8") == "Rajkot Traders\nBhavik\n"
    assert remove_word("bhavik") and load_words() == ["Rajkot Traders"]
    a, _, _ = agent(tmp_path, ['done "ok"'], words=load_words())
    asyncio.run(a.run("x"))
    assert "Rajkot Traders" in a.provider.seen[0][0].content and "spell it exactly like this" in a.provider.seen[0][0].content
    assert "own words" not in system_prompt("", {}, False, "", str(tmp_path))


def test_flitli_words_command(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(names, "WORDS_FILE", tmp_path / "words.txt")
    assert cli.main(["words", "add", "Rajkot", "Traders"]) == 0
    assert cli.main(["words"]) == 0
    out = capsys.readouterr().out
    assert "Added: Rajkot Traders" in out and "  Rajkot Traders" in out and "stays on this computer" in out
