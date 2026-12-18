"""Replies in the languages the model does not write itself (no network)."""

from __future__ import annotations

import json
import threading

import httpx
import pytest

from flitli import languages
from flitli.config import load
from flitli.constants import TRANSLATE_REPLIES
from flitli.live import Live
from flitli.voice import translate as tr


def _client(answer, seen=None):
    def handler(request):
        if seen is not None:
            seen.append(json.loads(request.content))
        return httpx.Response(200, json={"translated_text": answer}) if isinstance(answer, str) else answer

    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def cfg(monkeypatch):
    monkeypatch.setenv("SARVAM_API_KEY", "k")
    return load(None, provider="fake", stt="fake:x")


def test_only_weaker_languages_go_through_english(cfg):
    assert TRANSLATE_REPLIES <= set(languages.INDIAN)
    assert tr.Replies("sat", cfg).model_language == "en"
    for lang in ("gu", "hi", "en", ""):
        r = tr.Replies(lang, cfg, _client(httpx.Response(500)))
        assert r.model_language == lang and r.text("hello") == "hello"


def test_request_and_reply_are_translated_once(cfg):
    seen = []
    r = tr.Replies("mai", cfg, _client("अनुवाद", seen))
    assert r.text("Done.") == r.text("Done.") == "अनुवाद"
    assert len(seen) == 1
    assert seen[0] == {"input": "Done.", "source_language_code": "en-IN", "target_language_code": "mai-IN",
                       "model": "sarvam-translate:v1", "mode": "formal"}


def test_names_the_translation_changed_are_added_back():
    assert tr.keep_exact("Saved to snake.py.", "बचाओल गेल") == "बचाओल गेल (snake.py)"
    assert tr.keep_exact("Saved to snake.py.", "snake.py बचाओल गेल") == "snake.py बचाओल गेल"
    assert tr.keep_exact(r"Replace the file C:\x\a.txt?", "?") == r"? (C:\x\a.txt)"
    assert tr.keep_exact("I'm making 'Harsh Bill' on the user's desktop.", "हर्ष") == "हर्ष (Harsh Bill)"
    assert tr.keep_exact('Folder "Harsh Bill" is ready.', "Harsh Bill ठीक") == "Harsh Bill ठीक"
    assert tr.keep_exact("All 3.5 steps are done. Enjoy!", "ठीक") == "ठीक"


def test_english_is_shown_when_translation_is_not_possible(cfg, monkeypatch):
    assert tr.Replies("sat", cfg, _client(httpx.Response(429, json={}))).text("Done.") == "Done."
    monkeypatch.delenv("SARVAM_API_KEY")
    assert tr.Replies("sat", load(None, provider="fake", stt="fake:x")).model_language == "sat"  # the model tries itself


def test_live_translates_replies_but_never_the_command_to_approve(tmp_path, monkeypatch, cfg):
    monkeypatch.setattr(tr, "translate", lambda text, *a: f"<{text}>")
    monkeypatch.setenv("FLITLI_FAKE_REPLIES", 'say "Working"\nwrite "a.txt" <<EOF\nnew\nEOF\n---\ndone "All done"')
    (tmp_path / "a.txt").write_text("old", encoding="utf-8")
    events = []
    live = Live(cfg, None, speak=False, cwd=str(tmp_path), screen=False)

    def post(event):
        events.append(event)
        if event[:2] == ("state", "asking"):
            threading.Timer(0.05, live.answer, args=(True,)).start()

    live.post, live.language = post, "sat"
    live.work(text="task")
    states = {e[1]: e for e in events if e[0] == "state"}
    assert ("state", "speaking", "<Working>", "") in events
    question = f"Replace the file {tmp_path / 'a.txt'}?"
    assert states["asking"][2:] == (f"<{question}>", question)
    assert states["done"][2] == "<All done>"
