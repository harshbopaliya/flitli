"""The talker (#125, lanes.py): a live voice session that holds the
conversation and calls Flitli's tools.

Same interface as the sessions in voice/session.py (open, note, hear, close),
plus two text turns:

    say(text)        a user turn as text (typed, or a note that wants a line)
    results(pairs, images=())   the outputs of the tool calls it made, [(Call, str)],
                     and any webcam frame a call took (camera_frame, #129), sent once

hear(), say() and results() return a voice.session.Heard whose `reply` is the
talker's spoken line, `calls` its tool calls (lanes.Call) and, for the live
talkers, `audio` its own spoken reply (reply_audio.ReplyAudio, #168): played
as it streams in instead of reading `reply` out with a second call. Gemini Live and
OpenAI Realtime both take function declarations over the same WebSocket the
session already uses. Speech is found on this computer, so turn detection
stays off, as in the session.

Needs the `websockets` package (pip install -e ".[voice]")."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import re
import time

from .. import languages
from .audio import RATE, resample, seconds
from .gemini_live import CHUNK as GEMINI_CHUNK
from .gemini_live import WAIT_S as GEMINI_WAIT_S
from .gemini_live import GeminiLiveSession, drain, late_transcript, reply_text
from .openai_live import CHUNK as OPENAI_CHUNK
from .openai_live import LIVE_RATE, VOICE
from .openai_live import WAIT_S as OPENAI_WAIT_S
from .openai_realtime import NOT_TRANSCRIBED, TEXT_DELTAS, TRANSCRIBED, OpenAIRealtimeSession
from .reply_audio import ReplyAudio, Revoiced, rate_of
from .stt import STTError
from .turn_language import answered_in, turn_language

# OpenAI Realtime's spoken reply and its transcript (GA names first, then the beta's)
AUDIO_DELTAS = ("response.output_audio.delta", "response.audio.delta")
AUDIO_TRANSCRIPT_DELTAS = ("response.output_audio_transcript.delta", "response.audio_transcript.delta")

REST_S = 1.5  # Gemini Live calls a tool while it is still talking: at most this long for the rest of its line
REST_GAP_S = 0.35  # and no longer than this with nothing new
SENTENCE_ENDS = (".", "!", "?", "।", "॥", "؟", "۔")


def _note(text: str) -> str:
    """Lanes' notes already say what they are ([progress], [done]); a bare step is a [step]."""
    from .session import note_text

    text = " ".join((text or "").split())
    return text if text.startswith("[") else note_text(text)


def _jpeg(img: bytes) -> str:
    from ..llm.base import image_mime

    return image_mime(img)


class _OwnVoice:
    """The talker's own spoken reply (#168), gathered while one answer is read.

    own_voice: keep the talker's audio (default on); off, only its words are
    kept and flitli's text-to-speech reads them, as before. on_audio(reply),
    when set, is called at the first chunk, so playback can start before the
    answer is complete."""

    own_voice = True
    on_audio = None
    revoice = None  # (text) -> (pcm, rate): say its words in this voice instead of its own (one voice for every line)
    _mute = False

    async def acknowledge(self, pairs, said: bool = False):
        """Tool results with nothing new in them. The protocol still needs
        them answered; when the person already heard the opening line, the
        answer is read but its voice is dropped and its words are not said."""
        if not said:
            return await self.results(pairs)
        self._mute = True
        try:
            return await self.results(pairs)
        finally:
            self._mute = False

    def _new_reply(self) -> None:
        self._reply = None

    def _start_reply(self, reply) -> None:
        self._reply = reply
        if self.on_audio is not None:
            try:
                self.on_audio(reply)
            except Exception:  # a player that can't start leaves the reply to be played later
                pass

    def _audio(self, pcm: bytes, rate: int) -> None:
        if not self.own_voice or not pcm or self._mute or self.revoice is not None:
            return
        if self._reply is None:
            self._start_reply(ReplyAudio(rate))
        self._reply.add(pcm)

    def _written(self, text: str) -> None:
        """Some of the reply's words, as they arrive."""
        if self.revoice is None or not self.own_voice or self._mute or not text:
            return
        if self._reply is None:
            if not text.strip():
                return
            self._start_reply(Revoiced(self.revoice))
        self._reply.write(text)

    def _end_reply(self, cut: bool = False):
        reply, self._reply = getattr(self, "_reply", None), None
        if reply is not None:
            reply.cancel() if cut else reply.finish()
        return reply


