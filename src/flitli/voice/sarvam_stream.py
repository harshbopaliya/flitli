"""Sarvam's streaming speech-to-text, for the Sarvam talker lane (#126).

Audio goes over a WebSocket while the person speaks, and transcripts come
back as it is heard, so a partial transcript can be shown at once; only the
final one, after the audio ends, is handed on. Per Sarvam's documentation
(docs.sarvam.ai, streaming speech-to-text, checked 19 December 2026):

    wss://api.sarvam.ai/speech-to-text/ws?model=saaras:v4&mode=transcribe
        &language-code=hi-IN&sample_rate=16000&input_audio_codec=pcm_s16le
        &flush_signal=true                   header Api-Subscription-Key
    client  {"audio": {"data": <base64>, "sample_rate": "16000", "encoding": "audio/wav"}}
            {"type": "flush"}                the audio has ended: finish now
    server  {"type": "data", "data": {"transcript": ..., "language_code": ...}}
            {"type": "error", "data": {"error": ..., "code": ...}}

The documentation does not mark a transcript as partial or final, so each
one is treated as the text so far: one that starts with the previous text
replaces it, any other is added after it. The final transcript is the text
once the server goes quiet after the flush.

Needs the `websockets` package (pip install -e ".[voice]")."""

from __future__ import annotations

import asyncio
import base64
import json
import time
from contextlib import AsyncExitStack
from typing import Callable
from urllib.parse import urlencode

from .. import constants, languages
from .audio import RATE, resample, seconds
from .stt import KEEPALIVE, SARVAM_MAX_SECONDS, STTError, SarvamSTT, Transcript

CHUNK = RATE // 10 * 2  # 100 ms of 16-bit audio
QUIET_S = 0.8  # after the flush, no new transcript for this long: it is final
WAIT_S = 2.5  # after the flush, no transcript at all for this long: there were no words
TOTAL_S = 6.0  # the longest wait for words after the person stops, retry included
FINAL_S = 3.0  # realtime: the final transcript is due this soon, else the recording is sent again
CONNECT_S = 8.0  # realtime: the connection is made while they speak, so a slow one costs little
SLOW_CONNECT_S = 1.2  # a connection that took longer: the internet is slow
SLOW_TIMES = 2.5  # then the waits above are this much longer: their words are on the way, asking again loses them
REPEAT = "Speech recognition took too long. Please say that again."


class STTTimeout(STTError):
    """No words within TOTAL_S: the person is asked to say it again."""


def _connect(url: str, key: str):
    try:
        from websockets.asyncio.client import connect
    except ImportError:
        raise STTError('Sarvam streaming needs the websockets package: pip install -e ".[voice]"') from None
    return connect(url, additional_headers={"Api-Subscription-Key": key}, max_size=None, **KEEPALIVE)


def merge(text: str, new: str) -> str:
    """The transcript so far, with a new piece: a longer version of the same
    text replaces it, anything else is added after it."""
    new = (new or "").strip()
    if not new:
        return text
    if not text or new.startswith(text):
        return new
    if text.startswith(new) or text.endswith(new):
        return text
    return f"{text} {new}"


