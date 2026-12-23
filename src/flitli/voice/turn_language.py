"""Which language one turn of a conversation is in (auto language only).

Speech-to-text labels each utterance on its own, so "ok" or an app name can
come back as another language, and Indian languages typed or written in Latin
letters ("Excel kholi sakho") come back as English. This decides from the
words, the label and the language of the conversation so far. No network and
no model call."""

from __future__ import annotations

import re

from .. import languages

# Words that mark an Indian language written in Latin letters. None of them is an English word.
ROMANIZED: dict[str, frozenset[str]] = {
    "gu": frozenset("sakho sako shako shakho kholi chhe tame mane nathi kem karvu karjo aapo joie joiye banavo "
                    "banavi tamaru mari ane atyare hamna khulli khullo khulla kai kayi che shu lakho lakhi samne "
                    "saamne badha badhi ketla ketli mara maru muko ahiya tyare pachi juo chalavo gothvo "
                    "kadhi nakho rakho thai gayu karyu".split()),
    "hi": frozenset("hai hain kya kaise nahi nahin kijiye kijie mujhe mera meri chahiye dikhao bhejo likho dijiye "
                    "sakte sakta raha rahi aap karna banao batao mere kaun kaunsi kaunsa kitne kitni kitna abhi khuli "
                    "khula kholiye likhiye mein sabhi yeh woh kuch chalao saamne hun hoon gaya kaise bataiye "
                    "dekho suno wala wali".split()),
    "mr": frozenset("aahe mala kasa ughad ughda dakhva pahije".split()),
    "bn": frozenset("koro khulun khulo amar ache dao".split()),
    "pa": frozenset("mainu chahida tusi".split()),
    "ta": frozenset("pannu pannunga thira enna venum".split()),
    "te": frozenset("cheyyi cheyandi teruvu naaku enti".split()),
    "kn": frozenset("maadi nanage beku".split()),
    "ml": frozenset("thurakku cheyyu enikku".split()),
}
SHARED = frozenset("kholo karo bandh".split())  # used by more than one of them
ENGLISH = frozenset("open close start stop the is are my please can could you what how why where when show search "
                    "find make create write send delete play switch turn increase decrease and with this that".split())
# Scripts that more than one language writes in: the label or the conversation says which.
FAMILIES = {"hi": {"hi", "mr", "ne", "kok", "mai", "sa", "brx", "doi"}, "bn": {"bn", "as"}, "ur": {"ur", "ks", "sd"}}


def _code(code: str) -> str:
    try:
        return languages.normalize(code)
    except languages.LanguageError:
        return ""


def turn_language(text: str, detected: str = "", current: str = "", fixed: str = "") -> str:
    """The language to reply in. `detected` is the speech-to-text label,
    `current` the conversation's language so far, `fixed` a --language set by hand."""
    fixed, detected, current = _code(fixed), _code(detected), _code(current)
    if fixed:
        return fixed
    # split on spaces and punctuation: Indian vowel signs are not word characters
    words = [w for w in re.split(r"[\s.,!?;:।॥،۔؟\"'()-]+", (text or "").lower()) if w]
    script = languages.guess(text)
    if current and (not words or all(w in languages.YES_WORDS | languages.NO_WORDS for w in words)):
        return current
    if not script:
        hits = {code: sum(w in marks for w in words) for code, marks in ROMANIZED.items()}
        best = max(hits.values(), default=0)
        if best:
            top = [code for code, n in hits.items() if n == best]
            return next((c for c in (current, detected) if c in top), top[0])
        if any(w in SHARED for w in words):
            return next((c for c in (current, detected) if c in languages.INDIAN), "hi")
    # One real word ("ok", an app name, "એ 10 ટક") never switches the conversation: a scrap is often misheard.
    if current and sum(len(w) > 1 and not w.isdigit() for w in words) < 2:
        return current
    if script:
        family = FAMILIES.get(script, {script})
        return next((c for c in (detected, current) if c in family), script)
    english = any(w in ENGLISH for w in words)
    if detected == "en" or not detected:  # Latin letters: switch to English only on English words
        if current and not english:
            return current
        return "en" if detected or current else ""
    return detected
