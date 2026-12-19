"""OpenAI Realtime as the voice session that stays open for a whole task
(stay_connected, see voice/session.py), with the same interface as
gemini_live.GeminiLiveSession:

    open(notes)   connect, tell the model its job and the steps so far
    note(step)    tell it what the task is doing now (it does not reply)
    hear(pcm)     one thing the person said: its transcript, and the model's
                  short answer when it was a question ("OK" otherwise)
    close()

Like the other voice layers it never does the task. Speech is found on this
computer, so the server's turn detection is off and each thing said is
committed by hand. Hearing and speaking outside a session stay in
openai_live.py.

Needs the `websockets` package (pip install -e ".[voice]")."""

from __future__ import annotations

import asyncio
import base64
import json

from .. import constants, languages
from .audio import RATE, resample, seconds
from .openai_live import CHUNK, LIVE_RATE, STT_MODEL, URL, WAIT_S, _connect, can_speak, speak  # noqa: F401
from .stt import STTError

SESSION_MODEL = constants.OPENAI_REALTIME_SESSION_MODEL
TRANSCRIBED = "conversation.item.input_audio_transcription.completed"
NOT_TRANSCRIBED = "conversation.item.input_audio_transcription.failed"
TEXT_DELTAS = ("response.output_text.delta", "response.text.delta")


class OpenAIRealtimeSession:
    """One OpenAI Realtime session for a whole task."""

    vendor = "openai-live"

    def __init__(self, api_key: str | None, model: str = SESSION_MODEL, language: str = "",
                 transcribe_model: str = STT_MODEL, connect=None) -> None:
        self.api_key, self.model, self.language, self.connect = api_key, model, language, connect
        self.transcribe_model = transcribe_model
        self.seconds = 0.0  # audio sent in this session
        self.expired = False
        self._cm = self._ws = None

    def session(self) -> dict:
        from .session import instruction

        transcription = {"model": self.transcribe_model}
        code = languages.normalize(self.language)
        if code:
            transcription["language"] = code
        return {
            "type": "realtime",
            "output_modalities": ["text"],
            "instructions": instruction(self.language),
            "audio": {"input": {
                "format": {"type": "audio/pcm", "rate": LIVE_RATE},
                "transcription": transcription,
                "turn_detection": None,
            }},
        }

    async def open(self, notes=()) -> None:
        if not self.api_key:
            raise STTError("no OpenAI key (set OPENAI_API_KEY)")
        self._cm = (self.connect or _connect)(self.api_key, f"{URL}?model={self.model}")
        self._ws = await self._cm.__aenter__()
        await self._ws.send(json.dumps({"type": "session.update", "session": self.session()}))
        for step in notes:
            await self.note(step)

    def _socket(self):
        if self._ws is None:
            raise STTError("the OpenAI Realtime session is not open")
        return self._ws

    async def note(self, step: str) -> None:
        from .session import note_text

        item = {"type": "message", "role": "user", "content": [{"type": "input_text", "text": note_text(step)}]}
        await self._socket().send(json.dumps({"type": "conversation.item.create", "item": item}))

    async def hear(self, pcm: bytes, rate: int = RATE):
        from .session import Heard

        ws = self._socket()
        if rate != LIVE_RATE:
            pcm = resample(pcm, rate, LIVE_RATE)
        for i in range(0, len(pcm), CHUNK):
            chunk = base64.b64encode(pcm[i:i + CHUNK]).decode()
            await ws.send(json.dumps({"type": "input_audio_buffer.append", "audio": chunk}))
        await ws.send(json.dumps({"type": "input_audio_buffer.commit"}))
        await ws.send(json.dumps({"type": "response.create"}))
        self.seconds += seconds(pcm, LIVE_RATE)
        text, reply = None, []
        answered = False
        while text is None or not answered:  # the transcript may come before or after the reply
            try:
                event = json.loads(await asyncio.wait_for(ws.recv(), WAIT_S))
            except asyncio.TimeoutError:
                break
            kind = event.get("type", "")
            if kind == "error":
                raise STTError(f"OpenAI Realtime: {str(event.get('error'))[:200]}")
            if kind == TRANSCRIBED:
                text = event.get("transcript") or ""
            elif kind == NOT_TRANSCRIBED:
                text = ""
            elif kind in TEXT_DELTAS and event.get("delta"):
                reply.append(event["delta"])
            elif kind == "response.done":
                answered = True
        text = (text or "").strip()
        return Heard(text, languages.normalize(self.language) or languages.guess(text), "".join(reply).strip())

    async def close(self) -> None:
        cm, self._cm, self._ws = self._cm, None, None
        if cm is not None:
            await cm.__aexit__(None, None, None)
