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


# ------------------------------------------------------------ any model translates
def test_translator_setting_is_checked(monkeypatch):
    from flitli.config import ConfigError

    assert load(None).translator == "" and load(None).translate == "rare"
    assert load(None, translator="Gemini:gemini-3.5-flash").translator == "Gemini:gemini-3.5-flash"
    assert load(None, translator="OFF").translator == "off"
    with pytest.raises(ConfigError, match="unknown provider"):
        load(None, translator="nosuch:model")
    with pytest.raises(ConfigError, match="translate must be"):
        load(None, translate="some")


def test_any_chat_model_can_translate(monkeypatch):
    from flitli.llm.fake import Fake
    from flitli.voice import usage

    usage.reset()
    model = Fake(replies=["काम हो गया (notes.txt)"])
    model.usage.input_tokens, model.usage.output_tokens = 40, 12
    r = tr.Replies("sat", load(None, provider="fake"), translator=tr.ModelTranslator(model))
    assert r.model_language == "en"
    assert r.text("Saved notes.txt.") == "काम हो गया (notes.txt)"
    sent = model.seen[0]
    assert sent[0].role == "system" and "Santali" in sent[0].content and sent[1].content == "Saved notes.txt."
    tally = usage.read()
    assert tally.translate_chars == len("Saved notes.txt.") and tally.translate_model == "fake:demo"
    assert tally.translate_input_tokens == 40 and tally.translate_output_tokens == 12


def test_translator_spec_picks_that_model(monkeypatch):
    monkeypatch.setenv("FLITLI_FAKE_REPLIES", "अनुवाद")
    r = tr.Replies("mai", load(None, provider="fake", translator="fake:translator"))
    assert isinstance(r.translator, tr.ModelTranslator) and r.translator.model.name == "fake:translator"
    assert r.text("Done.") == "अनुवाद"


def test_translate_all_uses_the_brain_with_no_extra_key(monkeypatch):
    cfg = load(None, provider="fake:brain", translate="all")
    r = tr.Replies("gu", cfg)
    assert r.model_language == "en" and r.translator.model.name == "fake:brain"
    assert tr.Replies("en", cfg).translator is None  # English needs no translation
    assert tr.Replies("gu", load(None, provider="fake")).model_language == "gu"  # rare: the model writes Gujarati itself


def test_sarvam_stays_first_when_its_key_is_set(cfg, monkeypatch):
    monkeypatch.setattr(tr, "translate", lambda text, lang, *a: f"<{lang}:{text}>")
    all_cfg = load(None, provider="fake", translate="all")
    assert tr.Replies("ta", all_cfg).text("Done.") == "<ta:Done.>"
    r = tr.Replies("fr", all_cfg)  # Sarvam can't do French: the brain translates
    assert isinstance(r.translator, tr.ModelTranslator)


def test_translator_off_and_failures_keep_english(cfg, monkeypatch):
    assert tr.Replies("sat", load(None, provider="fake", translator="off")).model_language == "sat"

    def boom(text, lang):
        raise RuntimeError("down")

    assert tr.Replies("sat", cfg, translator=boom).text("Done.") == "Done."


def test_model_translation_is_priced_by_tokens(monkeypatch):
    from flitli.hands.agent import Outcome
    from flitli.voice.usage import VoiceUsage

    monkeypatch.setenv("FLITLI_INR_PER_USD", "100")
    tally = VoiceUsage(translate_chars=100, translate_model="anthropic:claude-haiku-5-5", translate_model_chars=100,
                       translate_input_tokens=1_000_000, translate_output_tokens=0)
    out = Outcome()
    out.add_voice_usage(tally)
    assert out.translate_cost_inr == pytest.approx(10.0)  # $0.10 per 1M input tokens
    assert "translating" not in out.cost_missing
    tally.translate_model = "nosuch:model"
    out = Outcome()
    out.add_voice_usage(tally)
    assert out.translate_cost_inr is None and "translating" in out.cost_missing


def test_model_translation_works_inside_a_running_event_loop():
    import asyncio

    from flitli.llm.fake import Fake

    async def agent_step():  # say() is called from the agent's own loop
        return tr.ModelTranslator(Fake(replies=["ठीक"]))("OK", "hi")

    assert asyncio.run(agent_step()) == "ठीक"
