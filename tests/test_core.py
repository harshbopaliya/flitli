"""Config, languages, model adapters, speech and the CLI. No network: every
HTTP call goes to an httpx mock transport."""

from __future__ import annotations

import asyncio
import base64
import builtins
import json

import httpx
import pytest

from flitli import cli, languages
from flitli.config import ConfigError, check_url, load, split_spec
from flitli.llm import ModelError, get_model
from flitli.llm.base import Message, scrub
from flitli.voice import audio, tts
from flitli.voice.stt import SarvamSTT, STTError, make_stt


def sse(*events) -> bytes:
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events).encode() + b"data: [DONE]\n\n"


def mock_client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def collect(model, messages) -> str:
    async def run():
        return "".join([chunk async for chunk in model.stream(messages)])

    return asyncio.run(run())


MSGS = [Message("system", "be brief"), Message("user", "namaste")]


# ------------------------------------------------------------------- config
def test_split_spec_and_aliases():
    assert split_spec("openrouter:google/gemini-3.5-flash") == ("openrouter", "google/gemini-3.5-flash")
    assert split_spec("Kimi:kimi-k2") == ("moonshot", "kimi-k2")
    assert split_spec("claude:x") == ("anthropic", "x")


def test_url_safety(monkeypatch):
    assert check_url("x", "https://api.example.com/v1/") == "https://api.example.com/v1"
    assert check_url("ollama", "http://127.0.0.1:11434/v1")
    for bad in ("http://10.0.0.5/v1", "https://user:pw@api.example.com", "ftp://x", "nonsense"):
        with pytest.raises(ConfigError):
            check_url("x", bad)
    monkeypatch.setenv("FLITLI_ALLOW_HTTP", "1")
    assert check_url("x", "http://10.0.0.5/v1")


