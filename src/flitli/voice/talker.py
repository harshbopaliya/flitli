"""The talker (#125, lanes.py): a live voice session that holds the
conversation and calls Flitli's tools.

Same interface as the sessions in voice/session.py (open, note, hear, close),
plus two text turns:

    say(text)        a user turn as text (typed, or a note that wants a line)
    results(pairs)   the outputs of the tool calls it made, [(Call, str)]

hear(), say() and results() return a voice.session.Heard whose `reply` is the
talker's spoken line and `calls` its tool calls (lanes.Call). Gemini Live and
OpenAI Realtime both take function declarations over the same WebSocket the
session already uses. Speech is found on this computer, so turn detection
stays off, as in the session.

Needs the `websockets` package (pip install -e ".[voice]")."""

from __future__ import annotations

import asyncio
import base64
import json

from .. import languages
from .audio import RATE, resample, seconds
from .gemini_live import CHUNK as GEMINI_CHUNK
from .gemini_live import WAIT_S as GEMINI_WAIT_S
from .gemini_live import GeminiLiveSession
from .openai_live import CHUNK as OPENAI_CHUNK
from .openai_live import LIVE_RATE
from .openai_live import WAIT_S as OPENAI_WAIT_S
from .openai_realtime import NOT_TRANSCRIBED, TEXT_DELTAS, TRANSCRIBED, OpenAIRealtimeSession
from .stt import STTError


def _note(text: str) -> str:
    """Lanes' notes already say what they are ([progress], [done]); a bare step is a [step]."""
    from .session import note_text

    text = " ".join((text or "").split())
    return text if text.startswith("[") else note_text(text)


class GeminiLiveTalker(GeminiLiveSession):
    """Gemini Live as the talker: text replies and function calls."""

    def setup(self) -> dict:
        from ..lanes import instruction, tools

        setup = super().setup()
        setup["systemInstruction"] = {"parts": [{"text": instruction(self.language)}]}
        setup["tools"] = [{"functionDeclarations": tools()}]
        return setup

    async def note(self, step: str) -> None:
        turn = {"turns": [{"role": "user", "parts": [{"text": _note(step)}]}], "turnComplete": False}
        await self._socket().send(json.dumps({"clientContent": turn}))

    async def _collect(self, text: str | None = None):
        """Read until the turn ends or the model calls tools (it then waits for their results)."""
        from ..lanes import Call
        from .session import Heard

        ws = self._socket()
        heard_text, reply, calls, code = [], [], [], ""
        while True:
            try:
                msg = json.loads(await asyncio.wait_for(ws.recv(), GEMINI_WAIT_S))
            except asyncio.TimeoutError:
                break
            if "goAway" in msg:
                self.expired = True
                continue
            if "toolCall" in msg:
                for fc in msg["toolCall"].get("functionCalls", []):
                    calls.append(Call.parse(fc.get("name"), fc.get("args") or {}, fc.get("id", "")))
                break
            content = msg.get("serverContent") or {}
            part = content.get("inputTranscription") or {}
            if part.get("text"):
                heard_text.append(part["text"])
                code = part.get("languageCode") or code
            for p in (content.get("modelTurn") or {}).get("parts", []):
                if p.get("text"):
                    reply.append(p["text"])
            if content.get("turnComplete"):
                break
        said = text if text is not None else "".join(heard_text).strip()
        language = languages.normalize(code) or languages.normalize(self.language) or languages.guess(said)
        return Heard(said, language, "".join(reply).strip(), calls)

    async def hear(self, pcm: bytes, rate: int = RATE):
        ws = self._socket()
        if rate != RATE:
            pcm = resample(pcm, rate, RATE)
        await ws.send(json.dumps({"realtimeInput": {"activityStart": {}}}))
        for i in range(0, len(pcm), GEMINI_CHUNK):
            audio = {"data": base64.b64encode(pcm[i:i + GEMINI_CHUNK]).decode(), "mimeType": f"audio/pcm;rate={RATE}"}
            await ws.send(json.dumps({"realtimeInput": {"audio": audio}}))
        await ws.send(json.dumps({"realtimeInput": {"activityEnd": {}}}))
        self.seconds += seconds(pcm, RATE)
        return await self._collect()

    async def say(self, text: str):
        turn = {"turns": [{"role": "user", "parts": [{"text": text}]}], "turnComplete": True}
        await self._socket().send(json.dumps({"clientContent": turn}))
        return await self._collect(text)

    async def results(self, pairs):
        responses = [{"id": c.id, "name": c.name, "response": {"result": out}} for c, out in pairs]
        await self._socket().send(json.dumps({"toolResponse": {"functionResponses": responses}}))
        return await self._collect("")


