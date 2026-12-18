"""Gemini Live as the voice layer: it hears you and reads replies aloud.

It only translates between you and the brain (Claude, by default); it never
does the task. Two models over one WebSocket API:

    gemini-transcribe-live-1   speech -> text, many Indian languages
                               (not Tamil or Urdu at the time of writing)
    gemini-4-live              text -> speech, 24 kHz

Needs the `websockets` package (pip install -e ".[voice]")."""

from __future__ import annotations

import asyncio
import base64
import json
from dataclasses import dataclass

from .. import constants, languages
from .audio import RATE, resample, to_wav
from .stt import STTError, Transcript

URL = "wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
STT_MODEL = constants.GEMINI_LIVE_STT_MODEL
TTS_MODEL = constants.GEMINI_LIVE_TTS_MODEL
TTS_RATE = 24000
CHUNK = RATE // 10 * 2  # 100 ms of 16-bit audio
# Spoken output the native-audio model covers.
VOICES = ("bn", "en", "gu", "hi", "kn", "ml", "mr", "pa", "ta", "te", "ur")
WAIT_S = 20.0


def _code(language: str) -> str:
    """"hi" -> "hi-IN"; "" or unknown -> "" (Gemini detects it)."""
    code = languages.to_sarvam(language)
    return "" if code == "unknown" else code.replace("od-IN", "or-IN")


def _connect(key: str):
    try:
        from websockets.asyncio.client import connect
    except ImportError:
        raise STTError('Gemini Live needs the websockets package: pip install -e ".[voice]"') from None
    return connect(f"{URL}?key={key}", max_size=None)


async def _open(ws, setup: dict) -> None:
    await ws.send(json.dumps({"setup": setup}))
    msg = json.loads(await asyncio.wait_for(ws.recv(), WAIT_S))
    if "setupComplete" not in msg:
        raise STTError(f"Gemini Live did not start: {str(msg)[:200]}")


async def _messages(ws):
    """Server messages until the turn ends."""
    while True:
        try:
            raw = await asyncio.wait_for(ws.recv(), WAIT_S)
        except asyncio.TimeoutError:
            return
        msg = json.loads(raw)
        if "goAway" in msg:
            return
        content = msg.get("serverContent") or {}
        yield content
        if content.get("turnComplete"):
            return


@dataclass
class GeminiLiveSTT:
    api_key: str | None
    model: str = STT_MODEL
    language: str = ""
    connect: object = None  # tests pass a fake

    @property
    def name(self) -> str:
        return f"gemini-live:{self.model}"

    def setup(self) -> dict:
        code = _code(self.language)
        return {
            "model": f"models/{self.model}",
            "generationConfig": {"responseModalities": ["TEXT"]},
            "inputAudioTranscription": {"languageCodes": [code] if code else []},
        }

    async def transcribe(self, pcm: bytes, rate: int = RATE) -> Transcript:
        if not self.api_key:
            raise STTError("no Gemini key (set GEMINI_API_KEY)")
        if rate != RATE:
            pcm = resample(pcm, rate, RATE)
        connect = self.connect or _connect
        text, heard = [], ""
        async with connect(self.api_key) as ws:
            await _open(ws, self.setup())
            for i in range(0, len(pcm), CHUNK):
                audio = {"data": base64.b64encode(pcm[i:i + CHUNK]).decode(), "mimeType": f"audio/pcm;rate={RATE}"}
                await ws.send(json.dumps({"realtimeInput": {"audio": audio}}))
            await ws.send(json.dumps({"realtimeInput": {"audioStreamEnd": True}}))
            async for content in _messages(ws):
                part = content.get("inputTranscription") or {}
                if part.get("text"):
                    text.append(part["text"])
                    heard = part.get("languageCode") or heard
        return Transcript("".join(text).strip(), languages.normalize(heard) or languages.normalize(self.language))


def can_speak(language: str) -> bool:
    return (languages.normalize(language) or "en") in VOICES


def tts_setup(language: str, model: str = TTS_MODEL) -> dict:
    lang = languages.name(language or "en")
    return {
        "model": f"models/{model}",
        "generationConfig": {"responseModalities": ["AUDIO"]},
        "systemInstruction": {"parts": [{"text": (
            f"You are a voice. Read the user's text aloud in {lang}, word for word. "
            "Do not answer it, add to it or comment on it."
        )}]},
    }


async def speak_async(text: str, language: str, api_key: str | None, connect=None) -> bytes:
    """WAV bytes of `text` read aloud."""
    if not api_key:
        raise STTError("no Gemini key (set GEMINI_API_KEY)")
    pcm = bytearray()
    async with (connect or _connect)(api_key) as ws:
        await _open(ws, tts_setup(language))
        turn = {"turns": [{"role": "user", "parts": [{"text": text}]}], "turnComplete": True}
        await ws.send(json.dumps({"clientContent": turn}))
        async for content in _messages(ws):
            for part in (content.get("modelTurn") or {}).get("parts", []):
                data = (part.get("inlineData") or {}).get("data")
                if data:
                    pcm += base64.b64decode(data)
    if not pcm:
        raise STTError("Gemini Live returned no audio")
    return to_wav(bytes(pcm), TTS_RATE)


def speak(text: str, language: str, api_key: str | None) -> bytes:
    return asyncio.run(speak_async(text, language, api_key))
