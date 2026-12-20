"""The Hindi README (#105) follows the English one: every command in it is
the same, word for word, and the two link to each other."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def blocks(text: str) -> list[str]:
    return re.findall(r"```[a-z]*\n(.*?)```", text, flags=re.S)


def test_every_code_block_in_the_hindi_readme_is_in_the_english_one():
    english = ROOT.joinpath("README.md").read_text(encoding="utf-8")
    hindi = ROOT.joinpath("README.hi.md").read_text(encoding="utf-8")
    found = blocks(hindi)
    assert len(found) >= 5
    for block in found:
        assert block in english, block


def test_the_two_readmes_link_to_each_other():
    english = ROOT.joinpath("README.md").read_text(encoding="utf-8")
    hindi = ROOT.joinpath("README.hi.md").read_text(encoding="utf-8")
    assert 'href="README.hi.md"' in english[:3000]  # near the top of each
    assert 'href="README.md"' in hindi[:1500]