class GeminiLiveTalker(_OwnVoice, GeminiLiveSession):
    """Gemini Live as the talker: its spoken reply (its own audio and the
    audio's transcript) and function calls."""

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
        self._new_reply()
        cut, rest_until = False, 0.0
        try:
            while True:
                try:
                    wait = GEMINI_WAIT_S if not calls else min(REST_GAP_S, rest_until - time.monotonic())
                    if wait <= 0:
                        break
                    msg = json.loads(await asyncio.wait_for(ws.recv(), wait))
                except asyncio.TimeoutError:
                    break
                if "goAway" in msg:
                    self.expired = True
                    continue
                if "toolCall" in msg:
                    for fc in msg["toolCall"].get("functionCalls", []):
                        calls.append(Call.parse(fc.get("name"), fc.get("args") or {}, fc.get("id", "")))
                    if self._all_said(reply):
                        break
                    rest_until = time.monotonic() + REST_S  # it calls the tool in the middle of its line: hear the rest
                    continue
                content = msg.get("serverContent") or {}
                part = content.get("inputTranscription") or {}
                if part.get("text"):
                    heard_text.append(part["text"])
                    code = part.get("languageCode") or code
                words = reply_text(content)  # the transcript of its spoken reply (#157)
                reply.extend(words)
                self._written("".join(words))
                for p in (content.get("modelTurn") or {}).get("parts", []):  # its own voice (#168)
                    blob = p.get("inlineData") or {}
                    if blob.get("data") and str(blob.get("mimeType", "audio/pcm")).startswith("audio/"):
                        self._audio(base64.b64decode(blob["data"]), rate_of(blob.get("mimeType", "")))
                if content.get("interrupted"):  # the server dropped the rest of this answer
                    cut = True
                if content.get("turnComplete") or calls and self._all_said(reply):
                    break
        except BaseException:
            cut = True
            raise
        finally:
            audio = self._end_reply(cut)
        if text is None and not heard_text:  # spoken: its transcription can come after the turn (or call)
            heard_text, code, expired = await late_transcript(ws)
            self.expired = self.expired or expired
        said = text if text is not None else "".join(heard_text).strip()
        language = languages.normalize(code) or languages.normalize(self.language) or languages.guess(said)
        return Heard(said, language, "".join(reply).strip(), calls, audio)

    def _all_said(self, reply: list) -> bool:
        """At a tool call: nothing was being said, or the line is complete. Its
        own voice still arrives after its words, so then it waits for a gap."""
        words = "".join(reply).strip()
        return not words or words.endswith(SENTENCE_ENDS) and (self.revoice is not None or not self.own_voice)

    async def hear(self, pcm: bytes, rate: int = RATE):
        if rate != RATE:
            pcm = resample(pcm, rate, RATE)
        return await self.hear_stream(_blocks(pcm, GEMINI_CHUNK))

    async def hear_stream(self, blocks):
        ws = self._socket()
        self.expired = await drain(ws) or self.expired  # a late transcription of an earlier turn
        await ws.send(json.dumps({"realtimeInput": {"activityStart": {}}}))
        async for block in blocks:
            audio = {"data": base64.b64encode(block).decode(), "mimeType": f"audio/pcm;rate={RATE}"}
            await ws.send(json.dumps({"realtimeInput": {"audio": audio}}))
            self.seconds += seconds(block, RATE)
        await ws.send(json.dumps({"realtimeInput": {"activityEnd": {}}}))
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