class OpenAIRealtimeTalker(OpenAIRealtimeSession):
    """OpenAI Realtime as the talker: text replies and function calls."""

    def session(self) -> dict:
        from ..lanes import instruction, tools

        session = super().session()
        session["instructions"] = instruction(self.language)
        session["tools"] = [{"type": "function", **t} for t in tools()]
        session["tool_choice"] = "auto"
        return session

    async def note(self, step: str) -> None:
        item = {"type": "message", "role": "user", "content": [{"type": "input_text", "text": _note(step)}]}
        await self._socket().send(json.dumps({"type": "conversation.item.create", "item": item}))

    async def _collect(self, text: str | None = None):
        """Read one response: the transcript (for speech), the reply and the tool calls."""
        from ..lanes import Call
        from .session import Heard

        ws = self._socket()
        transcript, reply, calls, seen = text, [], [], set()
        answered = False
        while transcript is None or not answered:  # the transcript may come before or after the reply
            try:
                event = json.loads(await asyncio.wait_for(ws.recv(), OPENAI_WAIT_S))
            except asyncio.TimeoutError:
                break
            kind = event.get("type", "")
            if kind == "error":
                raise STTError(f"OpenAI Realtime: {str(event.get('error'))[:200]}")
            if kind == TRANSCRIBED:
                transcript = event.get("transcript") or ""
            elif kind == NOT_TRANSCRIBED:
                transcript = ""
            elif kind in TEXT_DELTAS and event.get("delta"):
                reply.append(event["delta"])
            elif kind == "response.function_call_arguments.done":
                cid = event.get("call_id", "")
                if cid not in seen:
                    seen.add(cid)
                    calls.append(Call.parse(event.get("name"), event.get("arguments"), cid))
            elif kind == "response.output_item.done" and (event.get("item") or {}).get("type") == "function_call":
                item = event["item"]
                cid = item.get("call_id", "")
                if cid not in seen:
                    seen.add(cid)
                    calls.append(Call.parse(item.get("name"), item.get("arguments"), cid))
            elif kind == "response.done":
                answered = True
        said = (transcript or "").strip()
        language = languages.normalize(self.language) or languages.guess(said)
        return Heard(said, language, "".join(reply).strip(), calls)

    async def hear(self, pcm: bytes, rate: int = RATE):
        ws = self._socket()
        if rate != LIVE_RATE:
            pcm = resample(pcm, rate, LIVE_RATE)
        for i in range(0, len(pcm), OPENAI_CHUNK):
            chunk = base64.b64encode(pcm[i:i + OPENAI_CHUNK]).decode()
            await ws.send(json.dumps({"type": "input_audio_buffer.append", "audio": chunk}))
        await ws.send(json.dumps({"type": "input_audio_buffer.commit"}))
        await ws.send(json.dumps({"type": "response.create"}))
        self.seconds += seconds(pcm, LIVE_RATE)
        return await self._collect()

    async def say(self, text: str):
        await self.note(text) if text.startswith("[") else await self._user(text)
        await self._socket().send(json.dumps({"type": "response.create"}))
        return await self._collect(text)

    async def _user(self, text: str) -> None:
        item = {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}
        await self._socket().send(json.dumps({"type": "conversation.item.create", "item": item}))

    async def results(self, pairs):
        ws = self._socket()
        for call, out in pairs:
            item = {"type": "function_call_output", "call_id": call.id, "output": out}
            await ws.send(json.dumps({"type": "conversation.item.create", "item": item}))
        await ws.send(json.dumps({"type": "response.create"}))
        return await self._collect("")


def make_talker(cfg, language: str = ""):
    """A new (unopened) talker with the configured live voice layer."""
    layer = cfg.session_layer()
    if layer == "gemini-live":
        return GeminiLiveTalker(cfg.api_key("gemini"), language=language or cfg.language)
    return OpenAIRealtimeTalker(cfg.api_key("openai"), language=language or cfg.language)
