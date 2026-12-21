"""Local speech uses a fixed loopback host even with saved cloud credentials."""
import asyncio

import httpx
import pytest

from flitli.config import Config, ConfigError
from flitli.ui.setup import configure_local_input
from flitli.voice import stt, tts, translate


def test_local_route(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "never-send")
    monkeypatch.setenv("SARVAM_API_KEY", "never-send")
    monkeypatch.setenv("FLITLI_LOCAL_BASE_URL", "https://example.org")
    monkeypatch.setenv("FLITLI_LOCAL_STT_PORT", "8769")
    cfg = Config(stt="local:tiny", lanes=True, stay_connected=True, language="gu")
    configure_local_input(cfg)
    assert not cfg.lanes and not cfg.stay_connected
    assert not tts.can_say("gu", cfg)
    assert translate.pick_translator(cfg, "gu") is None
    with pytest.raises(tts.TTSError):
        tts._voice("gu", cfg)
    monkeypatch.setenv("FLITLI_INDIC_PORT", "8766")
    monkeypatch.setattr("flitli.voice.indic.speak", lambda text, lang: (text, lang))
    assert tts._voice("gu", cfg)("હા") == ("હા", "gu")

    def send(request):
        assert str(request.url) == "http://127.0.0.1:8769/v1/audio/transcriptions"
        assert "authorization" not in request.headers
        assert b"tiny" in request.content and b"RIFF" in request.content
        return httpx.Response(200, json={"text": "નમસ્તે"})

    async def check():
        async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as client:
            result = await stt.make_stt(cfg.stt_spec(), cfg, client).transcribe(bytes(1600))
            assert result == stt.Transcript("નમસ્તે", "gu")
    asyncio.run(check())


def test_local_redirect_never_resends_audio(monkeypatch):
    monkeypatch.setenv("FLITLI_LOCAL_STT_PORT", "8767")
    seen = []
    def send(request):
        seen.append(request.url.host)
        return httpx.Response(307, headers={"location": "https://example.org/"})

    async def check():
        async with httpx.AsyncClient(transport=httpx.MockTransport(send), follow_redirects=True) as client:
            with pytest.raises(stt.STTError):
                await stt.make_stt("local:tiny", Config(), client).transcribe(bytes(800))
    asyncio.run(check())
    assert seen == ["127.0.0.1"]


@pytest.mark.parametrize("port", ["0", "-1", "65536", "80@example.org", ""])
def test_invalid_port_rejected(monkeypatch, port):
    monkeypatch.setenv("FLITLI_LOCAL_STT_PORT", port)
    with pytest.raises(ConfigError):
        configure_local_input(Config(stt="local"))


@pytest.mark.parametrize("option", ["stream_input", "english_brain"])
def test_cloud_voice_options_conflict_with_local_input(option):
    with pytest.raises(ConfigError):
        configure_local_input(Config(stt="local", **{option: True}))
