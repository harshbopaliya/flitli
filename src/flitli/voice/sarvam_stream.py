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
from typing import Callable
from urllib.parse import urlencode

from .. import constants, languages
from .audio import RATE, resample, seconds
from .stt import KEEPALIVE, STTError, Transcript

CHUNK = RATE // 10 * 2  # 100 ms of 16-bit audio
QUIET_S = 0.8  # after the flush, no new transcript for this long: it is final
WAIT_S = 15.0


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

    @property
    def name(self) -> str:
        return f"sarvam-stream:{self.model}"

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
        text, code = "", ""
        flushed = asyncio.Event()
        async with (self.connect or _connect)(self.url(), self.api_key) as ws:

            async def listen() -> None:
                nonlocal text, code
                while True:
                    try:
                        wait = self.quiet_s if flushed.is_set() else WAIT_S
                        raw = await asyncio.wait_for(ws.recv(), wait)
                    except (asyncio.TimeoutError, IndexError, StopAsyncIteration):
                        return  # quiet after the flush (or the server closed): final
                    except Exception:
                        return
                    msg = json.loads(raw)
                    data = msg.get("data") or {}
                    if msg.get("type") == "error":
                        raise STTError(f"Sarvam streaming: {str(data.get('error') or data)[:200]}")
                    if msg.get("type") == "data":
                        text = merge(text, data.get("transcript", ""))
                        code = data.get("language_code") or code
                        if text:
                            on_partial(text)

            reader = asyncio.create_task(listen())
            for i in range(0, len(pcm), CHUNK):
                audio = {"data": base64.b64encode(pcm[i:i + CHUNK]).decode(), "sample_rate": str(RATE),
                         "encoding": "audio/wav"}
                await ws.send(json.dumps({"audio": audio}))
                await asyncio.sleep(0)  # let transcripts in while the audio goes out
            await ws.send(json.dumps({"type": "flush"}))
            flushed.set()
            await reader
        language = languages.normalize(code) or languages.normalize(self.language) or languages.guess(text)
        self.seconds = seconds(pcm, RATE)
        return Transcript(text.strip(), language)
