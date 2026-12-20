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


# ------------------------------------------------------------ --translate
def test_translate_setting_is_checked(monkeypatch):
    from flitli.config import ConfigError

    assert load(None).translate == ""
    for word in ("no", "None", "off"):
        assert load(None, translate=word).translate == "no"
    assert load(None, translate="Gemini").translate == "gemini"
    assert load(None, translate="openai:gpt-6-luna").translate == "openai:gpt-6-luna"
    assert load(None, translate="google:gemini-3.5-flash").translate == "gemini:gemini-3.5-flash"
    monkeypatch.setenv("FLITLI_TRANSLATE", "sarvam:sarvam-translate:v1")
    assert load(None).translate == "sarvam:sarvam-translate:v1"
    for other in ("anthropic:claude-haiku-5-5", "ollama:qwen3", "fake:x", "nosuch"):
        with pytest.raises(ConfigError, match="gemini, openai, sarvam"):
            load(None, translate=other)


def test_a_bare_vendor_means_its_translate_model():
    assert tr.model_spec("gemini") == "gemini:gemini-3.5-flash"
    assert tr.model_spec("openai") == "openai:gpt-6-luna"
    assert tr.model_spec("sarvam") == "sarvam:sarvam-translate:v1"
    assert tr.model_spec("openai:gpt-6.1-terra") == "openai:gpt-6.1-terra"


def test_default_is_sarvam_as_before(cfg, monkeypatch):
    monkeypatch.setattr(tr, "translate", lambda text, lang, *a: f"<{lang}:{text}>")
    assert tr.Replies("sat", cfg).text("Done.") == "<sat:Done.>"
    assert tr.Replies("gu", cfg).translator is None  # the model writes Gujarati itself
    assert tr.Replies("mai", load(None, provider="fake", translate="sarvam")).text("Done.") == "<mai:Done.>"


def test_sarvam_model_is_sent_to_sarvam(cfg, monkeypatch):
    from flitli.config import ConfigError

    seen = []
    r = tr.Replies("mai", load(None, provider="fake", translate="sarvam:mayura:v1"), _client("अनुवाद", seen))
    assert r.text("Done.") == "अनुवाद" and seen[0]["model"] == "mayura:v1"
    monkeypatch.delenv("SARVAM_API_KEY")
    with pytest.raises(ConfigError, match="SARVAM_API_KEY"):
        tr.Replies("mai", load(None, provider="fake", translate="sarvam"))


@pytest.mark.parametrize("choice, spec", [("gemini", "gemini:gemini-3.5-flash"), ("openai:gpt-6-luna", "openai:gpt-6-luna")])
def test_gemini_or_openai_translate_instead_of_sarvam(choice, spec, cfg, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    monkeypatch.setenv("OPENAI_API_KEY", "o")
    monkeypatch.setattr(tr, "translate", lambda *a: pytest.fail("Sarvam must not be called"))
    r = tr.Replies("sat", load(None, provider="fake", translate=choice))
    assert isinstance(r.translator, tr.ModelTranslator) and r.translator.model.name == spec
    assert r.model_language == "en"
    assert tr.Replies("hi", load(None, provider="fake", translate=choice)).translator is None


def test_model_translation_prompt_and_tally():
    from flitli.llm.fake import Fake
    from flitli.voice import usage

    usage.reset()

    class Counting(Fake):
        async def stream(self, messages, max_tokens=1500):
            self.seen.append(list(messages))
            self.usage.input_tokens, self.usage.output_tokens = 40, 12
            yield "काम हो गया"

    model = Counting()
    r = tr.Replies("sat", load(None, provider="fake"), translator=tr.ModelTranslator(model))
    assert r.text("Saved notes.txt.") == "काम हो गया (notes.txt)"  # names the translation lost are added back
    sent = model.seen[0]
    assert sent[0].role == "system" and "Santali" in sent[0].content and sent[1].content == "Saved notes.txt."
    tally = usage.read()
    assert tally.translate_chars == len("Saved notes.txt.") and tally.translate_model == "fake:demo"
    assert tally.translate_input_tokens == 40 and tally.translate_output_tokens == 12


def test_no_translate_is_english_with_nothing_translated(cfg, monkeypatch):
    monkeypatch.setattr(tr, "translate", lambda *a: pytest.fail("nothing may be translated"))
    no = load(None, provider="fake", stt="fake:x", translate="no")
    assert no.language == "en"
    r = tr.Replies(no.language, no)
    assert r.translator is None and r.model_language == "en" and r.text("Done.") == "Done."
    assert tr.Replies("sat", no).translator is None


def test_no_translate_writes_speech_down_in_english(monkeypatch):
    from flitli.voice.stt import make_stt

    monkeypatch.setenv("SARVAM_API_KEY", "s")
    assert make_stt("sarvam", load()).mode == "translate"  # default: speech into English, as before
    stt = make_stt("sarvam", load(None, translate="no"))
    assert stt.mode == "transcribe" and stt.language == "en"


def test_no_translate_runs_a_task_in_english(tmp_path, monkeypatch, capsys):
    from flitli import cli

    monkeypatch.setenv("FLITLI_FAKE_REPLIES", 'done "Folder made."')
    assert cli.main(["do", "--provider", "fake", "--no-screen", "--quiet", "--no-translate", "--cwd", str(tmp_path),
                     "मेरे लिए फ़ोल्डर बनाओ"]) == 0
    out = capsys.readouterr().out
    assert "Language: English" in out and "Folder made." in out


def test_translate_flags(monkeypatch, capsys):
    from flitli import cli

    parse = cli.build_parser().parse_args
    assert cli._translate(parse(["do", "--translate", "gemini", "hi"])) == "gemini"
    assert cli._translate(parse(["live", "--no-translate"])) == "no"
    assert cli._translate(parse(["do", "hi"])) is None
    with pytest.raises(SystemExit):
        parse(["do", "--translate", "gemini", "--no-translate", "hi"])  # one or the other
    capsys.readouterr()
    assert cli.main(["do", "--provider", "fake", "--translate", "no", "hi"]) == 2
    assert "--no-translate" in capsys.readouterr().err
    assert cli.main(["do", "--provider", "fake", "--translate", "anthropic", "hi"]) == 2
    assert "gemini, openai, sarvam" in capsys.readouterr().err


def test_failed_translation_keeps_english(cfg):
    def boom(text, lang):
        raise RuntimeError("down")

    assert tr.Replies("sat", cfg, translator=boom).text("Done.") == "Done."


def test_model_translation_is_priced_by_tokens(monkeypatch):
    from flitli.hands.agent import Outcome
    from flitli.voice.usage import VoiceUsage

    monkeypatch.setenv("FLITLI_INR_PER_USD", "100")
    tally = VoiceUsage(translate_chars=100, translate_model="gemini:gemini-2.0-flash", translate_model_chars=100,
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
