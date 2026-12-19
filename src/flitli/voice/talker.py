"""The talker (#125, lanes.py): a live voice session that holds the
conversation and calls Flitli's tools.

Same interface as the sessions in voice/session.py (open, note, hear, close),
plus two text turns:

    say(text)        a user turn as text (typed, or a note that wants a line)
    results(pairs, images=())   the outputs of the tool calls it made, [(Call, str)],
                     and any webcam frame a call took (camera_frame, #129), sent once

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
from .gemini_live import GeminiLiveSession, drain, late_transcript, reply_text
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


def _jpeg(img: bytes) -> str:
    from ..llm.base import image_mime

    return image_mime(img)


class GeminiLiveTalker(GeminiLiveSession):
    """Gemini Live as the talker: its spoken reply as text (the audio transcript) and function calls."""

    camera = False  # offer camera_frame (the camera setting, #129)
    instructions = ""  # the person's standing instructions (#132)

    def setup(self) -> dict:
        from ..lanes import instruction, tools

        setup = super().setup()
        setup["systemInstruction"] = {"parts": [{"text": instruction(self.language, self.camera, self.instructions)}]}
        setup["tools"] = [{"functionDeclarations": tools(self.camera)}]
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
            reply.extend(reply_text(content))  # the transcript of its spoken reply (#157)
            if content.get("turnComplete"):
                break
        if text is None and not heard_text:  # spoken: its transcription can come after the turn (or call)
            heard_text, code, expired = await late_transcript(ws)
            self.expired = self.expired or expired
        said = text if text is not None else "".join(heard_text).strip()
        language = languages.normalize(code) or languages.normalize(self.language) or languages.guess(said)
        return Heard(said, language, "".join(reply).strip(), calls)

    async def hear(self, pcm: bytes, rate: int = RATE):
        ws = self._socket()
        if rate != RATE:
            pcm = resample(pcm, rate, RATE)
        self.expired = await drain(ws) or self.expired  # a late transcription of an earlier turn
        await ws.send(json.dumps({"realtimeInput": {"activityStart": {}}}))
        for i in range(0, len(pcm), GEMINI_CHUNK):
            audio = {"data": base64.b64encode(pcm[i:i + GEMINI_CHUNK]).decode(), "mimeType": f"audio/pcm;rate={RATE}"}
            await ws.send(json.dumps({"realtimeInput": {"audio": audio}}))
        await ws.send(json.dumps({"realtimeInput": {"activityEnd": {}}}))
        self.seconds += seconds(pcm, RATE)
        return await self._collect()

    async def say(self, text: str):
        ws = self._socket()
        self.expired = await drain(ws) or self.expired
        turn = {"turns": [{"role": "user", "parts": [{"text": text}]}], "turnComplete": True}
        await ws.send(json.dumps({"clientContent": turn}))
        return await self._collect(text)

    async def results(self, pairs, images=()):
        ws = self._socket()
        self.expired = await drain(ws) or self.expired
        if images:  # the webcam frame goes in first, so the model sees it when it answers the call
            parts = [{"inlineData": {"mimeType": _jpeg(img), "data": base64.b64encode(img).decode()}} for img in images]
            parts.append({"text": "[camera] the webcam picture the user asked you to look at"})
            await ws.send(json.dumps({"clientContent": {"turns": [{"role": "user", "parts": parts}], "turnComplete": False}}))
        responses = [{"id": c.id, "name": c.name, "response": {"result": out}} for c, out in pairs]
        await ws.send(json.dumps({"toolResponse": {"functionResponses": responses}}))
        return await self._collect("")


class OpenAIRealtimeTalker(OpenAIRealtimeSession):
    """OpenAI Realtime as the talker: text replies and function calls."""

    camera = False  # offer camera_frame (the camera setting, #129)
    instructions = ""  # the person's standing instructions (#132)

    def session(self) -> dict:
        from ..lanes import instruction, tools

        session = super().session()
        session["instructions"] = instruction(self.language, self.camera, self.instructions)
        session["tools"] = [{"type": "function", **t} for t in tools(self.camera)]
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

    async def results(self, pairs, images=()):
        ws = self._socket()
        for call, out in pairs:
            item = {"type": "function_call_output", "call_id": call.id, "output": out}
            await ws.send(json.dumps({"type": "conversation.item.create", "item": item}))
        if images:  # the webcam frame, after the call's output, before the answer
            content = [{"type": "input_image", "image_url": f"data:{_jpeg(img)};base64,{base64.b64encode(img).decode()}"}
                       for img in images]
            content.append({"type": "input_text", "text": "[camera] the webcam picture the user asked you to look at"})
            item = {"type": "message", "role": "user", "content": content}
            await ws.send(json.dumps({"type": "conversation.item.create", "item": item}))
        await ws.send(json.dumps({"type": "response.create"}))
        return await self._collect("")


PROTOCOL = (
    "\n\nAnswer every message with one JSON object and nothing else:\n"
    '{{"say": "<what to say aloud: one short sentence in the user\'s language, or empty>", '
    '"calls": [{{"name": "<tool>", "args": {{...}}}}]}}\n'
    "Use an empty list when no tool is needed. Tools you can call:\n{tools}"
)


def parse_reply(text: str) -> tuple[str, list]:
    """(what to say, tool calls) from the Sarvam talker's JSON answer; a reply
    that is not JSON is said as it is, with no calls."""
    from ..lanes import Call

    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return text.strip(), []
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return text.strip(), []
    if not isinstance(data, dict):
        return text.strip(), []
    calls = [Call.parse(c.get("name"), c.get("args") or {}, f"call-{i}")
             for i, c in enumerate(data.get("calls") or []) if isinstance(c, dict) and c.get("name")]
    return str(data.get("say") or "").strip(), calls


class SarvamTalker:
    """The Sarvam lane's talker (#126): Sarvam streaming speech-to-text, a
    small fast chat model holding the conversation with the same tools as
    the live talkers (as JSON, since any model can write it), and the reply
    spoken by Flitli's text-to-speech (Sarvam Bulbul). Works for all 22
    languages; set `on_partial` to show what is heard while it is spoken."""

    vendor = "sarvam"
    camera = False  # offer camera_frame; make_talker turns it on only for a model that reads pictures
    instructions = ""  # the person's standing instructions (#132)

    def __init__(self, model, stt, language: str = "", on_partial=None) -> None:
        self.model, self.stt, self.language = model, stt, language
        self.on_partial = on_partial or (lambda text: None)
        self.seconds, self.expired = 0.0, False
        self.history: list = []

    def _system(self):
        from ..lanes import instruction, tools
        from ..llm.base import Message

        return Message("system", instruction(self.language, self.camera, self.instructions)
                       + PROTOCOL.format(tools=json.dumps(tools(self.camera), ensure_ascii=False)))

    async def open(self, notes=()) -> None:
        self.history = [self._system()]
        for n in notes:
            await self.note(n)

    async def note(self, step: str) -> None:
        from ..llm.base import Message

        self.history.append(Message("user", _note(step)))

    async def _ask(self, said: str, language: str = ""):
        from ..llm.base import Message
        from .session import Heard

        if hasattr(self.model, "client"):
            self.model.client = None  # a connection belongs to one event loop
        answer = "".join([chunk async for chunk in self.model.stream(self.history, max_tokens=400)])
        self.history.append(Message("assistant", answer))
        reply, calls = parse_reply(answer)
        lang = language or languages.normalize(self.language) or languages.guess(said)
        return Heard(said, lang, reply, calls)

    async def say(self, text: str):
        from ..llm.base import Message

        self.history.append(Message("user", text))
        return await self._ask(text)

    async def hear(self, pcm: bytes, rate: int = RATE):
        from .session import Heard

        heard = await self.stt.stream(pcm, rate, on_partial=self.on_partial)
        self.seconds += seconds(pcm, rate)
        if not heard.text:  # nothing understood: nothing for the model
            return Heard("", heard.language or self.language, "")
        from ..llm.base import Message

        self.history.append(Message("user", heard.text))
        return await self._ask(heard.text, heard.language)

    async def results(self, pairs, images=()):
        from ..llm.base import Message

        out = [{"tool": c.name, "result": r} for c, r in pairs]
        self.history.append(Message("user", "[results] " + json.dumps(out, ensure_ascii=False), images=list(images)))
        try:
            return await self._ask("")
        finally:
            for m in self.history:  # a webcam frame is sent once (#129)
                m.images = []

    async def close(self) -> None:
        self.history = []


def lane_ready(cfg, lane: str) -> bool:
    """True when this talker can be used here: its keys are set."""
    from ..config import ConfigError

    if lane == "gemini-live":
        return bool(cfg.api_key("gemini"))
    if lane == "openai-live":
        return bool(cfg.api_key("openai"))
    if lane == "sarvam":
        if not cfg.api_key("sarvam"):
            return False
        try:
            cfg.model_spec()  # its talker is a chat model
            return True
        except ConfigError:
            return False
    return False


def pick_lane(cfg, language: str = "") -> str | None:
    """The talker for `language`: --talker when set, else the table in
    constants.py (TALKER_BY_LANGUAGE), falling back to another talker whose
    keys are set. A voice layer chosen by hand (openai-live) replaces Gemini
    Live as the live one. None when no talker can be used."""
    from .. import constants

    if cfg.talker:
        return cfg.talker if lane_ready(cfg, cfg.talker) else None
    live = cfg.voice_layer if cfg.voice_layer in ("gemini-live", "openai-live") else "gemini-live"
    other = "openai-live" if live == "gemini-live" else "gemini-live"
    code = languages.normalize(language)
    if not code:  # not known yet: the live talker (the fastest start), unless Sarvam was chosen by hand
        want = "sarvam" if cfg.voice_layer == "sarvam" else live
    else:
        want = constants.TALKER_BY_LANGUAGE.get(code, "sarvam")
        if want != "sarvam":
            want = live
    for lane in dict.fromkeys([want, live, other, "sarvam"] if want != "sarvam" else ["sarvam", live, other]):
        if lane_ready(cfg, lane):
            return lane
    return None


def make_talker(cfg, language: str = "", lane: str | None = None):
    """A new (unopened) talker for `lane` (default: the one for `language`)."""
    from ..config import ConfigError

    lane = lane or pick_lane(cfg, language)
    if lane is None:
        raise ConfigError("the talker needs GEMINI_API_KEY, OPENAI_API_KEY or SARVAM_API_KEY")
    language = language or cfg.language
    camera = bool(getattr(cfg, "camera", False))
    if lane == "gemini-live":
        talker = GeminiLiveTalker(cfg.api_key("gemini"), language=language)
    elif lane == "openai-live":
        talker = OpenAIRealtimeTalker(cfg.api_key("openai"), language=language)
    else:
        from ..camera import blind
        from ..llm import get_model
        from .sarvam_stream import SarvamStreamSTT

        spec = cfg.model_candidates("hi")[0]  # a short task: the vendor's fast model when it has one
        talker = SarvamTalker(get_model(spec, cfg), SarvamStreamSTT(cfg.api_key("sarvam"), language=language),
                              language=language)
        camera = camera and not blind(talker.model)
    talker.camera = camera
    talker.instructions = cfg.standing().text if hasattr(cfg, "standing") else ""
    return talker
