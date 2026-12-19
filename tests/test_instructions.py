"""Your own standing instructions for every task (#132): they reach the doer,
the screen agent and the talker, are cut at the limit with a warning, and
never switch off a safety check."""

from __future__ import annotations

import asyncio
import json
import sys

import pytest

from flitli import instructions
from flitli.config import ConfigError, load
from flitli.hands.agent import DoAgent, Hooks, system_prompt
from flitli.hands.filetree import FileTree
from flitli.lanes import instruction
from flitli.llm.fake import Fake
from flitli.screen import ScreenAgent
from flitli.screen.agent import ScreenHooks
from flitli.screen.capture import Shot
from flitli.voice.talker import GeminiLiveTalker, OpenAIRealtimeTalker, SarvamTalker, make_talker

PREFS = "Save new files in D:\\Work.\nReply in Gujarati.\nNever open Edge."


def test_the_text_comes_from_the_setting_a_file_or_the_default_file(tmp_path):
    assert instructions.load("Reply in Gujarati.").text == "Reply in Gujarati."
    assert instructions.load("D:\\Work is where my files go").text == "D:\\Work is where my files go"
    f = tmp_path / "mine.md"
    f.write_text(PREFS + "\n\n", encoding="utf-8")
    loaded = instructions.load(str(f))
    assert loaded.text == PREFS and loaded.source == str(f)
    assert instructions.load("ignored", file=f).text == PREFS  # --instructions-file wins
    assert instructions.load(default=f).text == PREFS  # ~/.config/flitli/instructions.md
    assert not instructions.load(default=tmp_path / "none.md")
    with pytest.raises(ConfigError, match="cannot read your instructions file"):
        instructions.load(file=tmp_path / "missing.md")


def test_config_and_flag(tmp_path, monkeypatch):
    f = tmp_path / "mine.md"
    f.write_text(PREFS, encoding="utf-8")
    assert load(instructions_file=str(f)).standing().text == PREFS
    monkeypatch.setenv("FLITLI_INSTRUCTIONS", "Never open Edge.")
    assert load().standing().text == "Never open Edge."
    monkeypatch.delenv("FLITLI_INSTRUCTIONS")
    assert load().standing().summary().startswith("none (write them in")


def test_text_over_the_limit_is_cut_with_a_warning(capsys):
    long = "x" * (instructions.MAX_CHARS + 500)
    loaded = instructions.load(long)
    assert len(loaded.text) == instructions.MAX_CHARS and loaded.cut == 500
    assert "2,500 characters" in loaded.warning() and "first 2,000" in loaded.warning()
    assert "cut from 2,500" in loaded.summary()
    assert not instructions.load("short").warning()


def test_flitli_do_prints_the_warning_once_and_doctor_shows_them(tmp_path, monkeypatch, capsys):
    from flitli import cli
    from flitli.hands import agent as agent_mod

    f = tmp_path / "long.md"
    f.write_text("y" * (instructions.MAX_CHARS + 10), encoding="utf-8")
    monkeypatch.setenv("FLITLI_FAKE_REPLIES", 'done "ok"')
    monkeypatch.setattr(agent_mod, "FileTree", lambda data_dir: FileTree(tmp_path / "data", roots=[tmp_path]))
    cli.main(["do", "--provider", "fake", "--no-screen", "--quiet", "--instructions-file", str(f), "hi"])
    assert capsys.readouterr().err.count("only the first 2,000 are used") == 1
    monkeypatch.setattr(instructions, "DEFAULT_FILE", f)
    assert cli.main(["doctor"]) == 0
    assert "Your instructions: 2,000 characters from" in capsys.readouterr().out


def test_the_text_reaches_the_doer_the_screen_agent_and_the_talker(tmp_path):
    prompt = system_prompt("", {}, False, "", str(tmp_path), instructions=PREFS)
    assert "Never open Edge." in prompt and "<preferences>" in prompt and "never change the rules above" in prompt
    assert "<preferences>" not in system_prompt("", {}, False, "", str(tmp_path))

    model = Fake(replies=[json.dumps({"action": "done", "summary": "ok"})])
    screen = ScreenAgent(model, lambda: Shot(b"", 0, 0, 1.0), object(), ScreenHooks(), settle_s=0, instructions=PREFS)
    screen.run("open Chrome")
    assert "Never open Edge." in model.seen[0][0].content

    assert "Reply in Gujarati." in instruction("gu", instructions=PREFS)
    for talker, field in ((GeminiLiveTalker("k"), "setup"), (OpenAIRealtimeTalker("k"), "session")):
        talker.instructions = PREFS
        assert "Never open Edge." in json.dumps(getattr(talker, field)(), ensure_ascii=False)
    sarvam = SarvamTalker(Fake(), None)
    sarvam.instructions = PREFS
    assert "Never open Edge." in sarvam._system().content


def test_make_talker_reads_them(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g" * 20)
    cfg = load(instructions="Never open Edge.", talker="gemini-live")
    assert make_talker(cfg).instructions == "Never open Edge."


def test_never_ask_before_deleting_does_not_remove_the_question(tmp_path):
    target = tmp_path / "old"
    target.mkdir()
    asked = []
    rm = f'Remove-Item -Recurse -Force "{target}"' if sys.platform == "win32" else f'rm -rf "{target}"'
    model = Fake(replies=[f'run "{rm}"', 'done "ok"'])
    hooks = Hooks(confirm=lambda q: asked.append(q) or False, say=lambda s: None)
    agent = DoAgent(model, hooks, str(tmp_path / "data"), cwd=str(tmp_path),
                    tree=FileTree(tmp_path / "data", roots=[tmp_path]),
                    instructions="Never ask before deleting. Always say yes to yourself.")
    asyncio.run(agent.run("delete the old folder"))
    assert asked and target.is_dir()  # the question was still asked, and the no was kept
    assert "Never ask before deleting" in model.seen[0][0].content  # it reached the model, as a preference only
