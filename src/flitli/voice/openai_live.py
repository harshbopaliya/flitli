"""OpenAI Realtime as the voice layer: it hears you and reads replies aloud.

Like Sarvam and Gemini Live, it only translates between you and the brain;
it never does the task. One WebSocket API, two uses:

    gpt-4o-transcribe   speech -> text (a transcription session)
    gpt-realtime        text -> speech, 24 kHz

Needs the `websockets` package (pip install -e ".[voice]")."""

from __future__ import annotations

import asyncio
import base64
import json
from dataclasses import dataclass

from .. import constants, languages
from .audio import RATE, resample, to_wav
from .stt import KEEPALIVE, STTError, Transcript

URL = "wss://api.openai.com/v1/realtime"
STT_MODEL = constants.OPENAI_LIVE_STT_MODEL
TTS_MODEL = constants.OPENAI_LIVE_TTS_MODEL
VOICE = "marin"
LIVE_RATE = 24000  # the Realtime API's PCM rate, both ways
CHUNK = LIVE_RATE // 10 * 2  # 100 ms of 16-bit audio
# Spoken output we offer through this layer (same set as Gemini Live).
VOICES = ("bn", "en", "gu", "hi", "kn", "ml", "mr", "pa", "ta", "te", "ur")
WAIT_S = 20.0


def _connect(key: str, url: str):
    try:
        from websockets.asyncio.client import connect
    except ImportError:
        raise STTError('OpenAI live needs the websockets package: pip install -e ".[voice]"') from None
    return connect(url, additional_headers={"Authorization": f"Bearer {key}"}, max_size=None, **KEEPALIVE)


async def _events(ws, done: str):
    """Server events until `done` (or an error, or silence)."""
    while True:
        try:
            raw = await asyncio.wait_for(ws.recv(), WAIT_S)
        except asyncio.TimeoutError:
            return
        event = json.loads(raw)
        kind = event.get("type", "")
        if kind == "error":
            raise STTError(f"OpenAI live: {str(event.get('error'))[:200]}")
        yield event
        if kind == done:
            return


@dataclass
class OpenAILiveSTT:
    api_key: str | None
    model: str = STT_MODEL
    language: str = ""
    connect: object = None  # tests pass a fake

    @property
    def name(self) -> str:
        return f"openai-live:{self.model}"

    def session(self) -> dict:
        transcription = {"model": self.model}
        code = languages.normalize(self.language)
        if code:
            transcription["language"] = code
        return {
            "type": "transcription",
            "audio": {"input": {
                "format": {"type": "audio/pcm", "rate": LIVE_RATE},
                "transcription": transcription,
                "turn_detection": None,
            }},
        }

    async def transcribe(self, pcm: bytes, rate: int = RATE) -> Transcript:
        if not self.api_key:
            raise STTError("no OpenAI key (set OPENAI_API_KEY)")
        if rate != LIVE_RATE:
            pcm = resample(pcm, rate, LIVE_RATE)
        connect = self.connect or _connect
        text = ""
        async with connect(self.api_key, f"{URL}?intent=transcription") as ws:
            await ws.send(json.dumps({"type": "session.update", "session": self.session()}))
            for i in range(0, len(pcm), CHUNK):
                await ws.send(json.dumps({"type": "input_audio_buffer.append", "audio": base64.b64encode(pcm[i:i + CHUNK]).decode()}))
            await ws.send(json.dumps({"type": "input_audio_buffer.commit"}))
            async for event in _events(ws, "conversation.item.input_audio_transcription.completed"):
                if event.get("type") == "conversation.item.input_audio_transcription.completed":
                    text = event.get("transcript") or ""
        return Transcript(text.strip(), languages.normalize(self.language) or languages.guess(text))


def can_speak(language: str) -> bool:
    return (languages.normalize(language) or "en") in VOICES


def tts_session(language: str) -> dict:
    lang = languages.name(language or "en")
    return {
        "type": "realtime",
        "output_modalities": ["audio"],
        "audio": {"output": {"format": {"type": "audio/pcm", "rate": LIVE_RATE}, "voice": VOICE}},
        "instructions": (
            f"You are a voice. Read the user's text aloud in {lang}, word for word. "
            "Do not answer it, add to it or comment on it."
        ),
    }


async def speak_async(text: str, language: str, api_key: str | None, connect=None, model: str = TTS_MODEL) -> bytes:
    """WAV bytes of `text` read aloud."""
    if not api_key:
        raise STTError("no OpenAI key (set OPENAI_API_KEY)")
    pcm = bytearray()
    async with (connect or _connect)(api_key, f"{URL}?model={model}") as ws:
        await ws.send(json.dumps({"type": "session.update", "session": tts_session(language)}))
        item = {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}
        await ws.send(json.dumps({"type": "conversation.item.create", "item": item}))
        await ws.send(json.dumps({"type": "response.create"}))
        async for event in _events(ws, "response.done"):
            if event.get("type") in ("response.output_audio.delta", "response.audio.delta") and event.get("delta"):
                pcm += base64.b64decode(event["delta"])
    if not pcm:
        raise STTError("OpenAI live returned no audio")
    return to_wav(bytes(pcm), LIVE_RATE)


def speak(text: str, language: str, api_key: str | None) -> bytes:
    return asyncio.run(speak_async(text, language, api_key))
