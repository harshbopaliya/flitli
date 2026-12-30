""""Open YouTube" opens the site with no model call, or brings its window to the
front (idea from BUA Dive's local command router)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from flitli.config import load
from flitli.live import Live
from flitli.screen import instant, open_app, reflex, web


@pytest.fixture(autouse=True)
def apps(monkeypatch):
    monkeypatch.setattr(open_app, "_index", open_app.Index([open_app.App("notepad", "C:/Windows/notepad.exe")]))


@pytest.mark.parametrize("text,key", [
    ("open youtube", "youtube"), ("Open YouTube.", "youtube"), ("youtube kholo", "youtube"), ("open you tube", "youtube"),
    ("यूट्यूब खोलो", "youtube"), ("યુટ્યુબ ખોલો", "youtube"), ("gmail kholo", "gmail"), ("open github", "github"),
    ("open google maps", "google maps"), ("launch linkedin", "linkedin"),
])
def test_well_known_sites_open_with_no_model_call(text, key):
    r = reflex.match(text)
    assert r is not None and r.action == "open_site" and r.target == key


@pytest.mark.parametrize("text", ["open youtube and play a song", "open notepadd", "open the report", "open www.example.com"])
def test_anything_else_is_left_to_the_agent(text):
    r = reflex.match(text)
    assert r is None or r.action != "open_site"


def test_an_installed_app_wins_over_the_site(monkeypatch):
    monkeypatch.setattr(open_app, "_index", open_app.Index([open_app.App("whatsapp", "C:/x/WhatsApp.exe")]))
    assert reflex.match("open whatsapp").action == "open_app"


def test_the_early_open_takes_sites_too():
    r = reflex.early_open("open youtube and find a rust tutorial")
    assert r is not None and r.action == "open_site" and r.target == "youtube"


def test_open_site_uses_the_window_that_shows_it_else_a_new_tab():
    opened = []
    assert web.open_site("youtube", in_window=lambda title: title == "YouTube", opener=opened.append) == "its open window"
    assert opened == []
    assert web.open_site("gmail", in_window=lambda title: False, opener=opened.append) == "a new tab"
    assert opened == ["https://mail.google.com/"]


def test_instant_do_opens_it(monkeypatch):
    seen = []
    monkeypatch.setattr(web, "open_site", lambda key: seen.append(key) or "a new tab")
    r = instant.do("open_site", "YouTube")
    assert r.ok and r.said == "Opened YouTube in a new tab" and seen == ["youtube"]
    assert not instant.do("open_site", "my bank").ok


def test_the_talker_tool_knows_it():
    assert "open_site" in instant.TOOL["parameters"]["properties"]["action"]["enum"]


def test_it_can_be_turned_off(monkeypatch):
    monkeypatch.setattr(reflex, "LOCAL_SITES", False)
    assert reflex.match("open youtube") is None


def test_live_opens_it_and_says_so(tmp_path, monkeypatch):
    events, lines = [], []
    lv = Live(load(None, provider="fake", stt="fake:"), events.append, speak=False, cwd=str(tmp_path), screen=True)
    monkeypatch.setattr(instant, "do", lambda action, target: SimpleNamespace(ok=True, said="Opened YouTube in a new tab", ms=3))
    monkeypatch.setattr(lv, "_say_line", lambda said, language: lines.append(said))
    assert lv._reflex("open youtube")
    assert events[-1][:2] == ("state", "done") and lines and "YouTube" in lines[0] and "tab" not in lines[0]