class OpenAIRealtimeTalker(_OwnVoice, OpenAIRealtimeSession):
    """OpenAI Realtime as the talker: its spoken reply (its own audio and the
    audio's transcript; text only with own_voice off) and function calls."""

    camera = False  # offer camera_frame (the camera setting, #129)
    instructions = ""  # the person's standing instructions (#132)

    def session(self) -> dict:
        from ..lanes import instruction, tools

        session = super().session()
        session["instructions"] = instruction(self.language, self.camera, self.instructions)
        session["tools"] = [{"type": "function", **t} for t in tools(self.camera)]
        session["tool_choice"] = "auto"
        if self.own_voice:  # one output modality: audio comes with its transcript (#168)
            session["output_modalities"] = ["audio"]
            session["audio"]["output"] = {"format": {"type": "audio/pcm", "rate": LIVE_RATE}, "voice": VOICE}
        return session

    async def note(self, step: str) -> None:
        item = {"type": "message", "role": "user", "content": [{"type": "input_text", "text": _note(step)}]}
        await self._socket().send(json.dumps({"type": "conversation.item.create", "item": item}))

    async def _collect(self, text: str | None = None):
        """Read one response: the transcript (for speech), the reply, its audio and the tool calls."""
        from ..lanes import Call
        from .session import Heard

        ws = self._socket()
        transcript, reply, calls, seen = text, [], [], set()
        answered, audio = False, None
        self._new_reply()
        try:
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
                elif kind in AUDIO_DELTAS and event.get("delta"):  # its own voice (#168)
                    self._audio(base64.b64decode(event["delta"]), LIVE_RATE)
                elif (kind in TEXT_DELTAS or kind in AUDIO_TRANSCRIPT_DELTAS) and event.get("delta"):
                    reply.append(event["delta"])
                    self._written(event["delta"])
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
                    audio = self._end_reply()  # all its audio is here, even while the person's transcript is not
        except BaseException:
            self._end_reply(cut=True)
            raise
        audio = audio or self._end_reply()
        said = (transcript or "").strip()
        language = languages.normalize(self.language) or languages.guess(said)
        return Heard(said, language, "".join(reply).strip(), calls, audio)

    async def hear(self, pcm: bytes, rate: int = RATE):
        if rate != LIVE_RATE:
            pcm = resample(pcm, rate, LIVE_RATE)
        return await self.hear_stream(_blocks(pcm, OPENAI_CHUNK), LIVE_RATE)

    async def hear_stream(self, blocks, rate=RATE):
        ws = self._socket()
        async for block in blocks:
            block = resample(block, rate, LIVE_RATE)
            chunk = base64.b64encode(block).decode()
            await ws.send(json.dumps({"type": "input_audio_buffer.append", "audio": chunk}))
            self.seconds += seconds(block, LIVE_RATE)
        await ws.send(json.dumps({"type": "input_audio_buffer.commit"}))
        await ws.send(json.dumps({"type": "response.create"}))
        return await self._collect()

    async def say(self, text: str):
        await self.note(text) if text.startswith("[") else await self._user(text)
        await self._socket().send(json.dumps({"type": "response.create"}))
        return await self._collect(text)

    async def _user(self, text: str) -> None:
        item = {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}
        await self._socket().send(json.dumps({"type": "conversation.item.create", "item": item}))

    async def _outputs(self, pairs) -> None:
        for call, out in pairs:
            item = {"type": "function_call_output", "call_id": call.id, "output": out}
            await self._socket().send(json.dumps({"type": "conversation.item.create", "item": item}))

    async def acknowledge(self, pairs, said: bool = False):
        """OpenAI Realtime answers only when asked (response.create): after the
        opening line, the outputs are added and no answer is requested."""
        if not said:
            return await self.results(pairs)
        await self._outputs(pairs)
        return None

    async def results(self, pairs, images=()):
        ws = self._socket()
        await self._outputs(pairs)
        if images:  # the webcam frame, after the call's output, before the answer
            content = [{"type": "input_image", "image_url": f"data:{_jpeg(img)};base64,{base64.b64encode(img).decode()}"}
                       for img in images]
            content.append({"type": "input_text", "text": "[camera] the webcam picture the user asked you to look at"})
            item = {"type": "message", "role": "user", "content": content}
            await ws.send(json.dumps({"type": "conversation.item.create", "item": item}))
        await ws.send(json.dumps({"type": "response.create"}))
        return await self._collect("")