def test_config_file_env_and_flags(tmp_path, monkeypatch):
    f = tmp_path / "c.toml"
    f.write_text('provider = "gemini:a"\nlanguage = "ta"\n[base_urls]\nollama = "http://127.0.0.1:9999/v1"\n', encoding="utf-8")
    cfg = load(f)
    assert cfg.provider == "gemini:a" and cfg.language == "ta"
    assert cfg.base_url("ollama") == "http://127.0.0.1:9999/v1"
    monkeypatch.setenv("FLITLI_PROVIDER", "anthropic:b")
    assert load(f).provider == "anthropic:b"
    assert load(f, provider="sarvam:c").provider == "sarvam:c"
    f.write_text('providr = "x"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="unknown setting"):
        load(f)


def test_model_auto_pick(monkeypatch):
    with pytest.raises(ConfigError, match="no model chosen"):
        load().model_spec()
    monkeypatch.setenv("SARVAM_API_KEY", "s")
    assert load().model_spec() == "sarvam:sarvam-105b"  # the only key: Sarvam thinks too
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    assert load().model_spec().startswith("gemini:")
    monkeypatch.setenv("CLAUDE_API_KEY", "c")
    assert load().model_spec() == "anthropic:claude-haiku-5-5"  # Claude thinks...
    assert load().stt_spec() == "sarvam:saaras:v4"  # ...and Sarvam listens


# ---------------------------------------------------------------- languages
def test_22_indian_languages_and_codes():
    assert len(languages.INDIAN) == 22
    assert languages.normalize("hi-IN") == "hi"
    assert languages.normalize("od-IN") == "or"
    assert languages.normalize("Tamil") == "ta"
    assert languages.normalize("auto") == ""
    assert languages.to_sarvam("or") == "od-IN" and languages.to_sarvam("kok") == "kok-IN"
    assert languages.to_sarvam("fr") == "unknown"
    assert languages.from_sarvam("unknown") == ""
    with pytest.raises(languages.LanguageError):
        languages.normalize("123")


def test_guess_language_from_script():
    assert languages.guess("मेरे Desktop पर फ़ोल्डर बनाओ") == "hi"
    assert languages.guess("என் கோப்புகளை காட்டு") == "ta"
    assert languages.guess("আমার ফাইল") == "bn"
    assert languages.guess("Desktop par file banao") == ""


# ----------------------------------------------------------- model adapters
def test_openai_compatible_streams_text_and_usage():
    seen = {}

    def handler(req):
        seen["url"] = str(req.url)
        seen["auth"] = req.headers.get("authorization")
        seen["body"] = json.loads(req.content)
        body = sse(
            {"choices": [{"delta": {"content": "नम"}}]},
            {"choices": [{"delta": {"content": "स्ते"}}]},
            {"choices": [], "usage": {"prompt_tokens": 7, "completion_tokens": 2}},
        )
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    import os

    os.environ["MISTRAL_API_KEY"] = "m-key"
    try:
        model = get_model("mistral:mistral-large-latest", load(), client=mock_client(handler))
        assert collect(model, MSGS) == "नमस्ते"
    finally:
        del os.environ["MISTRAL_API_KEY"]
    assert seen["url"] == "https://api.mistral.ai/v1/chat/completions"
    assert seen["auth"] == "Bearer m-key"
    assert seen["body"]["messages"][0] == {"role": "system", "content": "be brief"}
    assert model.usage.input_tokens == 7 and model.usage.output_tokens == 2


def test_anthropic_format(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a-key")
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        seen["key"] = req.headers["x-api-key"]
        return httpx.Response(200, content=sse(
            {"type": "message_start", "message": {"usage": {"input_tokens": 5}}},
            {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "hello"}},
            {"type": "message_delta", "usage": {"output_tokens": 1}},
        ))

    model = get_model("claude:claude-sonnet-5-5", load(), client=mock_client(handler))
    assert collect(model, MSGS + [Message("user", "again")]) == "hello"
    assert seen["key"] == "a-key"
    assert seen["body"]["system"] == "be brief"
    assert seen["body"]["messages"] == [{"role": "user", "content": "namaste\n\nagain"}]
    assert model.usage.input_tokens == 5 and model.usage.output_tokens == 1


def test_gemini_format_skips_thoughts(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g-key")
    seen = {}

    def handler(req):
        seen["url"] = str(req.url)
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, content=sse(
            {"candidates": [{"content": {"parts": [{"text": "thinking", "thought": True}, {"text": "ok"}]}}]},
        ))

    model = get_model("gemini:gemini-3.5-flash", load(), client=mock_client(handler))
    assert collect(model, MSGS) == "ok"
    assert seen["url"].endswith("/models/gemini-3.5-flash:streamGenerateContent?alt=sse")
    assert seen["body"]["systemInstruction"]["parts"][0]["text"] == "be brief"


def test_sarvam_and_azure_headers(monkeypatch):
    monkeypatch.setenv("SARVAM_API_KEY", "s-key")
    s = get_model("sarvam:sarvam-105b", load())
    assert s.base_url == "https://api.sarvam.ai/v1"
    assert s.headers()["api-subscription-key"] == "s-key"
    assert "stream_options" not in s.payload(MSGS, 10) and s.payload(MSGS, 10)["reasoning_effort"] is None
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "az")
    monkeypatch.setenv("FLITLI_AZURE_BASE_URL", "https://me.openai.azure.com/openai/v1")
    a = get_model("azure:my-deployment", load())
    assert a.headers() == {"content-type": "application/json", "api-key": "az"}


@pytest.mark.parametrize("spec,host", [
    ("kimi:k2", "api.moonshot.ai"), ("grok:g", "api.x.ai"), ("minimax:m", "api.minimax.io"),
    ("deepseek:d", "api.deepseek.com"), ("bedrock:b", "bedrock-runtime"), ("openrouter:a/b", "openrouter.ai"),
    ("ollama:qwen3", "127.0.0.1:11434"), ("groq:l", "api.groq.com"),
])
def test_vendor_urls(spec, host):
    assert host in get_model(spec, load()).base_url


