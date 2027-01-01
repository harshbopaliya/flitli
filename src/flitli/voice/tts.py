"""Spoken replies with Sarvam AI text-to-speech (Bulbul).

Sarvam's voices cover 11 languages: Bengali, English, Gujarati, Hindi,
Kannada, Malayalam, Marathi, Odia, Punjabi, Tamil and Telugu. For other
languages `can_speak` is False. The optional Indic-Speak service can
provide additional voices, otherwise the reply appears as text.

A reply is spoken sentence by sentence: while one sentence plays, the next
is already being made, so a long reply starts as soon as its first sentence
is ready. Given a `stop` event, say() plays through barge.play_chunks and
stops mid-sentence once it is set, and reports how much was heard."""

from __future__ import annotations

import base64
import atexit
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable, Iterator

import httpx

from .. import languages
from ..constants import SARVAM_TTS_MODEL
from ..llm.base import USER_AGENT, error_message
from . import usage
from .stt import local_input

VOICES = ("bn", "en", "gu", "hi", "kn", "ml", "mr", "or", "pa", "ta", "te")
MAX_CHARS = 2500
_pool = None
_pool_lock = threading.Lock()
_used_at = 0.0  # when the speech connection was last used (time.monotonic)
WARM_IDLE_S = 25.0  # the pool drops an idle connection after 30 s
PREPARED_S = 20.0  # audio made ahead that nobody asked for by now is forgotten
_prepared: dict = {}  # (language, sentence) -> (_Ahead, made at): see prepare()
_prepared_lock = threading.Lock()
KEEP_CHARS = 80  # only short lines come again ("Opening Paint")
KEEP_BYTES = 16_000_000
# (voice layer, language, line) -> its audio, oldest first. In memory only: replies can be private.
_kept: OrderedDict[tuple[str, str, str], bytes] = OrderedDict()
_kept_lock = threading.Lock()


def _speech_client():
    """Share TLS connections across the sentence workers. No API key on the pool."""
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = httpx.Client(headers={"user-agent": USER_AGENT}, timeout=60.0,
                                 limits=httpx.Limits(max_keepalive_connections=2, keepalive_expiry=30))
            atexit.register(_pool.close)
        return _pool


class TTSError(RuntimeError):
    pass


def can_speak(language: str) -> bool:
    return (languages.normalize(language) or "en") in VOICES


