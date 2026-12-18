"""Speech-to-text. Specs:

    sarvam[:saaras:v4]        Sarvam AI: all 22 scheduled Indian languages,
                              English and mixed speech such as Hinglish
    openai:<model>            OpenAI /audio/transcriptions
    groq:<model>              Groq's OpenAI-style /audio/transcriptions
    gemini-live[:<model>]     Gemini Live (gemini-transcribe-live-1)
    openai-live[:<model>]     OpenAI Realtime transcription (gpt-4o-transcribe)
    fake:<text>               returns <text> (tests and demos)
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

import httpx

from .. import languages
from ..config import Config, ConfigError, split_spec
from ..llm.base import USER_AGENT, error_message
from .audio import RATE, seconds, to_wav

SARVAM_MODEL = "saaras:v4"
SARVAM_MODES = ("transcribe", "codemix", "translit", "verbatim", "translate")
# Speech in any language arrives as English text, which every model plans best in.
# The language heard is still reported, so the reply goes back in that language.
SARVAM_DEFAULT_MODE = "translate"
SARVAM_MAX_SECONDS = 30.0


class STTError(RuntimeError):
    pass


@dataclass
class Transcript:
    text: str
    language: str = ""  # ISO code of what was heard, when the service says


@dataclass
class SarvamSTT:
    api_key: str | None
    base_url: str
    model: str = SARVAM_MODEL
    language: str = ""
    mode: str = SARVAM_DEFAULT_MODE
    client: httpx.AsyncClient | None = None
    last_form: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.model = self.model or SARVAM_MODEL
        self.mode = (self.mode or SARVAM_DEFAULT_MODE).lower()
        if self.mode not in SARVAM_MODES:
            raise ConfigError(f"unknown Sarvam mode {self.mode!r}; use one of {', '.join(SARVAM_MODES)}")

    @property
    def name(self) -> str:
        return f"sarvam:{self.model}"

    async def transcribe(self, pcm: bytes, rate: int = RATE) -> Transcript:
        if not self.api_key:
            raise STTError("no Sarvam key (set SARVAM_API_KEY)")
        if seconds(pcm, rate) > SARVAM_MAX_SECONDS:
            raise STTError(f"Sarvam takes at most {SARVAM_MAX_SECONDS:.0f} seconds at a time; speak a shorter task")
        form = {"model": self.model, "mode": self.mode, "language_code": languages.to_sarvam(self.language)}
        self.last_form = form
        client = self.client or httpx.AsyncClient(headers={"user-agent": USER_AGENT})
        try:
            resp = await client.post(
                f"{self.base_url}/speech-to-text",
                headers={"api-subscription-key": self.api_key},
                data=form,
                files={"file": ("speech.wav", to_wav(pcm, rate), "audio/wav")},
                timeout=60.0,
            )
        finally:
            if self.client is None:
                await client.aclose()
        if resp.status_code >= 400:
            raise STTError(error_message(resp.status_code, resp.content))
        body = resp.json()
        heard = languages.from_sarvam(body.get("language_code")) or languages.normalize(self.language)
        return Transcript((body.get("transcript") or "").strip(), heard)


@dataclass
class OpenAISTT:
    """Any service with OpenAI's /audio/transcriptions endpoint."""

    vendor: str
    model: str
    api_key: str | None
    base_url: str
    language: str = ""
    client: httpx.AsyncClient | None = None

    @property
    def name(self) -> str:
        return f"{self.vendor}:{self.model}"

    async def transcribe(self, pcm: bytes, rate: int = RATE) -> Transcript:
        if not self.api_key:
            raise STTError(f"no {self.vendor} key for speech-to-text")
        form = {"model": self.model, "response_format": "json"}
        iso = languages.normalize(self.language)
        if iso:
            form["language"] = iso
        client = self.client or httpx.AsyncClient(headers={"user-agent": USER_AGENT})
        try:
            resp = await client.post(
                f"{self.base_url}/audio/transcriptions",
                headers={"authorization": f"Bearer {self.api_key}"},
                data=form,
                files={"file": ("speech.wav", to_wav(pcm, rate), "audio/wav")},
                timeout=60.0,
            )
        finally:
            if self.client is None:
                await client.aclose()
        if resp.status_code >= 400:
            raise STTError(error_message(resp.status_code, resp.content))
        return Transcript((resp.json().get("text") or "").strip(), iso)


@dataclass
class FakeSTT:
    text: str = ""
    language: str = ""

    @property
    def name(self) -> str:
        return "fake"

    async def transcribe(self, pcm: bytes, rate: int = RATE) -> Transcript:
        return Transcript(self.text, languages.normalize(self.language) or languages.guess(self.text))


def make_stt(spec: str, config: Config, client: httpx.AsyncClient | None = None):
    vendor, model = split_spec(spec)
    if vendor == "fake":
        return FakeSTT(model, config.language)
    if vendor == "sarvam":
        return SarvamSTT(
            config.api_key("sarvam"), config.base_url("sarvam"), model or SARVAM_MODEL,
            config.language, os.environ.get("FLITLI_SARVAM_MODE", ""), client,
        )
    if vendor == "gemini-live":
        from .gemini_live import STT_MODEL, GeminiLiveSTT

        return GeminiLiveSTT(config.api_key("gemini"), model or STT_MODEL, config.language)
    if vendor == "openai-live":
        from .openai_live import STT_MODEL as OPENAI_LIVE_MODEL, OpenAILiveSTT

        return OpenAILiveSTT(config.api_key("openai"), model or OPENAI_LIVE_MODEL, config.language)
    if vendor in ("openai", "groq"):
        if not model:
            raise ConfigError(f"{spec!r} needs a model, e.g. openai:gpt-4o-mini-transcribe")
        return OpenAISTT(vendor, model, config.api_key(vendor), config.base_url(vendor), config.language, client)
    raise ConfigError(f"unknown speech-to-text {spec!r}; use sarvam, gemini-live, openai-live, openai:<model>, groq:<model> or fake:<text>")
