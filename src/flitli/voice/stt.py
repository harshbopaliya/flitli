"""Speech-to-text. Specs:

    sarvam[:saaras:v4]        Sarvam AI: all 22 scheduled Indian languages,
                              English and mixed speech such as Hinglish
    openai:<model>            OpenAI /audio/transcriptions
    groq:<model>              Groq's OpenAI-style /audio/transcriptions
    local:<model>             Loopback-only /v1/audio/transcriptions
    gemini-live[:<model>]     Gemini Live (gemini-transcribe-live-1)
    openai-live[:<model>]     OpenAI Realtime transcription (gpt-4o-transcribe)
    fake:<text>               returns <text> (tests and demos)
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

import httpx

from .. import languages
from ..config import Config, ConfigError, split_spec
from ..constants import SARVAM_STT_MODE, SARVAM_STT_MODEL, SARVAM_STT_MODES
from ..llm import warm
from ..llm.base import USER_AGENT, error_message
from . import usage
from .audio import RATE, seconds, to_wav

SARVAM_MAX_SECONDS = 30.0
KEYTERMS_MAX, KEYTERM_CHARS = 50, 64  # Sarvam's limits for keyterms (saaras:v4 only)


def keyterms() -> list[str]:
    """Words speech-to-text should listen for (#201): your own names and places
    (flitli words) first, then the names of the apps people open by voice that
    this computer has. Sent to Sarvam's saaras:v4 as keyterms, which biases it
    toward them; FLITLI_STT_HINTS=0 turns it off."""
    if os.environ.get("FLITLI_STT_HINTS", "").strip().lower() in ("0", "false", "no", "off"):
        return []
    terms: list[str] = []
    try:
        from ..hands.names import load_words

        terms += load_words()
    except Exception:
        pass
    try:
        from ..screen import open_app

        index = open_app._index  # built in the background at start; none yet means no app names
        if index is not None:
            terms += [app.display_name for app in index.apps if app.name in open_app.ALIASES or app.name == "notepad"]
    except Exception:
        pass
    out: list[str] = []
    for term in terms:
        term = " ".join(str(term).split())[:KEYTERM_CHARS]
        if term and term.casefold() not in {t.casefold() for t in out}:
            out.append(term)
    return out[:KEYTERMS_MAX]


# Live websockets (#163): keep pinging, so a quiet connection stays open through
# routers and phone hotspots, but never close it because an answer to a ping was
# slow. A connection that is really gone shows when flitli sends or waits for a reply.
KEEPALIVE = {"ping_interval": 20, "ping_timeout": None}


class STTError(RuntimeError):
    pass


def local_input(config):
    return split_spec(getattr(config, "stt", "") or "")[0] == "local"


@dataclass
class Transcript:
    text: str
    language: str = ""  # ISO code of what was heard, when the service says


@dataclass
class SarvamSTT:
    api_key: str | None
    base_url: str
    model: str = SARVAM_STT_MODEL
    language: str = ""
    mode: str = SARVAM_STT_MODE
    client: httpx.AsyncClient | None = None
    last_form: dict = field(default_factory=dict)
    hints: bool = True  # send keyterms (#201); turned off for good if Sarvam refuses them

    def __post_init__(self) -> None:
        self.model = self.model or SARVAM_STT_MODEL
        self.mode = (self.mode or SARVAM_STT_MODE).lower()
        if self.mode not in SARVAM_STT_MODES:
            raise ConfigError(f"unknown Sarvam mode {self.mode!r}; use one of {', '.join(SARVAM_STT_MODES)}")

    @property
    def name(self) -> str:
        return f"sarvam:{self.model}"

    async def transcribe(self, pcm: bytes, rate: int = RATE) -> Transcript:
        if not self.api_key:
            raise STTError("no Sarvam key (set SARVAM_API_KEY)")
        if seconds(pcm, rate) > SARVAM_MAX_SECONDS:
            raise STTError(f"Sarvam takes at most {SARVAM_MAX_SECONDS:.0f} seconds at a time; speak a shorter task")
        form = {"model": self.model, "mode": self.mode, "language_code": languages.to_sarvam(self.language)}
        terms = keyterms() if self.hints and self.model.startswith("saaras:v4") else []
        if terms:
            form["keyterms"] = json.dumps(terms, ensure_ascii=False)  # one field holding a JSON array
        self.last_form = form
        pooled = self.client is None and warm.active()  # flitli live: the connection kept open between turns
        client = self.client or (None if pooled else httpx.AsyncClient(headers={"user-agent": USER_AGENT}))
        wav = to_wav(pcm, rate)

        async def post(data: dict) -> httpx.Response:
            send = warm.request if pooled else client.request
            return await send(
                "POST", f"{self.base_url}/speech-to-text",
                headers={"api-subscription-key": self.api_key},
                data=data,
                files={"file": ("speech.wav", wav, "audio/wav")},
                timeout=60.0,
            )

        try:
            resp = await post(form)
            if terms and resp.status_code in (400, 422):  # refused with keyterms: once more without, and stop sending them
                retry = {k: v for k, v in form.items() if k != "keyterms"}
                again = await post(retry)
                if again.status_code < 400:
                    self.hints, self.last_form = False, retry
                resp = again
        finally:
            if client is not None and self.client is None:
                await client.aclose()
        if resp.status_code >= 400:
            raise STTError(error_message(resp.status_code, resp.content))
        usage.add_stt_seconds(seconds(pcm, rate), "sarvam")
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
        local = self.vendor == "local"
        if not local and not self.api_key:
            raise STTError(f"no {self.vendor} key for speech-to-text")
        form = {"model": self.model, "response_format": "json"}
        iso = languages.normalize(self.language)
        if iso:
            form["language"] = iso
        terms = keyterms()
        if terms:  # the same words as Sarvam's keyterms, as the prompt these services take for spelling (#203)
            form["prompt"] = ", ".join(terms) + "."
        pooled = self.client is None and not local and warm.active()
        client = self.client or (None if pooled else httpx.AsyncClient(headers={"user-agent": USER_AGENT}, trust_env=not local))
        try:
            resp = await (warm.request if pooled else client.request)(
                "POST", f"{self.base_url}/audio/transcriptions",
                headers={} if local else {"authorization": f"Bearer {self.api_key}"},
                follow_redirects=False,
                data=form,
                files={"file": ("speech.wav", to_wav(pcm, rate), "audio/wav")},
                timeout=60.0,
            )
        finally:
            if client is not None and self.client is None:
                await client.aclose()
        if not resp.is_success:
            raise STTError(error_message(resp.status_code, resp.content))
        usage.add_stt_seconds(seconds(pcm, rate), self.vendor)
        body = resp.json()
        detected = body.get("language")
        if not iso and isinstance(detected, str):
            try:
                iso = languages.normalize(detected)
            except languages.LanguageError:
                pass
        return Transcript((body.get("text") or "").strip(), iso)


@dataclass
class FakeSTT:
    text: str = ""
    language: str = ""

    @property
    def name(self) -> str:
        return "fake"

    async def transcribe(self, pcm: bytes, rate: int = RATE) -> Transcript:
        usage.add_stt_seconds(seconds(pcm, rate), "fake")
        return Transcript(self.text, languages.normalize(self.language) or languages.guess(self.text))


def make_stt(spec: str, config: Config, client: httpx.AsyncClient | None = None):
    vendor, model = split_spec(spec)
    if vendor == "fake":
        return FakeSTT(model, config.language)
    if vendor == "sarvam":
        mode = os.environ.get("FLITLI_SARVAM_MODE", "")
        if config.translate == "no" and mode.strip().lower() in ("", "translate"):
            mode = "transcribe"  # you speak English: written down as said, no translate step
        return SarvamSTT(
            config.api_key("sarvam"), config.base_url("sarvam"), model or SARVAM_STT_MODEL,
            config.language, mode, client,
        )
    if vendor == "gemini-live":
        from .gemini_live import STT_MODEL, GeminiLiveSTT

        return GeminiLiveSTT(config.api_key("gemini"), model or STT_MODEL, config.language)
    if vendor == "openai-live":
        from .openai_live import STT_MODEL as OPENAI_LIVE_MODEL, OpenAILiveSTT

        return OpenAILiveSTT(config.api_key("openai"), model or OPENAI_LIVE_MODEL, config.language)
    if vendor == "local":
        raw = os.getenv("FLITLI_LOCAL_STT_PORT", "8767")
        if not raw.isascii() or not raw.isdecimal() or len(raw) > 5 or not 1 <= int(raw) <= 65535:
            raise ConfigError("FLITLI_LOCAL_STT_PORT must be a port number between 1 and 65535")
        return OpenAISTT("local", model or "whisper-1", None, f"http://127.0.0.1:{int(raw)}/v1",
                         config.language, client)
    if vendor in ("openai", "groq"):
        if not model:
            raise ConfigError(f"{spec!r} needs a model, e.g. openai:gpt-4o-mini-transcribe")
        return OpenAISTT(vendor, model, config.api_key(vendor), config.base_url(vendor), config.language, client)
    raise ConfigError(f"unknown speech-to-text {spec!r}; use sarvam, gemini-live, openai-live, local:<model>, openai:<model>, groq:<model> or fake:<text>")