def request(text: str, language: str) -> dict:
    if len(text) > MAX_CHARS:
        raise TTSError(f"A Sarvam speech request cannot exceed {MAX_CHARS} characters")
    body = {
        "text": text,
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
    global _used_at
    client = client or _speech_client()
    _used_at = time.monotonic()
    resp = client.post(
        f"{base_url}/text-to-speech",
        headers={"api-subscription-key": api_key, "content-type": "application/json"},
        json=request(text, language),
    )
    if resp.status_code >= 400:
        raise TTSError(error_message(resp.status_code, resp.content))
    audios = resp.json().get("audios") or []
    if not audios:
        raise TTSError("Sarvam sent no audio")
    return base64.b64decode(audios[0])


def can_say(language: str, config) -> bool:
    """Whether the chosen voice layer can speak `language`."""
    from . import indic

    if indic.enabled(language):
        return True
    if local_input(config):
        return False
    return cloud_voice(language, config)


def cloud_voice(language: str, config) -> bool:
    if config.voice() == "gemini-live":
        from . import gemini_live

        return gemini_live.can_speak(language)
    if config.voice() == "openai-live":
        from . import openai_live

        return openai_live.can_speak(language)
    return can_speak(language)


_SENTENCE_END = re.compile(r"(?<=[.!?।॥])\s+|\n+")  # . ! ? and the danda । ॥
SHORTEST = 12  # a piece shorter than this ("Dr.", "Ok.") is joined to the next one


def sentences(text: str) -> list[str]:
    """`text` split into sentences, each spoken on its own (very short ones are joined)."""
    out: list[str] = []
    for part in _SENTENCE_END.split(text.strip()):
        part = part.strip()
        if not part:
            continue
        if out and len(out[-1]) < SHORTEST:
            out[-1] += " " + part
        else:
            out.append(part)
    return out


def _pieces(sentence: str, language: str, config) -> Iterator[str]:
    """Keep sentences intact except when Sarvam needs more than one request."""
    if len(sentence) <= MAX_CHARS or _uses_indic(language, config) or config.voice() != "sarvam":
        yield sentence
        return
    start = 0
    while start < len(sentence):
        end = min(start + MAX_CHARS, len(sentence))
        if end < len(sentence) and not sentence[end].isspace():
            # Keep the separator with the word. Only split a word if it cannot fit.
            for i in range(end, start, -1):
                if sentence[i - 1].isspace():
                    end = i
                    break
        piece = sentence[start:end]
        if piece.strip():
            yield piece
        start = end


def heard_part(text: str, share: float) -> str:
    """The start of `text` that `share` (0..1) of its audio covers, cut back to a whole word."""
    if share >= 1.0:
        return text
    n = max(0, int(len(text) * share))
    head = text[:n]
    if n < len(text) and not text[n].isspace():
        head = head.rsplit(None, 1)[0] if len(head.split()) > 1 else ""
    return head.rstrip()


@dataclass
class Spoken:
    """What say() spoke: `heard` is the part that played before it was stopped."""

    text: str
    heard: str
    cut: bool = False
    samples: int = 0  # how much of a talker's own reply (say_audio) played
    _remaining: str | None = None

    def rest(self) -> str:
        """Resume at the beginning of the piece that was cut."""
        if not self.cut:
            return ""
        if self._remaining is not None:
            return self._remaining
        parts, done = sentences(self.text), len(self.heard.split())
        while parts and len(parts[0].split()) <= done:
            done -= len(parts.pop(0).split())
        return " ".join(parts)


def _uses_indic(language: str, config) -> bool:
    from . import indic

    return local_input(config) or (indic.enabled(language) and (
        not cloud_voice(language, config) or os.getenv("FLITLI_INDIC_ALL") == "1"))


def _voice(language: str, config) -> Callable[[str], bytes]:
    """A function that turns one sentence into WAV bytes with the chosen voice layer."""
    from . import indic

    if _uses_indic(language, config):
        if not indic.enabled(language):
            raise TTSError("Set FLITLI_INDIC_PORT for local speech output")
        return lambda text: indic.speak(text, language)
    if config.voice() == "gemini-live":
        from . import gemini_live

        def one(text: str) -> bytes:
            usage.add_tts_chars(len(text), "gemini-live")
            return gemini_live.speak(text, language, config.api_key("gemini"))
    elif config.voice() == "openai-live":
        from . import openai_live

        def one(text: str) -> bytes:
            usage.add_tts_chars(len(text), "openai-live")
            return openai_live.speak(text, language, config.api_key("openai"))
    else:
        def one(text: str) -> bytes:
            usage.add_tts_chars(len(text), "sarvam")
            return synthesize(text, language, config.api_key("sarvam"), config.base_url("sarvam"))
    return lambda text: _once(config.voice(), language, text, one)


def make(text: str, language: str, config) -> bytes:
    """One sentence as WAV bytes, in the voice say() uses, without playing it."""
    from .spoken_paths import speakable

    return _voice(language, config)(speakable(text))


def _once(voice: str, language: str, text: str, one: Callable[[str], bytes]) -> bytes:
    """The line's audio: made and paid for the first time it is said only."""
    key = (voice, language, text.strip())
    with _kept_lock:
        if key in _kept:
            _kept.move_to_end(key)
            return _kept[key]
    wav = one(text)
    if wav and len(key[2]) <= KEEP_CHARS:
        with _kept_lock:
            _kept[key] = wav
            while sum(map(len, _kept.values())) > KEEP_BYTES:
                _kept.popitem(last=False)
    return wav


class _Ahead:
    """Makes the next sentence's audio on a background thread while this one plays."""

    def __init__(self, fn: Callable[[str], bytes], text: str) -> None:
        self.text = text
        self._done = threading.Event()
        self._value: bytes = b""
        self._error: BaseException | None = None
        threading.Thread(target=self._run, args=(fn, text), daemon=True).start()

    def _run(self, fn: Callable[[str], bytes], text: str) -> None:
        try:
            self._value = fn(text)
        except BaseException as exc:  # handed to the thread that plays it
            self._error = exc
        finally:
            self._done.set()

    def result(self, stop: threading.Event | None = None) -> bytes | None:
        """The audio, or None if `stop` is set first."""
        if stop is not None and stop.is_set():
            return None
        while not self._done.wait(0.02 if stop is not None else None):
            if stop.is_set():
                return None
        if self._error is not None:
            raise self._error
        return self._value


def warm(config) -> None:
    """Open the Sarvam speech connection in the background when it has been idle,
    so the first sentence skips the TLS handshake. Sends no key; never raises."""
    global _used_at
    try:
        if local_input(config) or config.voice() in ("gemini-live", "openai-live"):
            return
        if time.monotonic() - _used_at < WARM_IDLE_S:
            return
        url = config.base_url("sarvam")
        _used_at = time.monotonic()

        def head() -> None:
            try:
                _speech_client().head(url, timeout=5.0)
            except Exception:
                pass

        threading.Thread(target=head, daemon=True).start()
    except Exception:
        pass


def _key(language: str, part: str) -> tuple[str, str]:
    return languages.normalize(language) or "en", part


def _first_part(text: str) -> str:
    """The first piece say() would make of `text`, or ""."""
    from .spoken_paths import speakable

    parts = sentences(speakable(text))
    return parts[0] if parts else ""


def prepare(text: str, language: str, config) -> None:
    """Start making the audio of a line's first sentence now, without playing
    it: a say() of the same line soon after picks it up. Never raises."""
    try:
        part = _first_part(text)
        if not part or not can_say(language, config):
            return
        now = time.monotonic()
        with _prepared_lock:
            for key in [k for k, (_, at) in _prepared.items() if now - at > PREPARED_S]:
                del _prepared[key]
            if _key(language, part) not in _prepared:
                first = next(_pieces(part, language, config))
                _prepared[_key(language, part)] = (_Ahead(_voice(language, config), first), now)
    except Exception:  # say() makes it itself, and reports what is wrong
        pass


def unprepare(text: str, language: str) -> None:
    """The line will not be said: forget its audio."""
    with _prepared_lock:
        _prepared.pop(_key(language, _first_part(text)), None)


def _take(language: str, part: str) -> "_Ahead | None":
    with _prepared_lock:
        ahead, at = _prepared.pop(_key(language, part), (None, 0.0))
    return ahead if ahead is not None and time.monotonic() - at <= PREPARED_S else None


def say(text: str, language: str, config, stop: threading.Event | None = None, echo=None) -> Spoken:
    """Speak `text` with the chosen voice layer (Sarvam, Gemini Live or OpenAI live).

    With `stop`, it stops within one short chunk once `stop` is set, even
    mid-sentence, and makes no more audio. `echo` (a barge.Echo) is told what
    is played, so the microphone can tell the person from the reply.
    A full path is said by its short name (#166); the screen keeps the path."""
    from .spoken_paths import speakable

    text = speakable(text)
    lines = sentences(text)
    if not lines:
        return Spoken(text, "")
    if stop is not None and stop.is_set():
        return Spoken(text, "", cut=True)
    one = _voice(language, config)
    parts = [part for line in lines for part in _pieces(line, language, config)]
    made = _take(language, lines[0])  # prepare() is keyed by the original sentence
    if made is not None and made.text != parts[0]:
        made = None  # voice layer changed since prepare()
    ahead = made or _Ahead(one, parts[0])
    script = " ".join(lines)
    end = 0
    for i, part in enumerate(parts):
        # Track exact boundaries even when a single word spans multiple requests.
        start = script.index(part, end)
        end = start + len(part)
        try:
            wav = ahead.result(stop)
        except Exception:
            if i or made is None:
                raise
            wav = _Ahead(one, part).result(stop)  # making it ahead failed: once more
        if wav is None or stop is not None and stop.is_set():
            return Spoken(text, script[:start].rstrip(), cut=True, _remaining=script[start:].lstrip())
        if i + 1 < len(parts):
            ahead = _Ahead(one, parts[i + 1])  # made while this sentence plays
        if stop is None and echo is None:
            play(wav)
            share = 1.0
        else:
            share = play_stoppable(wav, stop, echo)
        if share < 1.0 or (stop is not None and stop.is_set()):
            heard = script[:start] + heard_part(part, share)
            resume = end if share >= 1.0 else start
            return Spoken(text, heard.rstrip(), cut=True, _remaining=script[resume:].lstrip())
    return Spoken(text, text)


def say_audio(reply, text: str, stop: threading.Event | None = None, echo=None) -> Spoken:
    """Play the talker's own spoken reply (a reply_audio.ReplyAudio, #168) as
    it streams in, instead of reading `text` out with a second call. `stop`
    and `echo` work as in say(): it stops within one short chunk once `stop`
    is set, and reports how much of `text` was heard."""
    played = play_reply(reply, stop, echo)
    total = reply.samples()
    if reply.cancelled or (stop is not None and stop.is_set()) or played < total:
        share = played / total if total else 0.0
        return Spoken(text, heard_part(text, min(share, 0.999)), cut=True, samples=played)
    return Spoken(text, text)


def play_reply(reply, stop: threading.Event | None = None, echo=None) -> int:  # pragma: no cover - needs a speaker
    """Play a ReplyAudio as it arrives; returns the samples played. Without
    the voice extra (sounddevice) it waits for the whole reply and plays it
    with play()."""
    try:
        import sounddevice
    except ImportError:
        if stop is None:
            reply.wait(60.0)
        else:
            import time

            deadline = time.monotonic() + 60.0
            while not stop.is_set() and time.monotonic() < deadline and not reply.wait(0.02):
                pass
        if reply.cancelled or (stop is not None and stop.is_set()):
            return 0
        from .audio import to_wav

        play(to_wav(reply.pcm(), reply.rate))
        return reply.samples()
    from .reply_audio import play_stream

    out = sounddevice.RawOutputStream(samplerate=reply.rate, channels=1, dtype="int16", latency="low")
    out.start()
    played = 0
    try:
        played = play_stream(reply, out.write, stop, echo)
    finally:
        if reply.cancelled or (stop is not None and stop.is_set()):
            out.abort()  # drop what is still buffered: stop now, not after it
        else:
            out.stop()  # let the last chunk finish
        out.close()
    return played


def play_stoppable(wav: bytes, stop: threading.Event | None, echo=None) -> float:  # pragma: no cover - needs a speaker
    """Play WAV bytes in short chunks, stopping once `stop` is set. Returns the
    share of it that played (0..1). Without the voice extra (sounddevice) it
    plays the whole WAV with play() and can only stop between sentences."""
    try:
        import sounddevice
    except ImportError:
        play(wav)
        return 1.0
    from .audio import read_wav
    from .barge import play_chunks

    pcm, rate = read_wav(wav)
    out = sounddevice.RawOutputStream(samplerate=rate, channels=1, dtype="int16", latency="low")
    out.start()
    played = 0
    try:
        played = play_chunks(pcm, rate, out.write, stop, echo)
    finally:
        if stop is not None and stop.is_set():
            out.abort()  # drop what is still buffered: stop now, not after it
        else:
            out.stop()  # let the last chunk finish
        out.close()
    return played / max(1, len(pcm) // 2)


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
