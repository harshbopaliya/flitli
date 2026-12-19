"""Spoken replies with Sarvam AI text-to-speech (Bulbul).

Sarvam's voices cover 11 languages: Bengali, English, Gujarati, Hindi,
Kannada, Malayalam, Marathi, Odia, Punjabi, Tamil and Telugu. For other
languages `can_speak` is False and Flitli only prints the reply."""

from __future__ import annotations

import base64
import os
import subprocess
import sys
import tempfile

import httpx

from .. import languages
from ..constants import SARVAM_TTS_MODEL
from ..llm.base import USER_AGENT, error_message
from . import usage

VOICES = ("bn", "en", "gu", "hi", "kn", "ml", "mr", "or", "pa", "ta", "te")
MAX_CHARS = 2500


class TTSError(RuntimeError):
    pass


def can_speak(language: str) -> bool:
    return (languages.normalize(language) or "en") in VOICES


def request(text: str, language: str) -> dict:
    body = {
        "text": text[:MAX_CHARS],
        "language_code": languages.to_sarvam(language or "en"),
        "model": os.environ.get("FLITLI_SARVAM_TTS_MODEL", SARVAM_TTS_MODEL),
        "output_audio_codec": "wav",
    }
    if os.environ.get("FLITLI_SARVAM_SPEAKER"):
        body["speaker"] = os.environ["FLITLI_SARVAM_SPEAKER"]
    return body


def synthesize(text: str, language: str, api_key: str | None, base_url: str, client: httpx.Client | None = None) -> bytes:
    """WAV bytes of `text` read aloud in `language`."""
    if not api_key:
        raise TTSError("no Sarvam key (set SARVAM_API_KEY)")
    if not can_speak(language):
        raise TTSError(f"Sarvam has no voice for {languages.name(language)}")
    own = client is None
    client = client or httpx.Client(headers={"user-agent": USER_AGENT}, timeout=60.0)
    try:
        resp = client.post(
            f"{base_url}/text-to-speech",
            headers={"api-subscription-key": api_key, "content-type": "application/json"},
            json=request(text, language),
        )
    finally:
        if own:
            client.close()
    if resp.status_code >= 400:
        raise TTSError(error_message(resp.status_code, resp.content))
    audios = resp.json().get("audios") or []
    if not audios:
        raise TTSError("Sarvam sent no audio")
    return base64.b64decode(audios[0])


def can_say(language: str, config) -> bool:
    """Whether the chosen voice layer can speak `language`."""
    if config.voice() == "gemini-live":
        from . import gemini_live

        return gemini_live.can_speak(language)
    if config.voice() == "openai-live":
        from . import openai_live

        return openai_live.can_speak(language)
    return can_speak(language)


def say(text: str, language: str, config) -> None:
    """Speak `text` with the chosen voice layer (Sarvam, Gemini Live or OpenAI live)."""
    if config.voice() == "gemini-live":
        from . import gemini_live

        usage.add_tts_chars(len(text), "gemini-live")
        play(gemini_live.speak(text, language, config.api_key("gemini")))
    elif config.voice() == "openai-live":
        from . import openai_live

        usage.add_tts_chars(len(text), "openai-live")
        play(openai_live.speak(text, language, config.api_key("openai")))
    else:
        usage.add_tts_chars(len(text[:MAX_CHARS]), "sarvam")
        play(synthesize(text, language, config.api_key("sarvam"), config.base_url("sarvam")))


def play(wav: bytes) -> None:
    """Play WAV bytes with the computer's own player and wait for the end."""
    if sys.platform == "win32":
        import winsound

        winsound.PlaySound(wav, winsound.SND_MEMORY)
        return
    fd, path = tempfile.mkstemp(suffix=".wav")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(wav)
        player = ["afplay", path] if sys.platform == "darwin" else ["aplay", "-q", path]
        subprocess.run(player, check=False, timeout=180)
    finally:
        os.unlink(path)