class SarvamStreamSTT:
    def __init__(self, api_key: str | None, language: str = "", model: str = constants.SARVAM_STT_MODEL,
                 mode: str = "transcribe", connect: Callable | None = None, quiet_s: float = QUIET_S) -> None:
        self.api_key, self.language, self.model, self.mode = api_key, language, model, mode
        self.connect, self.quiet_s = connect, quiet_s
        self.slow = False  # the last connection took long: see _wait
        self._closing = set()

    async def _shutdown(self, ws, stack):
        # The final transcript is authoritative. Don't hold up the answer
        # for an acknowledgement or the TLS shutdown round trip.
        try:
            async with asyncio.timeout(1):
                await ws.send(json.dumps({"event": "end"}))
                while json.loads(await ws.recv()).get("event") != "session.end":
                    pass
        except Exception:
            pass
        finally:
            await stack.aclose()

    def _close_later(self, closing) -> None:
        """Close a connection without making the person wait for it (a dead
        network can hold a close handshake for many seconds)."""
        task = asyncio.create_task(closing)
        self._closing.add(task)

        def finished(task):
            self._closing.discard(task)
            if not task.cancelled():
                task.exception()

        task.add_done_callback(finished)

    async def wait_closed(self):
        if self._closing:
            await asyncio.gather(*self._closing, return_exceptions=True)

    @property
    def name(self) -> str:
        return f"sarvam-stream:{self.model}"

    def _wait(self, seconds: float) -> float:
        return seconds * SLOW_TIMES if self.slow else seconds

    def realtime_url(self):
        language = languages.normalize(self.language)
        code = f"{language}-IN" if language in languages.INDIAN or language == "en" else "auto"
        params = dict(language_code=code, model=self.model, mode=self.mode, endpointing="manual",
                      sample_rate=RATE, encoding="linear16")
        return "wss://api.sarvam.ai/speech-to-text-realtime/ws?" + urlencode(params)

    async def realtime(self, blocks, on_partial=lambda text: None):
        """Retry a slow connection or missing final once via the same vendor.

        Only normal exhaustion of the input iterator commits a recording.
        A cancelled or stalled microphone raises STTError and is never replayed.
        """
        recording = bytearray()
        submitted = False
        self.retried = False
        source = aiter(blocks)

        async def remember():
            nonlocal submitted
            async for block in source:
                if len(recording) + len(block) > RATE * 2 * 32:
                    raise STTError("Microphone turn too long")
                recording.extend(block)
                yield block
            submitted = True
            limit.reschedule(asyncio.get_running_loop().time() + self._wait(TOTAL_S))

        audio = remember()
        try:
            # no limit while they speak; TOTAL_S from the moment they stop (set in remember)
            async with asyncio.timeout(None) as limit:
                try:
                    return await self._realtime(audio, on_partial)
                except TimeoutError:
                    # A handshake timeout can happen while the user is still speaking.
                    async for _ in audio:
                        pass
                    if not submitted or not recording or seconds(recording) > SARVAM_MAX_SECONDS:
                        raise
                    self.retried = True
                    buffered = SarvamSTT(self.api_key, "https://api.sarvam.ai", self.model,
                                         self.language, self.mode)
                    return await buffered.transcribe(bytes(recording))
        except TimeoutError as exc:
            raise STTTimeout(REPEAT) from exc

    async def _realtime(self, blocks, on_partial):
        """Manual endpointing. Partial hypotheses are display-only, never commands."""
        if not self.api_key:
            raise STTError("no Sarvam key (set SARVAM_API_KEY)")
        stack = AsyncExitStack()
        try:
            began, self.slow = time.monotonic(), True  # until it connects in time
            async with asyncio.timeout(CONNECT_S):
                ws = await stack.enter_async_context((self.connect or _connect)(self.realtime_url(), self.api_key))
            self.slow = time.monotonic() - began > SLOW_CONNECT_S
            ended = False

            async def read():
                while True:
                    message = json.loads(await ws.recv())
                    event = message.get("event")
                    if event == "error":
                        raise STTError(f"Sarvam realtime: {message.get('code', 'error')}")
                    if event == "session.end":
                        raise STTError("Sarvam closed without a final transcript")
                    if event == "transcript.partial":
                        on_partial(message.get("text") or "")
                    if event == "transcript.final":
                        if not ended:
                            raise STTError("Unexpected early final transcript")
                        text = (message.get("text") or "").strip()
                        language = (languages.normalize(self.language) or
                                    languages.from_sarvam(message.get("language")) or languages.guess(text))
                        return Transcript(text, language)

            await ws.send(json.dumps({"event": "speech_start"}))
            reader = asyncio.create_task(read())
            try:
                async for block in blocks:
                    if reader.done():
                        await reader
                    for i in range(0, len(block), CHUNK):
                        await ws.send(block[i:i + CHUNK])
                ended = True
                await ws.send(json.dumps({"event": "speech_end"}))
                result = await asyncio.wait_for(reader, self._wait(FINAL_S))
                self._close_later(self._shutdown(ws, stack.pop_all()))
                return result
            finally:
                reader.cancel()
                await asyncio.gather(reader, return_exceptions=True)
        finally:
            self._close_later(stack.aclose())  # empty once the shutdown has taken the socket

    def url(self) -> str:
        code = languages.to_sarvam(self.language) if self.language else "unknown"
        query = {"model": self.model, "mode": self.mode, "language-code": code or "unknown",
                 "sample_rate": str(RATE), "input_audio_codec": "pcm_s16le", "flush_signal": "true"}
        return f"{constants.SARVAM_STREAM_URL}?{urlencode(query)}"

    async def stream(self, pcm: bytes, rate: int = RATE,
                     on_partial: Callable[[str], None] = lambda text: None) -> Transcript:
        """Send `pcm` in 100 ms pieces as it would arrive from the microphone;
        on_partial(text so far) is called as transcripts come back. Returns the final one."""
        if not self.api_key:
            raise STTError("no Sarvam key (set SARVAM_API_KEY)")
        if rate != RATE:
            pcm = resample(pcm, rate, RATE)
        stack = AsyncExitStack()
        try:
            async with asyncio.timeout(self._wait(TOTAL_S)):  # all of it is after they stopped speaking
                return await self._stream(pcm, on_partial, stack)
        except TimeoutError as exc:
            raise STTTimeout(REPEAT) from exc
        finally:
            self._close_later(stack.aclose())

    async def _stream(self, pcm: bytes, on_partial: Callable[[str], None], stack: AsyncExitStack) -> Transcript:
        text, code = "", ""
        ws = await stack.enter_async_context((self.connect or _connect)(self.url(), self.api_key))
        # A recv started before flush may already be waiting.
        # Re-arm that same read at flush, without cancelling a pending frame.
        loop = asyncio.get_running_loop()
        deadline = asyncio.timeout(None)
        flushed = False

        def arm() -> None:
            deadline.reschedule(loop.time() + (self.quiet_s if text else WAIT_S))

        async def receive() -> None:
            nonlocal text, code
            while True:
                raw = await ws.recv()
                msg = json.loads(raw)
                data = msg.get("data") or {}
                if msg.get("type") == "error":
                    raise STTError(f"Sarvam streaming: {str(data.get('error') or data)[:200]}")
                if msg.get("type") == "data":
                    text = merge(text, data.get("transcript", ""))
                    code = data.get("language_code") or code
                    if text:
                        on_partial(text)
                        if flushed:
                            arm()

        async def listen() -> None:
            async with deadline:
                await receive()

        if not pcm:
            return Transcript("", languages.normalize(self.language))
        reader = asyncio.create_task(listen())
        try:
            for i in range(0, len(pcm), CHUNK):
                audio = {"data": base64.b64encode(pcm[i:i + CHUNK]).decode(), "sample_rate": str(RATE),
                         "encoding": "audio/wav"}
                await ws.send(json.dumps({"audio": audio}))
                await asyncio.sleep(0)
                if reader.done():
                    await reader
            await ws.send(json.dumps({"type": "flush"}))
            flushed = True
            if not reader.done():
                arm()
            try:
                await reader
            except TimeoutError:
                if not deadline.expired():
                    raise
        finally:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
        language = languages.normalize(code) or languages.normalize(self.language) or languages.guess(text)
        self.seconds = seconds(pcm, RATE)
        return Transcript(text.strip(), language)
