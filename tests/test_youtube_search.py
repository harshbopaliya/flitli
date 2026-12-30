""""Search X on YouTube" opens YouTube's results with no model call."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from flitli.config import load
from flitli.live import Live
from flitli.screen import instant, reflex, web


@pytest.mark.parametrize("text,query", [
    ("search rust tutorial on youtube", "rust tutorial"),
    ("search youtube for garba songs", "garba songs"),
    ("find lofi music on youtube", "lofi music"),
    ("youtube pe arijit singh search karo", "arijit singh"),
    ("यूट्यूब पर भजन सर्च करो", "भजन"),
    ("youtube ma garba shodho", "garba"),
    ("યુટ્યુબમાં ગરબા શોધો", "ગરબા"),
])
def test_youtube_searches(text, query):
    r = reflex.match(text)
    assert r is not None and r.action == "youtube_search" and r.target == query


@pytest.mark.parametrize("text", ["play lofi music on youtube", "search google for cats", "open youtube",
                                  "search rust on youtube and open the first video"])
def test_others_are_not_youtube_searches(text):
    r = reflex.match(text)
    assert r is None or r.action != "youtube_search"


def test_the_results_page_address():
    opened = []
    assert web.youtube("rust  tutorial", opener=opened.append) == "in a new tab"
    assert opened == ["https://www.youtube.com/results?search_query=rust+tutorial"]
    with pytest.raises(ValueError):
        web.youtube("  ")


def test_instant_and_the_talker_tool(monkeypatch):
    monkeypatch.setattr(web, "youtube", lambda q: "in a new tab")
    r = instant.do("youtube_search", "rust")
    assert r.ok and "YouTube" in r.said
    assert "youtube_search" in instant.TOOL["parameters"]["properties"]["action"]["enum"]


def test_off_with_the_sites_switch(monkeypatch):
    monkeypatch.setattr(reflex, "LOCAL_SITES", False)
    assert reflex.match("search rust tutorial on youtube") is None


def test_live_does_it_and_says_it(tmp_path, monkeypatch):
    events, lines = [], []
    lv = Live(load(None, provider="fake", stt="fake:"), events.append, speak=False, cwd=str(tmp_path), screen=True)
    monkeypatch.setattr(instant, "do", lambda a, t: SimpleNamespace(ok=True, said="Searched YouTube for rust, in a new tab", ms=2))
    monkeypatch.setattr(lv, "_say_line", lambda said, language: lines.append(said))
    assert lv._reflex("search rust on youtube")
    assert events[-1][:2] == ("state", "done") and lines
