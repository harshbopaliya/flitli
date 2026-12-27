"""The fixed start of each system prompt must be the same for every task, so the
provider can serve it from its prompt cache; what changes goes after it."""

from flitli.hands.agent import system_prompt
from flitli.llm.anthropic import Anthropic
from flitli.llm.base import CONTEXT_MARK, Message, split_system


def test_doer_prompt_fixed_start_is_the_same_for_different_tasks(tmp_path):
    one = system_prompt("hi", {}, False, "Desktop: 3 folders", str(tmp_path), told=True, words=["Demo"])
    two = system_prompt("gu", {}, False, "Documents: 12 files", str(tmp_path / "x"), instructions="Be brief.")
    assert CONTEXT_MARK in one and CONTEXT_MARK in two
    assert split_system(one)[0] == split_system(two)[0]
    fixed, rest = split_system(one)
    assert "Hindi" in rest and "Desktop: 3 folders" in rest and str(tmp_path) in rest
    assert "Hindi" not in fixed and str(tmp_path) not in fixed and "Desktop: 3 folders" not in fixed
    assert "Gujarati" in split_system(two)[1] and "Be brief." in split_system(two)[1]


def test_split_without_a_mark_keeps_everything_fixed():
    assert split_system("plain prompt") == ("plain prompt", "")


def test_anthropic_caches_only_the_fixed_start():
    m = Anthropic.__new__(Anthropic)
    m.model, m.prompt_cache, m.reasoning = "claude-haiku-5-5", True, "default"
    m.reasoning_step = lambda: 0
    system = "fixed rules " * 200 + CONTEXT_MARK + "Working folder: C:/x"
    body = m.payload([Message("system", system), Message("user", "open notepad")], 100, 0)
    blocks = body["system"]
    assert blocks[0]["text"] == "fixed rules " * 200 and blocks[0]["cache_control"]
    assert blocks[1]["text"].endswith("Working folder: C:/x") and "cache_control" not in blocks[1]