def test_errors_are_scrubbed(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-supersecretvalue1234567")

    def handler(req):
        return httpx.Response(401, json={"error": {"message": "bad key sk-supersecretvalue1234567"}})

    model = get_model("openai:x", load(), client=mock_client(handler))
    with pytest.raises(ModelError) as err:
        collect(model, MSGS)
    assert "supersecret" not in str(err.value) and "HTTP 401" in str(err.value)
    assert "***" in scrub("token abcdefghijklmnopqrstuvwxyz")


def test_missing_key_and_unknown_vendor():
    with pytest.raises(ModelError, match="ANTHROPIC_API_KEY"):
        get_model("anthropic:x", load()).headers()
    with pytest.raises(ConfigError, match="unknown provider"):
        get_model("nope:x", load())


# ------------------------------------------------------------------- speech
def pcm(seconds: float) -> bytes:
    return b"\x00\x00" * int(seconds * audio.RATE)


def test_sarvam_stt_request_and_language():
    seen = {}

    def handler(req):
        seen["url"] = str(req.url)
        seen["key"] = req.headers["api-subscription-key"]
        seen["body"] = req.content
        return httpx.Response(200, json={"transcript": " नमस्ते ", "language_code": "hi-IN"})

    stt = SarvamSTT("s-key", "https://api.sarvam.ai", mode="codemix", client=mock_client(handler))
    heard = asyncio.run(stt.transcribe(pcm(1)))
    assert heard.text == "नमस्ते" and heard.language == "hi"
    assert seen["url"] == "https://api.sarvam.ai/speech-to-text" and seen["key"] == "s-key"
    assert b"saaras:v4" in seen["body"] and b"codemix" in seen["body"] and b"unknown" in seen["body"]


def test_sarvam_stt_translates_to_english_by_default(monkeypatch):
    def handler(req):
        return httpx.Response(200, json={"transcript": "Open Notepad", "language_code": "gu-IN"})

    monkeypatch.setenv("SARVAM_API_KEY", "k")
    stt = make_stt("sarvam", load(), mock_client(handler))
    heard = asyncio.run(stt.transcribe(pcm(1)))
    assert stt.last_form["mode"] == "translate"
    assert heard.text == "Open Notepad" and heard.language == "gu"  # the reply stays in Gujarati

    monkeypatch.setenv("FLITLI_SARVAM_MODE", "transcribe")
    assert make_stt("sarvam", load()).mode == "transcribe"


def test_sarvam_stt_limits():
    with pytest.raises(STTError, match="30 seconds"):
        asyncio.run(SarvamSTT("k", "https://api.sarvam.ai").transcribe(pcm(31)))
    with pytest.raises(STTError, match="SARVAM_API_KEY"):
        asyncio.run(SarvamSTT(None, "https://api.sarvam.ai").transcribe(pcm(1)))
    with pytest.raises(ConfigError):
        SarvamSTT("k", "https://api.sarvam.ai", mode="shout")


def test_make_stt(monkeypatch):
    monkeypatch.setenv("SARVAM_API_KEY", "k")
    assert make_stt("sarvam", load()).name == "sarvam:saaras:v4"
    assert asyncio.run(make_stt("fake:नमस्ते", load()).transcribe(b"")).language == "hi"
    with pytest.raises(ConfigError):
        make_stt("openai", load())


def test_tts_request_and_decode():
    wav = b"RIFF....WAVE"

    def handler(req):
        body = json.loads(req.content)
        assert body["language_code"] == "ta-IN" and body["text"] == "சரி"
        return httpx.Response(200, json={"audios": [base64.b64encode(wav).decode()]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert tts.synthesize("சரி", "ta", "k", "https://api.sarvam.ai", client) == wav
    assert tts.can_speak("or") and tts.can_speak("") and not tts.can_speak("sat")
    with pytest.raises(tts.TTSError):
        tts.synthesize("x", "sat", "k", "https://api.sarvam.ai")


def test_audio_helpers(tmp_path):
    import wave

    path = tmp_path / "a.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\x10\x00\x20\x00" * 800)
    mono, rate = audio.read_wav(str(path))
    assert rate == 8000 and len(mono) == 1600
    assert len(audio.resample(mono, 8000, 16000)) == 3200
    assert audio.to_wav(mono, 8000).startswith(b"RIFF")


# ---------------------------------------------------------------------- CLI
def test_cli_do_with_fake_model(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("FLITLI_FAKE_REPLIES", 'say "शुरू"\n---\ndone "हो गया"')
    code = cli.main(["do", "--provider", "fake", "--cwd", str(tmp_path), "Desktop पर फ़ाइल बनाओ"])
    out = capsys.readouterr().out
    assert code == 0 and "हो गया" in out and "Hindi" in out


def test_cli_voice_file(monkeypatch, tmp_path, capsys):
    wav = tmp_path / "t.wav"
    wav.write_bytes(audio.to_wav(pcm(0.5)))
    monkeypatch.setenv("FLITLI_FAKE_REPLIES", 'done "ok"')
    code = cli.main(["do", "--provider", "fake", "--stt", "fake:folder banao", "--voice-file", str(wav)])
    assert code == 0 and "You said: folder banao" in capsys.readouterr().out


def test_cli_errors_and_info(capsys):
    assert cli.main(["do", "--provider", "fake"]) == 2
    assert cli.main(["do", "--provider", "nope:x", "hi"]) == 2
    assert cli.main(["languages"]) == 0
    out = capsys.readouterr().out
    assert "Santali" in out and "Tamil *" in out
    assert cli.main(["doctor"]) == 0


def test_doctor_without_the_systems_sound_library(monkeypatch, capsys):
    real = builtins.__import__

    def missing(name, *args, **kwargs):
        if name == "sounddevice":
            raise OSError("PortAudio library not found")
        return real(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing)
    assert cli.main(["doctor"]) == 0
    assert "Microphone support: no (PortAudio library not found" in capsys.readouterr().out


def test_env_file(tmp_path, monkeypatch):
    from flitli.config import load_env_files, read_env_file

    f = tmp_path / ".env"
    f.write_text('# keys\nSARVAM_API_KEY="s-from-file"\nexport CLAUDE_API_KEY=c-from-file\nGEMINI_API_KEY=\nbad line\n', encoding="utf-8")
    assert read_env_file(f) == {"SARVAM_API_KEY": "s-from-file", "CLAUDE_API_KEY": "c-from-file", "GEMINI_API_KEY": ""}
    monkeypatch.setenv("SARVAM_API_KEY", "s-from-env")
    monkeypatch.delenv("CLAUDE_API_KEY", raising=False)
    assert load_env_files([f]) == [f]
    import os

    assert os.environ["SARVAM_API_KEY"] == "s-from-env"  # the environment wins
    assert load().api_key("anthropic") == "c-from-file"  # CLAUDE_API_KEY works for Claude
    monkeypatch.delenv("CLAUDE_API_KEY")


# ------------------------------------------------------------- reliability
def test_retries_rate_limit_then_succeeds(monkeypatch):
    monkeypatch.setenv("FLITLI_RETRY_SCALE", "0")
    monkeypatch.setenv("GROQ_API_KEY", "k")
    calls = []

    def handler(req):
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(429 if len(calls) == 1 else 503, json={"error": {"message": "busy"}}, headers={"retry-after": "1"})
        return httpx.Response(200, content=sse({"choices": [{"delta": {"content": "ok"}}]}))

    model = get_model("groq:x", load(), client=mock_client(handler))
    assert collect(model, MSGS) == "ok" and len(calls) == 3


def test_gives_up_after_three_attempts_and_never_retries_401(monkeypatch):
    monkeypatch.setenv("FLITLI_RETRY_SCALE", "0")
    monkeypatch.setenv("GROQ_API_KEY", "k")
    calls = []

    def busy(req):
        calls.append(1)
        return httpx.Response(529, json={"error": {"message": "overloaded"}})

    with pytest.raises(ModelError, match="HTTP 529"):
        collect(get_model("groq:x", load(), client=mock_client(busy)), MSGS)
    assert len(calls) == 3
    calls.clear()

    def denied(req):
        calls.append(1)
        return httpx.Response(401, json={"error": {"message": "bad key"}})

    with pytest.raises(ModelError, match="HTTP 401"):
        collect(get_model("groq:x", load(), client=mock_client(denied)), MSGS)
    assert len(calls) == 1


def test_network_error_is_retried_then_explained(monkeypatch):
    monkeypatch.setenv("FLITLI_RETRY_SCALE", "0")
    monkeypatch.setenv("GROQ_API_KEY", "k")

    def down(req):
        raise httpx.ConnectError("no route")

    with pytest.raises(ModelError, match="internet connection"):
        collect(get_model("groq:x", load(), client=mock_client(down)), MSGS)


def test_retry_delay():
    from flitli.llm.base import retry_delay

    assert retry_delay(1, None) == 1 and retry_delay(3, None) == 4
    assert retry_delay(1, "7") == 7 and retry_delay(1, "999") == 30 and retry_delay(2, "soon") == 2


def test_friendly_errors():
    from flitli.llm.base import ModelError

    assert "Check the key" in cli.friendly(ModelError("HTTP 401: invalid x-api-key"))
    assert "model name" in cli.friendly(ModelError("HTTP 404: model not found"))
    assert "rate limit" in cli.friendly(ModelError("HTTP 429: slow down"))


def test_cli_prints_error_not_traceback(monkeypatch, capsys):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a")

    async def boom(self, messages, max_tokens=1500):
        raise ModelError("HTTP 401: invalid x-api-key")
        yield ""  # pragma: no cover

    from flitli.llm.anthropic import Anthropic

    monkeypatch.setattr(Anthropic, "stream", boom)
    assert cli.main(["do", "--provider", "claude:x", "hi"]) == 1
    assert "Check the key" in capsys.readouterr().err


def test_plain_flitli_is_interactive(monkeypatch, capsys):
    monkeypatch.setenv("FLITLI_FAKE_REPLIES", 'done "first"\n---\ndone "second"')
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    answers = iter(["task one", ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    assert cli.main(["--provider", "fake"]) == 0
    out = capsys.readouterr().out
    assert "tell me what to do" in out and "first" in out and "steps in" in out and "Cost: ₹0.00" in out


# ------------------------------------------------------------------- pricing
def test_pricing_lookup_and_inr_math(monkeypatch):
    from flitli.llm.pricing import cost_inr, format_inr, lookup_price

    assert lookup_price("ollama:qwen3").input_per_m == 0.0
    assert lookup_price("fake:demo").input_per_m == 0.0
    assert lookup_price("openrouter:anthropic/claude-sonnet-5-5").output_per_m == 10.0
    assert lookup_price("anthropic:claude-sonnet-4-5-20250929").input_per_m == 3.0
    assert lookup_price("openai:o3-mini").input_per_m == 1.10
    assert lookup_price("openai:o3-mini-2025-01-31").output_per_m == 4.40
    assert lookup_price("openai:o3-ultra") is None
    assert lookup_price("openai:unknown-custom-model") is None

    monkeypatch.setenv("FLITLI_INR_PER_USD", "100")
    # gpt-6.1-terra: 1.00/M uncached, 0.05/M cached, 5.00/M output
    # 200k total in (100k cached + 100k uncached) + 10k out = 0.10 + 0.005 + 0.05 = $0.155 -> ₹15.50
    amount = cost_inr("openai:gpt-6.1-terra", 200_000, 10_000, cached_tokens=100_000)
    assert amount == pytest.approx(15.5)
    assert format_inr(amount) == "₹15.50"
    # Sarvam is natively priced in INR regardless of FLITLI_INR_PER_USD, and ignores cached discount
    assert cost_inr("sarvam:sarvam-105b", 100_000, 20_000, cached_tokens=50_000) == pytest.approx(1.5)
    assert format_inr(0.42) == "₹0.42"
    assert format_inr(0.0034) == "₹0.0034"
    assert format_inr(0.0) == "₹0.00"


def test_cli_prints_rupee_cost_for_paid_model(monkeypatch, tmp_path, capsys):
    import asyncio

    from flitli.hands import filetree
    from flitli.hands.agent import DoAgent, Hooks
    from flitli.hands.filetree import FileTree
    from flitli.llm import Fake, pricing

    monkeypatch.setenv("FLITLI_INR_PER_USD", "85")
    monkeypatch.setattr(filetree, "default_roots", lambda: [tmp_path])

    class PricedFake(Fake):
        @property
        def name(self):
            return "openai:gpt-6.1-terra"

        async def stream(self, messages, max_tokens=1500):
            self.usage.input_tokens = 1_000
            self.usage.output_tokens = 200
            yield self.replies.pop(0)

    priced = PricedFake(replies=['done "ok"'])
    agent = DoAgent(priced, Hooks(confirm=lambda _: False, say=lambda _: None), str(tmp_path / "data"),
                    cwd=str(tmp_path), tree=FileTree(tmp_path / "data", [tmp_path]))
    out = asyncio.run(agent.run("hi"))
    expected = pricing.cost_inr("openai:gpt-6.1-terra", 1_000, 200)
    assert out.cost_inr == pytest.approx(expected)

    monkeypatch.setattr("flitli.llm.get_model", lambda spec, cfg: PricedFake(replies=['done "ok"']))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-1234567890")
    assert cli.main(["do", "--provider", "openai:gpt-6.1-terra", "--cwd", str(tmp_path), "hi"]) == 0
    stdout = capsys.readouterr().out
    assert f"Cost: {pricing.format_inr(expected)}" in stdout


def test_short_vs_long_task_routing_and_fallback(tmp_path, monkeypatch, capsys):
    from flitli.hands import filetree
    from flitli.hands.agent import DoAgent, Hooks
    from flitli.hands.filetree import FileTree
    from flitli.llm import FallbackModel, Fake, get_task_model, pricing

    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-1")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-1")
    monkeypatch.setenv("GEMINI_API_KEY", "sk-gem-1")
    cfg = load()

    short_specs = cfg.model_candidates("check git status")
    # Haiku is the default Claude brain, so a short task needs no separate fast model.
    assert short_specs == ["anthropic:claude-haiku-5-5", "gemini:gemini-3.5-flash"]

    long_specs = cfg.model_candidates("convert report.docx in Documents to PDF and then email it to the team")
    assert long_specs == ["anthropic:claude-haiku-5-5", "gemini:gemini-3.5-flash"]

    # Explicit --provider, FLITLI_PROVIDER, and config.toml provider remain pinned (never cross-vendor).
    assert load(provider="openai:gpt-5").model_candidates("check git status") == ["openai:gpt-5"]
    cfg_toml = tmp_path / "pinned.toml"
    cfg_toml.write_text('provider = "openai:gpt-5"\n', encoding="utf-8")
    assert load(cfg_toml).model_candidates("check git status") == ["openai:gpt-5"]
    monkeypatch.setenv("FLITLI_PROVIDER", "openai:gpt-5")
    assert load().model_candidates("check git status") == ["openai:gpt-5"]
    monkeypatch.delenv("FLITLI_PROVIDER")

    monkeypatch.setenv("FLITLI_RETRY_SCALE", "0")

    def handler(req: httpx.Request) -> httpx.Response:
        if "api.anthropic.com" in str(req.url):
            return httpx.Response(429, json={"error": {"message": "rate limited"}})
        if "generativelanguage.googleapis.com" in str(req.url):
            return httpx.Response(200, content=sse({
                "candidates": [{"content": {"parts": [{"text": 'done "from gemini"'}]}}],
                "usageMetadata": {"promptTokenCount": 1_000_000, "candidatesTokenCount": 100_000, "cachedContentTokenCount": 500_000},
            }))
        raise AssertionError(f"unexpected URL: {req.url}")

    # Direct FallbackModel streaming + cached token usage + INR cost uses actual answering model.
    model = get_task_model(cfg, "convert report.docx to PDF and then summarize it", client=mock_client(handler))
    assert isinstance(model, FallbackModel)
    monkeypatch.setattr(filetree, "default_roots", lambda: [tmp_path])
    monkeypatch.setenv("FLITLI_INR_PER_USD", "100")
    agent = DoAgent(model, Hooks(confirm=lambda _: False, say=lambda _: None), str(tmp_path / "data"),
                    cwd=str(tmp_path), tree=FileTree(tmp_path / "data", [tmp_path]))
    res = asyncio.run(agent.run("convert report.docx to PDF and then summarize it"))
    assert res.done and res.summary == "from gemini"
    assert model.name == "gemini:gemini-3.5-flash"
    assert res.cached_tokens == 500_000
    assert res.cost_inr == pytest.approx(pricing.cost_inr("gemini:gemini-3.5-flash", 1_000_000, 100_000, 500_000))
    out = capsys.readouterr().out
    assert "anthropic:claude-haiku-5-5" in out and "switched to gemini:gemini-3.5-flash" in out

    # Explicit provider error fails without falling back to another vendor.
    pinned_model = get_task_model(load(provider="anthropic:claude-sonnet-5-5"), "hi", client=mock_client(handler))
    assert not isinstance(pinned_model, FallbackModel)
    with pytest.raises(ModelError):
        collect(pinned_model, MSGS)

    # Partial streaming failure raises instead of replaying on a second provider.
    replayed = []

    class PartialModel(Fake):
        async def stream(self, messages, max_tokens=1500):
            yield "partial"
            raise ModelError("stream cut off")

    class BackupModel(Fake):
        async def stream(self, messages, max_tokens=1500):
            replayed.append(True)
            yield "backup"

    partial_fb = FallbackModel([PartialModel(model="m1"), BackupModel(model="m2")])
    with pytest.raises(ModelError, match="stream cut off"):
        collect(partial_fb, MSGS)
    assert replayed == []

    # When all providers fail, the last ModelError is raised.
    class NamedFake(Fake):
        @property
        def name(self) -> str:
            return self.model

    class FailingModel(NamedFake):
        async def stream(self, messages, max_tokens=1500):
            raise ModelError(f"{self.name} down")
            yield ""

    all_fail = FallbackModel([FailingModel(model="m1"), FailingModel(model="m2")])
    with pytest.raises(ModelError, match="down"):
        collect(all_fail, MSGS)

    # Typed CLI task uses get_task_model fallback cleanly.
    monkeypatch.setattr("flitli.llm.get_model", lambda spec, c, client=None: (
        FailingModel(model=spec) if "anthropic" in spec
        else NamedFake(model=spec, replies=['done "cli fallback"'])
    ))
    assert cli.main(["do", "--cwd", str(tmp_path), "build a tiny offline web tool and then test it"]) == 0
    cli_out = capsys.readouterr().out
    assert "switched to gemini:gemini-3.5-flash" in cli_out and "cli fallback" in cli_out
