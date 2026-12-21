"""Replies in the languages that general models write poorly.

For these (constants.TRANSLATE_REPLIES) the model writes its replies in English
and a translator turns them into the person's language. For every other
language the model writes the reply itself: that is faster and reads more
naturally.

`translate` (--translate, FLITLI_TRANSLATE) picks the translator:
    ""                  Sarvam (sarvam-translate:v1, all 22 scheduled languages), as before
    vendor:model        gemini, openai or sarvam, e.g. gemini:gemini-3.5-flash,
                        openai:gpt-6-luna or sarvam:sarvam-translate:v1; a bare
                        vendor name means constants.TRANSLATE_MODELS
    no (--no-translate) you speak English, so nothing is translated: speech is
                        written down in English (voice/stt.py), goes straight
                        to the model, and its English reply is shown and spoken"""

from __future__ import annotations

import asyncio
import re
import threading
from typing import Callable

import httpx

from .. import languages
from ..config import Config, ConfigError
from ..config import TRANSLATE_VENDORS, split_spec
from ..constants import SARVAM_TRANSLATE_MODEL, TRANSLATE_MODELS, TRANSLATE_REPLIES
from ..llm.base import Message, error_message
from . import usage
from .stt import local_input

MAX_CHARS = 2000
TIMEOUT_S = 10.0

# What must reach the person letter for letter: links, Windows and Unix paths, file names, quoted names.
EXACT = re.compile(r"https?://[^\s\"'<>]+|[A-Za-z]:\\[^\s\"'<>|]+|(?<![\w/])~?/[\w./-]+|[\w-]+(?:\.[\w-]+)*\.[A-Za-z][A-Za-z0-9]{1,4}\b"
                   r"|(?<!\w)'[^'\n]{1,80}'(?!\w)|\"[^\"\n]{1,80}\"")


class TranslateError(RuntimeError):
    pass


def translate(text: str, language: str, api_key: str | None, base_url: str, client: httpx.Client | None = None,
              model: str = SARVAM_TRANSLATE_MODEL) -> str:
    """English `text` in `language`."""
    if not api_key:
        raise TranslateError("no Sarvam key (set SARVAM_API_KEY)")
    from .tts import _speech_client

    client = client or _speech_client()
    usage.add_translate_chars(len(text[:MAX_CHARS]), "sarvam")
    resp = client.post(
        f"{base_url}/translate", timeout=TIMEOUT_S,
        headers={"api-subscription-key": api_key},
        json={"input": text[:MAX_CHARS], "source_language_code": "en-IN",
              "target_language_code": languages.to_sarvam(language), "model": model, "mode": "formal"},
    )
    if resp.status_code >= 400:
        raise TranslateError(error_message(resp.status_code, resp.content))
    out = (resp.json().get("translated_text") or "").strip()
    if not out:
        raise TranslateError("Sarvam sent no translation")
    return out


MODEL_PROMPT = """Translate the user's text from English into {language}.
Write it the way a person speaking {language} would say it: short, plain and friendly.
Keep file names, folder paths, links, commands, numbers and quoted names exactly as they are.
Reply with the translation only: no notes, no quotes, no English version."""
MODEL_MAX_TOKENS = 1000


class _Loop:
    """One background event loop for model translations. Replies are
    translated from synchronous code that may run inside the agent's own
    event loop, so the call can't simply asyncio.run there; a loop that lives
    on also keeps the provider's connection open between replies."""

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock = threading.Lock()

    def run(self, coro, timeout: float):
        with self._lock:
            if self._loop is None or self._loop.is_closed():
                self._loop = asyncio.new_event_loop()
                threading.Thread(target=self._loop.run_forever, name="flitli-translate", daemon=True).start()
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout)


_loop = _Loop()


class ModelTranslator:
    """Translates English replies with any chat model."""

    def __init__(self, model, timeout_s: float = 30.0) -> None:
        self.model = model
        self.timeout_s = timeout_s

    def __call__(self, text: str, language: str) -> str:
        text = text[:MAX_CHARS]
        messages = [Message("system", MODEL_PROMPT.format(language=languages.name(language) or language)),
                    Message("user", text)]

        async def ask() -> str:
            return "".join([chunk async for chunk in self.model.stream(messages, max_tokens=MODEL_MAX_TOKENS)])

        out = _loop.run(ask(), self.timeout_s).strip()
        used = getattr(self.model, "usage", None)
        usage.add_translate_tokens(len(text), getattr(self.model, "name", ""),
                                   getattr(used, "input_tokens", 0), getattr(used, "output_tokens", 0))
        if not out:
            raise TranslateError(f"{getattr(self.model, 'name', 'the model')} sent no translation")
        return out


def model_spec(choice: str) -> str:
    """The vendor:model a --translate value means: "gemini" -> "gemini:gemini-3.5-flash"."""
    vendor, model = split_spec(choice)
    if vendor not in TRANSLATE_VENDORS:
        raise ConfigError(f"translate can use {', '.join(TRANSLATE_VENDORS)}")
    return f"{vendor}:{model or TRANSLATE_MODELS[vendor]}"


def pick_translator(config: Config, language: str, client: httpx.Client | None = None) -> Callable[[str, str], str] | None:
    """A function (English text, language) -> translated text, or None when
    the model should write in `language` itself."""
    choice = config.translate
    if not choice and local_input(config):
        return None  # keep the default reply path on the selected task model
    if choice == "no":
        return None
    vendor, model = split_spec(model_spec(choice)) if choice else ("sarvam", SARVAM_TRANSLATE_MODEL)
    if vendor == "sarvam":
        key = config.api_key("sarvam")
        if not key:
            if choice:
                raise ConfigError("--translate sarvam needs SARVAM_API_KEY")
            return None  # no translator: the model tries the language itself
        if languages.to_sarvam(language) == "unknown":
            return None
        base_url = config.base_url("sarvam")
        # looked up at call time, so tests can stand in for it
        return lambda text, lang: translate(text, lang, key, base_url, client, model)
    from ..llm import get_model

    return ModelTranslator(get_model(f"{vendor}:{model}", config))


def keep_exact(source: str, translated: str) -> str:
    """Add the file names, paths and links of `source` that the translation changed or lost."""
    lost = [t for t in dict.fromkeys(m.strip("'\"").rstrip(".,;:!?)") for m in EXACT.findall(source)) if t not in translated]
    return f"{translated} ({', '.join(lost)})" if lost else translated


class Replies:
    """How replies reach a person who speaks `language`: ask the model to write
    in `model_language`, then show and speak `text(reply)`."""

    def __init__(self, language: str, config: Config, client: httpx.Client | None = None,
                 translator: Callable[[str, str], str] | None = None) -> None:
        self.language = language
        wanted = config.translate != "no" and (
            language in TRANSLATE_REPLIES or (config.english_brain and language in languages.INDIAN)
        )
        self.translator = (translator or pick_translator(config, language, client)) if wanted else None
        self.model_language = "en" if self.translator else language
        self._done: dict[str, str] = {}

    def text(self, reply: str) -> str:
        """`reply` in the person's language; the English one when it can't be translated."""
        if not self.translator or not reply.strip():
            return reply
        if reply not in self._done:
            try:
                self._done[reply] = keep_exact(reply, self.translator(reply, self.language))
                if len(self._done) > 32:
                    self._done.pop(next(iter(self._done)))
            except Exception:  # a reply in English is better than a failed task
                return reply
        return self._done[reply]
