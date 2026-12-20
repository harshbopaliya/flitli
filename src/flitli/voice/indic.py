"""Optional loopback speech output. The heavy model lives outside Flitli."""

import os

import httpx

from .. import languages
from .audio import read_wav

# Indic-Speak voice identifiers. Native scripts are passed through unchanged.
SPEAKERS = {
    "as": "Ankur", "bn": "Ishita", "brx": "Gwrbw", "doi": "Preeti", "en": "Amit",
    "gu": "Dhara", "hi": "Kavya", "kn": "Deepika", "ks": "Zoon", "kok": "Anjali",
    "mai": "Vaidehi", "ml": "Lakshmi", "mni": "Thoibi", "mr": "Anagha", "ne": "Srijana",
    "or": "Itishree", "pa": "Kaur", "sa": "Bharati", "sat": "Phulmani", "sd": "Rano",
    "ta": "Anitha", "te": "Sravani", "ur": "Saba",
}
PREVIEW = frozenset("brx doi kok ks mai ne mni sa sat sd".split())


def enabled(language):
    try:
        port = int(os.getenv("FLITLI_INDIC_PORT", ""))
    except ValueError:
        return False
    return 1 <= port <= 65535 and languages.normalize(language) in SPEAKERS


def speak(text, language, client=None):
    port = int(os.environ["FLITLI_INDIC_PORT"])
    if not 1 <= port <= 65535:
        raise ValueError("Invalid FLITLI_INDIC_PORT")
    code = languages.normalize(language)
    own = client is None
    client = client or httpx.Client(trust_env=False, timeout=120, follow_redirects=False)
    try:
        response = client.post(f"http://127.0.0.1:{port}/speech",
                               json={"text": text, "language": code, "speaker": SPEAKERS[code]},
                               headers={"X-Flitli-Voice": "1"})
        response.raise_for_status()
        pcm, rate = read_wav(response.content)
        if not pcm or rate != 24000:
            raise ValueError("Expected 24 kHz speech")
        return response.content
    finally:
        if own:
            client.close()
