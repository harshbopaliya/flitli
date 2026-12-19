"""Replies in the person's language, translated from English.

By default only the languages that general models write poorly
(constants.TRANSLATE_REPLIES) go through English: the model writes its reply in
English and Sarvam translates it (sarvam-translate:v1, all 22 scheduled
languages). For every other language the model writes the reply itself.

`translator` picks who translates: "" (auto: Sarvam when its key is set),
"sarvam", "brain" (the main model, no extra key), "off", or any vendor:model,
for example "gemini:gemini-3.5-flash" or "ollama:qwen3". `translate = "all"`
sends every non-English reply through the translator: the brain then thinks
and writes in English, which takes fewer tokens than most Indian scripts, and
a small fast model can translate the few lines the person sees."""

from __future__ import annotations

import asyncio
import re
import threading
from typing import Callable

import httpx

from .. import languages
from ..config import Config, ConfigError
from ..constants import SARVAM_TRANSLATE_MODEL, TRANSLATE_REPLIES
from ..llm.base import USER_AGENT, Message, error_message
from . import usage

MAX_CHARS = 2000
TIMEOUT_S = 10.0

# What must reach the person letter for letter: links, Windows and Unix paths, file names, quoted names.
EXACT = re.compile(r"https?://[^\s\"'<>]+|[A-Za-z]:\\[^\s\"'<>|]+|(?<![\w/])~?/[\w./-]+|[\w-]+(?:\.[\w-]+)*\.[A-Za-z][A-Za-z0-9]{1,4}\b"
                   r"|(?<!\w)'[^'\n]{1,80}'(?!\w)|\"[^\"\n]{1,80}\"")


class TranslateError(RuntimeError):
    pass


def translate(text: str, language: str, api_key: str | None, base_url: str, client: httpx.Client | None = None) -> str:
    """English `text` in `language`."""
    if not api_key:
        raise TranslateError("no Sarvam key (set SARVAM_API_KEY)")
    own = client is None
    client = client or httpx.Client(headers={"user-agent": USER_AGENT}, timeout=TIMEOUT_S)
    usage.add_translate_chars(len(text[:MAX_CHARS]), "sarvam")
    try:
        resp = client.post(
            f"{base_url}/translate",
            headers={"api-subscription-key": api_key},
            json={"input": text[:MAX_CHARS], "source_language_code": "en-IN",
                  "target_language_code": languages.to_sarvam(language), "model": SARVAM_TRANSLATE_MODEL, "mode": "formal"},
        )
    finally:
        if own:
            client.close()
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


def pick_translator(config: Config, language: str, client: httpx.Client | None = None) -> Callable[[str, str], str] | None:
    """A function (English text, language) -> translated text, or None when
    the model should write in `language` itself."""
    choice = (config.translator or "").strip()
    low = choice.lower()
    if low in ("off", "none"):
        return None
    can_sarvam = languages.to_sarvam(language) != "unknown"
    if low in ("", "auto", "sarvam"):
        key = config.api_key("sarvam")
        if key and can_sarvam:
            base_url = config.base_url("sarvam")
            # looked up at call time, so tests can stand in for it
            return lambda text, lang: translate(text, lang, key, base_url, client)
        if low == "sarvam":
            if not key:
                raise ConfigError("translator sarvam needs SARVAM_API_KEY")
            return None  # Sarvam can't translate this language: the model writes it
        if config.translate != "all":
            return None
        choice = "brain"  # translate everything, with no extra key: the main model does it
    from ..llm import get_model

    spec = config.model_spec() if choice.lower() == "brain" else choice
    return ModelTranslator(get_model(spec, config))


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
        wanted = bool(language) and language != "en" and (language in TRANSLATE_REPLIES or config.translate == "all")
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
            except Exception:  # a reply in English is better than a failed task
                return reply
        return self._done[reply]
