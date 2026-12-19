"""Gemini Live as the voice layer: it hears you and reads replies aloud.

It only translates between you and the brain (Claude, by default); it never
does the task. Two models over one WebSocket API:

    gemini-transcribe-live-1   speech -> text, many Indian languages
                               (not Tamil or Urdu at the time of writing)
    gemini-4-live              text -> speech, 24 kHz

With stay_connected, GeminiLiveSession keeps one session open for a whole
task (voice/session.py): it hears what the person says mid-task, is told
each step, and answers questions about the work in text.

Needs the `websockets` package (pip install -e ".[voice]")."""

from __future__ import annotations

import asyncio
import base64
import json
from dataclasses import dataclass

from .. import constants, languages
from .audio import RATE, resample, seconds, to_wav
from .stt import KEEPALIVE, STTError, Transcript

URL = "wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
STT_MODEL = constants.GEMINI_LIVE_STT_MODEL
TTS_MODEL = constants.GEMINI_LIVE_TTS_MODEL
SESSION_MODEL = constants.GEMINI_LIVE_SESSION_MODEL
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
    return connect(f"{URL}?key={key}", max_size=None, **KEEPALIVE)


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


# Google's reference: the input transcription "is sent independently of the other
# server messages and there is no guaranteed ordering", so it can come after the
# turn ended (turnComplete, or a toolCall). When none came, wait this long for it,
# and once a piece came, this long for more of it.
GRACE_S = 2.0
TAIL_S = 0.3


async def late_transcript(ws, wait_s: float | None = None, tail_s: float | None = None) -> tuple[list[str], str, bool]:
    """Read on after a turn ended without its input transcription: (pieces,
    language code, goAway seen). Other messages read here are the ended turn's."""
    wait_s = GRACE_S if wait_s is None else wait_s
    tail_s = TAIL_S if tail_s is None else tail_s
    loop = asyncio.get_running_loop()
    deadline = loop.time() + wait_s
    pieces, code, expired = [], "", False
    while True:
        left = deadline - loop.time()
        if left <= 0:
            break
        try:
            msg = json.loads(await asyncio.wait_for(ws.recv(), left))
        except Exception:  # nothing more came, or the socket closed: the next send says so
            break
        if "goAway" in msg:
            expired = True
            continue
        part = (msg.get("serverContent") or {}).get("inputTranscription") or {}
        if part.get("text"):
            pieces.append(part["text"])
            code = part.get("languageCode") or code
            deadline = min(deadline, loop.time() + tail_s)
    return pieces, code, expired


async def drain(ws, quiet_s: float = 0.02) -> bool:
    """Drop what is left of earlier turns (a transcription that came too late)
    before a new turn starts, so it is not read as the new one. True when a
    goAway was among them."""
    expired = False
    while True:
        try:
            msg = json.loads(await asyncio.wait_for(ws.recv(), quiet_s))
        except Exception:  # nothing waiting, or the socket closed: the next send says so
            return expired
        if "goAway" in msg:
            expired = True


def reply_text(content: dict) -> list[str]:
    """The words of the model's reply in one server message: its audio's
    transcript (outputTranscription), or text parts from a text model."""
    out = []
    said = (content.get("outputTranscription") or {}).get("text")
    if said:
        out.append(said)
    for p in (content.get("modelTurn") or {}).get("parts", []):
        if p.get("text") and not p.get("thought"):
            out.append(p["text"])
    return out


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


class GeminiLiveSession:
    """One Gemini Live session for a whole task (see voice/session.py).

    The speech is found on this computer, so the server's own speech
    detection is off: each thing said is sent between activityStart and
    activityEnd. The server sends its transcript and the model's text reply."""

    vendor = "gemini-live"

    def __init__(self, api_key: str | None, model: str = SESSION_MODEL, language: str = "", connect=None) -> None:
        self.api_key, self.model, self.language, self.connect = api_key, model, language, connect
        self.seconds = 0.0  # audio sent in this session
        self.expired = False  # the server said it will close the connection soon (goAway)
        self._cm = self._ws = None

    def setup(self) -> dict:
        from .session import instruction

        code = _code(self.language)
        return {
            "model": f"models/{self.model}",
            # native-audio Live models (gemini-4-live) answer in audio only (#157): the words
            # of the reply come from its transcript; the talker (talker.py) also keeps the audio (#168)
            "generationConfig": {"responseModalities": ["AUDIO"]},
            "systemInstruction": {"parts": [{"text": instruction(self.language)}]},
            "inputAudioTranscription": {"languageCodes": [code] if code else []},
            "outputAudioTranscription": {},
            "realtimeInputConfig": {"automaticActivityDetection": {"disabled": True}},
        }

    async def open(self, notes=()) -> None:
        if not self.api_key:
            raise STTError("no Gemini key (set GEMINI_API_KEY)")
        self._cm = (self.connect or _connect)(self.api_key)
        self._ws = await self._cm.__aenter__()
        await _open(self._ws, self.setup())
        for step in notes:
            await self.note(step)

    def _socket(self):
        if self._ws is None:
            raise STTError("the Gemini Live session is not open")
        return self._ws

    async def note(self, step: str) -> None:
        from .session import note_text

        turn = {"turns": [{"role": "user", "parts": [{"text": note_text(step)}]}], "turnComplete": False}
        await self._socket().send(json.dumps({"clientContent": turn}))

    async def hear(self, pcm: bytes, rate: int = RATE):
        from .session import Heard

        ws = self._socket()
        if rate != RATE:
            pcm = resample(pcm, rate, RATE)
        self.expired = await drain(ws) or self.expired
        await ws.send(json.dumps({"realtimeInput": {"activityStart": {}}}))
        for i in range(0, len(pcm), CHUNK):
            audio = {"data": base64.b64encode(pcm[i:i + CHUNK]).decode(), "mimeType": f"audio/pcm;rate={RATE}"}
            await ws.send(json.dumps({"realtimeInput": {"audio": audio}}))
        await ws.send(json.dumps({"realtimeInput": {"activityEnd": {}}}))
        self.seconds += seconds(pcm, RATE)
        text, reply, heard = [], [], ""
        while True:
            try:
                msg = json.loads(await asyncio.wait_for(ws.recv(), WAIT_S))
            except asyncio.TimeoutError:
                break
            if "goAway" in msg:
                self.expired = True
                continue
            content = msg.get("serverContent") or {}
            part = content.get("inputTranscription") or {}
            if part.get("text"):
                text.append(part["text"])
                heard = part.get("languageCode") or heard
            reply.extend(reply_text(content))
            if content.get("turnComplete"):
                break
        if not text:  # the transcription can come after the turn ended
            text, heard, expired = await late_transcript(ws)
            self.expired = self.expired or expired
        language = languages.normalize(heard) or languages.normalize(self.language)
        return Heard("".join(text).strip(), language, "".join(reply).strip())

    async def close(self) -> None:
        cm, self._cm, self._ws = self._cm, None, None
        if cm is not None:
            await cm.__aexit__(None, None, None)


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