async def _blocks(pcm, size):
    for index in range(0, len(pcm), size):
        yield pcm[index:index + size]


PROTOCOL = (
    "\n\nAnswer every message with one JSON object and nothing else:\n"
    '{{"say": "<what to say aloud: one short sentence in the user\'s language, or empty>", '
    '"calls": [{{"name": "<tool>", "args": {{...}}}}], "acts": <true when say tells them you will do or are doing something>}}\n'
    "Use an empty list when no tool is needed; acts true always needs a call. Tools you can call:\n{tools}"
)


_SAY_FIRST = re.compile(r'^\s*\{\s*"say"\s*:\s*(?=")')


# "I'll draw it", in the languages tried so far; the others are told by "acts" alone.
_PROMISE = re.compile(r"\b(?:i['’]?ll|i will|i['’]?m going to|let me)\b|(?:ીશ|ું છું|રહ્યો છું|રહી છું)\s*[.।!]?\s*$"
                      r"|(?:ूँगा|ूंगा|ूँगी|ूंगी|ऊँगा|ऊंगा|रहा हूँ|रही हूँ|रहा हूं|रही हूं)\s*[.।!]?\s*$", re.I)


def promises(answer: str, reply: str) -> bool:
    """The talker's answer says it will do something."""
    if not reply or reply.rstrip().endswith(("?", "؟")):
        return False
    return bool(re.search(r'"acts"\s*:\s*true', answer) or _PROMISE.search(reply))


def _first_line(text: str) -> str:
    """Only a complete, leading JSON string is eligible for early translation."""
    match = _SAY_FIRST.match(text)
    if not match:
        return ""
    try:
        line, end = json.JSONDecoder().raw_decode(text, match.end())
    except json.JSONDecodeError:
        return ""
    return line.strip() if text[end:].lstrip().startswith((",", "}")) else ""


def _same_words(text: str) -> str:
    """A transcript without what a final one may change: spaces, case, end punctuation."""
    return " ".join((text or "").casefold().split()).rstrip(".,!?;:।॥،۔؟… ")


class _Guess:
    """A model request started on a partial transcript. It only gathers text:
    nothing is said, done or remembered until the final transcript accepts it."""

    def __init__(self, said: str, language: str, history: list) -> None:
        self.said, self.language, self.history = said, language, history
        self.answer, self.first_token_at = "", 0.0
        self.failed = self.taken = False
        self.watch = None  # once accepted: told of each chunk
        self.task = None

    async def run(self, model) -> None:
        try:
            async with contextlib.aclosing(model.stream(self.history, max_tokens=400)) as chunks:
                async for chunk in chunks:
                    if chunk and not self.first_token_at:
                        self.first_token_at = time.perf_counter()
                    self.answer += chunk
                    if self.watch is not None:
                        self.watch(self.answer, chunk)
        except Exception:  # the normal request is made instead, and reports its own error
            self.failed = True

    def fits(self, said: str, language: str, history: list) -> bool:
        """The final request is the one that was guessed."""
        return (_same_words(said) == _same_words(self.said) and language == self.language
                and history[:-1] == self.history[:-1])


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


