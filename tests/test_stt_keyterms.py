"""Speech-to-text listens for your names and app names (#201): Sarvam's
saaras:v4 gets them as keyterms, one JSON array in one form field. Offline:
httpx's mock transport."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from flitli.hands import names
from flitli.screen import open_app
from flitli.voice import stt
from flitli.voice.stt import SarvamSTT


def _pcm(seconds=1):
    return b"\0\0" * int(16000 * seconds)


def _form(body: bytes) -> dict:
    out = {}
    for part in body.split(b"--")[1:]:
        if b'name="' not in part or b'name="file"' in part:
            continue
        name = part.split(b'name="', 1)[1].split(b'"', 1)[0].decode()
        out[name] = part.split(b"\r\n\r\n", 1)[1].rsplit(b"\r\n", 1)[0].decode()
    return out


@pytest.fixture
def terms(monkeypatch, tmp_path):
    words = tmp_path / "words.txt"
    words.write_text("Bopaliya\nMorbi\n", encoding="utf-8")
    monkeypatch.setattr(names, "WORDS_FILE", words)
    monkeypatch.setattr(open_app, "_index", open_app.Index([
        open_app.App("vscode", "code.exe"), open_app.App("chrome", "chrome.exe"), open_app.App("zoom", "zoom.exe")]))
    monkeypatch.delenv("FLITLI_STT_HINTS", raising=False)


def test_keyterms_are_your_words_then_app_names(terms):
    assert stt.keyterms() == ["Bopaliya", "Morbi", "VS Code", "Google Chrome"]


def test_keyterms_limits(monkeypatch, tmp_path):
    words = tmp_path / "words.txt"
    words.write_text("\n".join(f"word{i} " + "x" * 80 for i in range(70)), encoding="utf-8")
    monkeypatch.setattr(names, "WORDS_FILE", words)
    monkeypatch.setattr(open_app, "_index", None)
    got = stt.keyterms()
    assert len(got) <= stt.KEYTERMS_MAX and all(len(t) <= stt.KEYTERM_CHARS for t in got)


def test_off_with_flitli_stt_hints_0(terms, monkeypatch):
    monkeypatch.setenv("FLITLI_STT_HINTS", "0")
    assert stt.keyterms() == []


def test_sent_as_one_json_array(terms):
    seen = {}

    def handler(req):
        seen.update(_form(req.content))
        return httpx.Response(200, json={"transcript": "open VS Code", "language_code": "gu-IN"})

    s = SarvamSTT("k", "https://api.sarvam.ai", mode="translate", client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    heard = asyncio.run(s.transcribe(_pcm()))
    assert heard.text == "open VS Code"
    assert json.loads(seen["keyterms"]) == ["Bopaliya", "Morbi", "VS Code", "Google Chrome"]
    assert seen["model"] == "saaras:v4"


def test_other_models_get_no_keyterms(terms):
    seen = {}

    def handler(req):
        seen.update(_form(req.content))
        return httpx.Response(200, json={"transcript": "hi"})

    s = SarvamSTT("k", "https://api.sarvam.ai", model="saarika:v2.5", mode="transcribe",
                  client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    asyncio.run(s.transcribe(_pcm()))
    assert "keyterms" not in seen


def test_refused_keyterms_retry_once_without_and_stop_sending(terms):
    calls = []

    def handler(req):
        form = _form(req.content)
        calls.append("keyterms" in form)
        if "keyterms" in form:
            return httpx.Response(400, json={"error": {"message": "keyterms not allowed"}})
        return httpx.Response(200, json={"transcript": "ok"})

    s = SarvamSTT("k", "https://api.sarvam.ai", client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    assert asyncio.run(s.transcribe(_pcm())).text == "ok"
    assert asyncio.run(s.transcribe(_pcm())).text == "ok"
    assert calls == [True, False, False]  # one refusal, then never again
    assert s.hints is False


def test_other_errors_still_fail(terms):
    def handler(req):
        return httpx.Response(401, json={"error": {"message": "bad key"}})

    s = SarvamSTT("k", "https://api.sarvam.ai", client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    with pytest.raises(stt.STTError):
        asyncio.run(s.transcribe(_pcm()))


def test_openai_style_services_get_them_as_the_prompt(terms):
    seen = {}

    def handler(req):
        seen.update(_form(req.content))
        return httpx.Response(200, json={"text": "open VS Code", "language": "en"})

    s = stt.OpenAISTT("groq", "whisper-large-v3", "k", "https://api.groq.com/openai/v1",
                      client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    assert asyncio.run(s.transcribe(_pcm())).text == "open VS Code"
    assert seen["prompt"] == "Bopaliya, Morbi, VS Code, Google Chrome."


def test_no_prompt_when_there_are_no_words(monkeypatch, tmp_path):
    monkeypatch.setattr(names, "WORDS_FILE", tmp_path / "none.txt")
    monkeypatch.setattr(open_app, "_index", None)
    seen = {}

    def handler(req):
        seen.update(_form(req.content))
        return httpx.Response(200, json={"text": "hi"})

    s = stt.OpenAISTT("openai", "gpt-4o-transcribe", "k", "https://api.openai.com/v1",
                      client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    asyncio.run(s.transcribe(_pcm()))
    assert "prompt" not in seen
