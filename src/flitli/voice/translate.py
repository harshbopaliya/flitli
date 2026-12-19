"""Replies in the languages that general models write poorly.

For these (constants.TRANSLATE_REPLIES) the model writes its replies in English and
Sarvam translates them (sarvam-translate:v1, all 22 scheduled languages). For
every other language the model writes the reply itself: that is faster and
reads more naturally."""

from __future__ import annotations

import re

import httpx

from .. import languages
from ..config import Config
from ..constants import SARVAM_TRANSLATE_MODEL, TRANSLATE_REPLIES
from ..llm.base import USER_AGENT, error_message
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


def keep_exact(source: str, translated: str) -> str:
    """Add the file names, paths and links of `source` that the translation changed or lost."""
    lost = [t for t in dict.fromkeys(m.strip("'\"").rstrip(".,;:!?)") for m in EXACT.findall(source)) if t not in translated]
    return f"{translated} ({', '.join(lost)})" if lost else translated


class Replies:
    """How replies reach a person who speaks `language`: ask the model to write
    in `model_language`, then show and speak `text(reply)`."""

    def __init__(self, language: str, config: Config, client: httpx.Client | None = None) -> None:
        self.language = language
        self.key = config.api_key("sarvam") if language in TRANSLATE_REPLIES else None
        self.base_url = config.base_url("sarvam") if self.key else ""
        self.client = client
        self.model_language = "en" if self.key else language
        self._done: dict[str, str] = {}

    def text(self, reply: str) -> str:
        """`reply` in the person's language; the English one when it can't be translated."""
        if not self.key or not reply.strip():
            return reply
        if reply not in self._done:
            try:
                self._done[reply] = keep_exact(reply, translate(reply, self.language, self.key, self.base_url, self.client))
            except Exception:  # a reply in English is better than a failed task
                return reply
        return self._done[reply]