class _Quiet:
    """Passes the microphone's blocks on, and knows how long it has been quiet
    in them: a sentence is only worth guessing once the person stopped."""

    def __init__(self, blocks) -> None:
        self.blocks, self.loudest, self.quiet_s, self.heard = blocks, 0, 0.0, False

    async def __aiter__(self):
        import array

        async for block in self.blocks:
            level = max(map(abs, array.array("h", block[:len(block) // 2 * 2])[::8]), default=0)
            self.heard, self.loudest = True, max(self.loudest, level)
            self.quiet_s = self.quiet_s + len(block) / 2 / RATE if level < self.loudest * 0.12 else 0.0
            yield block


class SarvamTalker:
    """The Sarvam lane's talker (#126): Sarvam streaming speech-to-text, a
    small fast chat model holding the conversation with the same tools as
    the live talkers (as JSON, since any model can write it), and the reply
    spoken by Flitli's text-to-speech (Sarvam Bulbul). Works for all 22
    languages; set `on_partial` to show what is heard while it is spoken."""

    vendor = "sarvam"
    history_limit = 24
    bridge = None
    camera = False  # offer camera_frame; make_talker turns it on only for a model that reads pictures
    instructions = ""  # the person's standing instructions (#132)
    spoken = ""  # the conversation's language when none was set by hand: it follows the person
    warm_interval = 30.0  # the loop's model connection pool stays warm across short voice pauses
    speculate = True  # start the answer on a partial transcript that stopped changing
    guess_after = 0.02  # seconds without a change before that
    guess_quiet = 0.2  # and the microphone quiet for this long: before, the sentence is not over
    voice_config = None  # set (the Config) when replies are spoken: their audio is made early

    on_command = None  # set (a function of the text): told of the live text once the person is quiet, before the final one

    def __init__(self, model, stt, language: str = "", on_partial=None) -> None:
        self.model, self.stt, self.language = model, stt, language
        self.on_partial = on_partial or (lambda text: None)
        self.seconds, self.expired = 0.0, False
        self.history: list = []
        self._system_language = ""
        self._held = ("", 0.0)  # (the start of a request, when it was heard): see opener.py
        self._model_loop = None
        self._model_used_at = 0.0

    def _system(self, language: str = ""):
        from ..lanes import instruction, tools
        from ..llm.base import Message

        protocol = PROTOCOL.format(tools=json.dumps(tools(self.camera), ensure_ascii=False, separators=(",", ":")))
        if self.bridge:
            protocol = protocol.replace("the user's language", "English")
            protocol += (f" Write visible screen_note text and diagram labels in {languages.name(self.language)}. "
                         "Only the spoken say field will be translated automatically.")
        language = self._system_language = language or self.language or self.spoken
        return Message("system", instruction("en" if self.bridge else language, self.camera, self.instructions)
                       + protocol)

    def _remember(self, message):
        self.history.append(message)
        self._trim(self.history)

    def _trim(self, history: list) -> None:
        if len(history) > self.history_limit + 1:
            del history[1:-self.history_limit]
            while len(history) > 1 and history[1].role == "assistant":
                del history[1]

    def _in_language(self, history: list, lang: str) -> None:
        """Make `history` ask for a reply in `lang`, the language of this turn."""
        from ..llm.base import Message

        if history and not self.bridge and lang and lang != self._system_language:
            history[0] = self._system(lang)
            last = history[-1]
            if last.role == "user" and len(history) > 2:  # else it copies the language of its earlier lines
                history[-1] = Message(last.role, f"{last.content}\n(Reply in {languages.name(lang)}.)", images=last.images)

    async def open(self, notes=()) -> None:
        self.history = [self._system()]
        for n in notes:
            await self.note(n)

    async def note(self, step: str) -> None:
        from ..llm.base import Message

        self._remember(Message("user", _note(step)))

    def _guess(self, partial: str):
        """Start the answer to `partial` on a copy of the conversation, or None
        when it is not one the model would be asked. Changes nothing here."""
        from ..llm.base import Message, Usage
        from ..screen.reflex import match
        from .opener import KEEP_S, is_opener, join
        from .session import is_stop

        if not self.history or len(partial.split()) < 3 or is_opener(partial):
            return None
        start, at = self._held
        text = join(start, partial) if start and time.monotonic() - at <= KEEP_S else partial
        if is_opener(text) or is_stop(text) or match(text) is not None:
            return None
        detected = languages.normalize(self.language) or languages.guess(text) or "en"  # as the final one is labelled
        spoken = turn_language(text, detected, self.spoken, self.language)
        lang = spoken or languages.normalize(self.language) or languages.guess(text)
        history = [*self.history, Message("user", text)]
        self._trim(history)
        kept = self._system_language  # _system notes its language: a guess must not
        self._in_language(history, lang)
        self._system_language = kept
        if hasattr(self.model, "client"):
            self.model.client = None
        if hasattr(self.model, "usage"):
            self.model.usage = Usage()  # so a cancelled guess is not billed with the last call's tokens
        guess = _Guess(text, lang, history)
        guess.task = asyncio.create_task(guess.run(self.model))
        return guess

    async def _discard(self, guess) -> None:
        """Stop a guess that was not used. The provider still bills it."""
        if guess is None or guess.taken:
            return
        guess.taken = True
        guess.task.cancel()
        await asyncio.gather(guess.task, return_exceptions=True)
        self._count_guess(guess)

    def _count_guess(self, guess) -> None:
        """A stream stopped early often reports no tokens: estimate them (4 letters a token)."""
        from types import SimpleNamespace

        from ..llm.base import Usage
        from .usage import add_talker_call

        usage = getattr(self.model, "usage", None)
        if not getattr(usage, "input_tokens", 0):
            usage = Usage()
            usage.input_tokens = sum(len(m.content) for m in guess.history) // 4
            usage.output_tokens = len(guess.answer) // 4
        add_talker_call(SimpleNamespace(name=getattr(self.model, "name", ""), usage=usage))

    async def _ask(self, said: str, language: str = "", guess=None):
        from ..llm.base import Message
        from .session import Heard
        from .usage import add_talker_call

        lang = language or languages.normalize(self.language) or self.spoken or languages.guess(said)
        self._in_language(self.history, lang)
        early, pending = "", None

        def watch(answer: str, chunk: str) -> None:
            """Overlap translation, or making the speech, with the remaining
            tool arguments. No action or speech is dispatched until the full
            response is parsed."""
            nonlocal early, pending, lang
            if early or not (self.bridge or self.voice_config) or not ("," in chunk or "}" in chunk):
                return
            early = _first_line(answer)
            if not early:
                return
            if self.bridge:
                pending = asyncio.create_task(asyncio.to_thread(self.bridge.text, early))
            else:
                from . import tts

                lang = self._answered_in(said, lang, early)
                tts.prepare(early, lang, self.voice_config)

        answer, first_token_at = "", 0.0
        if guess is not None and not guess.taken and guess.fits(said, lang, self.history):
            guess.taken = True
            if guess.answer:
                first_token_at = time.perf_counter()
                watch(guess.answer, guess.answer)
            guess.watch = watch
            await guess.task
            if guess.failed:
                self._count_guess(guess)
                first_token_at = 0.0
                self._forget_speech(early, lang)
                early = ""
                guess = None
            else:
                answer, first_token_at = guess.answer, first_token_at or guess.first_token_at
        else:
            await self._discard(guess)  # first: the model's usage holds one stream at a time
            guess = None
        if guess is None:
            if hasattr(self.model, "client"):
                self.model.client = None  # a connection belongs to one event loop
            async for chunk in self.model.stream(self.history, max_tokens=400):
                if chunk and not first_token_at:
                    first_token_at = time.perf_counter()
                answer += chunk
                watch(answer, chunk)
        add_talker_call(self.model)
        self._model_loop = asyncio.get_running_loop()
        self._model_used_at = time.monotonic()
        self._remember(Message("assistant", answer))
        reply, calls = parse_reply(answer)
        if said and not calls and promises(answer, reply):  # words alone do nothing: once more, with the call
            self._remember(Message("user", "[check] You said you will do it, but you called no tool, so nothing happens. "
                                   "Answer again: the same short line with the tool call that does it (do_task, or "
                                   "correct_task for a running task). If you need something from the user first, ask."))
            again = ""
            async for chunk in self.model.stream(self.history, max_tokens=400):
                again += chunk
            add_talker_call(self.model)
            self._remember(Message("assistant", again))
            second, calls = parse_reply(again)
            reply = second or reply
        if not self.bridge and said:
            lang = self._answered_in(said, lang, reply)
        if not self.bridge and reply != early:  # another line is said: the audio made ahead is dropped
            self._forget_speech(early, lang)
        if self.bridge and reply:
            if pending is not None and reply == early:
                reply = await pending
            else:
                reply = await asyncio.to_thread(self.bridge.text, reply)
        return Heard(said, lang, reply, calls, first_token_at=first_token_at)

    def _answered_in(self, said: str, lang: str, reply: str) -> str:
        """`lang`, or the language the reply shows this turn was in."""
        if languages.normalize(self.language):  # set by hand
            return lang
        found = answered_in(said, lang, reply)
        if found != lang:
            self.spoken = found
        return found

    def _forget_speech(self, line: str, lang: str) -> None:
        if line and self.voice_config:
            from . import tts

            tts.unprepare(line, lang)

    async def say(self, text: str):
        from ..llm.base import Message

        self._remember(Message("user", text))
        if not text.startswith("["):  # typed by the person, not a note from the agent
            self.spoken = turn_language(text, "", self.spoken, self.language)
        return await self._ask(text)

    async def acknowledge(self, pairs, said: bool = False):
        """Tool results with nothing new: kept in the conversation, with no
        model call (this talker's protocol asks for none)."""
        self._results(pairs)
        return None

    def _results(self, pairs, images=()) -> None:
        from ..llm.base import Message

        out = [{"tool": c.name, "result": r} for c, r in pairs]
        self._remember(Message("user", "[results] " + json.dumps(out, ensure_ascii=False), images=list(images)))

    async def hear_foreground(self, pcm: bytes, rate: int = RATE):
        return await self.hear(pcm, rate, foreground=True)

    async def hear(self, pcm: bytes, rate: int = RATE, foreground=False):
        heard = await self.stt.stream(pcm, rate, on_partial=self.on_partial)
        self.seconds += seconds(pcm, rate)
        return await self._transcribed(heard, foreground)

    async def hear_stream(self, blocks):
        # Open TLS on the same event loop as the model request, while
        # listening. A client opened on the recorder thread can't be reused.
        warm = getattr(self.model, "warm", None)
        loop = asyncio.get_running_loop()
        needs_warm = self._model_loop is not loop or time.monotonic() - self._model_used_at >= self.warm_interval
        job = asyncio.create_task(warm()) if needs_warm and asyncio.iscoroutinefunction(warm) else None
        if self.voice_config:  # the speech connection too, on its own thread
            from . import tts

            tts.warm(self.voice_config)
        guess, timer, last = None, None, ""
        listening = _Quiet(blocks)

        def start(text: str) -> None:
            nonlocal guess
            if guess is None:  # one guess an utterance
                try:
                    guess = self._guess(text)
                except Exception:  # only a head start: the normal request still comes
                    pass

        def partial(text: str) -> None:
            nonlocal timer, last
            self.on_partial(text)
            if self.on_command is not None and listening.heard and listening.quiet_s >= self.guess_quiet and not self._held[0]:
                try:
                    self.on_command(text)
                except Exception:  # only a head start: the final transcript still does it
                    pass
            if not self.speculate or guess is not None or _same_words(text) == last:
                return
            last = _same_words(text)
            if timer is not None:
                timer.cancel()
                timer = None
            # The live text runs about half a second behind the voice: only one that
            # came after the person stopped can be the whole sentence.
            if listening.heard and listening.quiet_s < self.guess_quiet:
                return
            timer = loop.call_later(self.guess_after, start, " ".join(text.split()))

        try:
            heard = await self.stt.realtime(listening, on_partial=partial)
        except BaseException:
            if timer is not None:
                timer.cancel()
            await self._discard(guess)
            raise
        finally:
            if job:
                if not job.done():
                    job.cancel()
                result, = await asyncio.gather(job, return_exceptions=True)
                if not isinstance(result, BaseException):
                    self._model_loop = loop
                    self._model_used_at = time.monotonic()
        if timer is not None:
            timer.cancel()
        self.seconds += blocks.sent / (RATE * 2)
        try:
            return await self._transcribed(heard, foreground=True, guess=guess)
        finally:
            await self._discard(guess)  # an opener, a stop word, a reflex: never asked

    async def _transcribed(self, heard, foreground=False, guess=None):
        from .session import Heard, is_stop

        if not heard.text:  # nothing understood: nothing for the model
            return Heard("", heard.language or self.language, "")
        from ..llm.base import Message
        from .opener import KEEP_S, is_opener, join

        transcript_at = time.perf_counter()
        (start, at), self._held = self._held, ("", 0.0)
        if start and time.monotonic() - at <= KEEP_S:
            heard.text = join(start, heard.text)
        if foreground and is_opener(heard.text):  # they paused after "Can you": wait for the rest
            self._held = (heard.text, time.monotonic())
            self.on_partial(heard.text.rstrip(".?!।") + "…")
            result = Heard("", heard.language or self.language, "")
            result.held = True
            return result
        heard.language = self.spoken = turn_language(heard.text, heard.language, self.spoken, self.language)
        if not foreground and is_stop(heard.text):
            return Heard(heard.text, heard.language or self.language, transcript_at=transcript_at)
        if foreground:
            from ..screen.reflex import match
            if match(heard.text) is not None:
                # Only the foreground handler knows whether screen input is
                # enabled and supported. It can still ask the talker on failure.
                return Heard(heard.text, heard.language or self.language,
                             transcript_at=transcript_at, deferred=True)
        self._remember(Message("user", heard.text))
        result = await self._ask(heard.text, heard.language, guess)
        result.transcript_at = transcript_at
        return result

    async def results(self, pairs, images=()):
        self._results(pairs, images)
        try:
            return await self._ask("")
        finally:
            for m in self.history:  # a webcam frame is sent once (#129)
                m.images = []

    async def close(self) -> None:
        self.history = []
        self._model_loop = None
        if hasattr(self.stt, "wait_closed"):
            await self.stt.wait_closed()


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

        # An optional cheap first task turn must not replace the conversation model.
        spec = cfg.model_spec() if getattr(cfg, "task_fast", "") else cfg.model_candidates("hi")[0]
        talker = SarvamTalker(get_model(spec, cfg), SarvamStreamSTT(cfg.api_key("sarvam"), language=language),
                              language=language)
        if cfg.english_brain and languages.normalize(language) in languages.INDIAN:
            from .translate import Replies

            talker.stt.mode = "translate"
            talker.bridge = Replies(languages.normalize(language), cfg)
        camera = camera and not blind(talker.model)
    talker.camera = camera
    if hasattr(talker, "own_voice"):  # its own voice, or flitli's text-to-speech (#168)
        talker.own_voice = bool(getattr(cfg, "talker_voice", True))
    talker.instructions = cfg.standing().text if hasattr(cfg, "standing") else ""
    return talker
