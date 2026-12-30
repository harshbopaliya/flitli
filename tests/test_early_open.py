"""early_open: "open Notepad and type ..." opens Notepad while the rest is still
said (idea from BUA Dive's steering every few words). Off by default."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from flitli import config
from flitli.config import load
from flitli.live import Live
from flitli.screen import instant, open_app, reflex


@pytest.fixture(autouse=True)
def apps(monkeypatch):
    idx = open_app.Index([open_app.App("notepad", "C:/Windows/notepad.exe"), open_app.App("excel", "C:/x/EXCEL.EXE")])
    monkeypatch.setattr(open_app, "_index", idx)
    return idx


@pytest.mark.parametrize("text,app", [
    ("open notepad and type hello", "notepad"),
    ("Open Notepad and then write a poem", "notepad"),
    ("notepad kholo aur hello likho", "notepad"),
    ("excel kholo ane total karo", "excel"),
])
def test_the_first_step_opens_once_they_go_past_the_app(text, app):
    r = reflex.early_open(text)
    assert r is not None and r.action == "open_app" and r.target == app


@pytest.mark.parametrize("text", [
    "open notepad", "open notepad and", "open note", "scroll down and open notepad", "open the file and read it",
    "search google for cats and dogs", "", "and then",
])
def test_nothing_opens_before_the_app_name_is_over_or_for_other_steps(text):
    assert reflex.early_open(text) is None


@pytest.fixture
def live(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(instant, "do", lambda action, target: opened.append((action, target)) or SimpleNamespace(ok=True))
    events = []
    cfg = load(None, provider="fake", stt="fake:")
    cfg.early_open = True
    lv = Live(cfg, events.append, speak=False, cwd=str(tmp_path), screen=True)
    return lv, opened


def _wait(cond, limit=3.0):
    end = time.monotonic() + limit
    while not cond() and time.monotonic() < end:
        time.sleep(0.01)


def test_it_opens_once_while_they_talk(live):
    lv, opened = live
    for text in ("open", "open notepad", "open notepad and", "open notepad and type", "open notepad and type hello"):
        lv._early_open(text)
        _wait(lambda: not lv._opening_early)
    assert opened == [("open_app", "notepad")]
    assert lv._opened_early is not None


def test_the_task_is_told_the_app_is_open_and_only_once(live):
    lv, _ = live
    lv._early_open("open notepad and type hello")
    _wait(lambda: lv._opened_early is not None)
    task = lv._with_opened("open notepad and type hello")
    assert "notepad" in task.lower() and "don't open it again" in task
    assert lv._with_opened("next task") == "next task"


def test_the_final_open_is_not_done_twice(live):
    """The final text lost the rest ("open notepad"): Notepad is already open."""
    lv, opened = live
    lv._early_open("open notepad and type hello")
    _wait(lambda: lv._opened_early is not None)
    assert lv._reflex("open notepad")
    assert opened == [("open_app", "notepad")]


def test_nothing_early_during_a_task_or_a_dry_run(live):
    lv, opened = live
    lv._task = object()
    lv._early_open("open notepad and type hello")
    lv._task, lv.dry_run = None, True
    lv._early_open("open notepad and type hello")
    time.sleep(0.05)
    assert opened == []


def test_an_old_one_is_forgotten_when_they_speak_again(live):
    lv, _ = live
    lv._opened_early = ("Notepad", reflex.early_open("open notepad and type"), lv.clock() - 30)
    lv.prepare()
    assert lv._opened_early is None


def test_off_by_default(monkeypatch):
    assert config.load().early_open is False
    monkeypatch.setenv("FLITLI_EARLY_OPEN", "on")
    assert config.load().early_open is True
