"""The lines and words used without a model, beyond English, Hindi and Gujarati."""

import json
import unicodedata

import pytest

from flitli import languages
from flitli.screen import open_app, reflex

LANGS = ("bn", "mr", "ta", "te", "kn", "ml", "pa", "or", "ur", "ne")
NEW = ("new_window", "web_search", "maximize", "minimize", "volume_up", "volume_down", "mute", "zoom_in",
       "zoom_out", "open_app")


class _App:
    name = display_name = "chrome"


@pytest.fixture(autouse=True)
def only_chrome(monkeypatch):
    monkeypatch.setattr(open_app, "resolve", lambda name, index=None: _App() if name == "chrome" else None)


CASES = [(code, action, p if isinstance(p, str) else p[0])
         for code in LANGS for action, phrases in reflex.phrase_files()[code]["actions"].items()
         if action in NEW for p in phrases]


@pytest.mark.parametrize("code,action,phrase", CASES)
def test_every_phrase_triggers_its_action(code, action, phrase):
    r = reflex.match(phrase.replace("{app}", "chrome").replace("{query}", "cricket score"))
    target = {"open_app": "chrome", "new_window": "chrome", "web_search": "cricket score"}.get(action, "")
    assert r is not None and (r.action, r.target) == (action, target)


@pytest.mark.parametrize("said", [
    "আজ আবহাওয়া খুব ভালো", "আওয়াজটা খুব সুন্দর", "গুগল একটা বড় কোম্পানি",
    "आज हवामान छान आहे", "त्याचा आवाज खूप गोड आहे", "गूगल ही मोठी कंपनी आहे",
    "இன்று வானிலை நன்றாக உள்ளது", "அவர் சத்தம் போட்டார்", "கூகுள் ஒரு பெரிய நிறுவனம்",
    "ఈ రోజు వాతావరణం బాగుంది", "అతని గొంతు బాగుంది", "గూగుల్ ఒక పెద్ద కంపెనీ",
    "ಇಂದು ಹವಾಮಾನ ಚೆನ್ನಾಗಿದೆ", "ಗೂಗಲ್ ಒಂದು ದೊಡ್ಡ ಕಂಪನಿ",
    "ഇന്ന് കാലാവസ്ഥ നല്ലതാണ്", "ഗൂഗിൾ ഒരു വലിയ കമ്പനിയാണ്",
    "ਅੱਜ ਮੌਸਮ ਵਧੀਆ ਹੈ", "ਉਸਦੀ ਆਵਾਜ਼ ਸੋਹਣੀ ਹੈ",
    "ଆଜି ପାଗ ଭଲ ଅଛି", "ଗୁଗୁଲ ଏକ ବଡ଼ କମ୍ପାନୀ",
    "آج موسم اچھا ہے", "اس کی آواز بہت اچھی ہے",
    "आज मौसम राम्रो छ", "उसको आवाज मीठो छ",
])
def test_ordinary_sentences_are_not_reflexes(said):
    assert reflex.match(said) is None


@pytest.mark.parametrize("said", [
    "হ্যাঁ", "ঠিক আছে", "করে দাও", "होय", "चालेल", "ஆமாம்", "சரி", "సరే", "అవును", "ಸರಿ", "ಹೌದು", "ശരി", "അതെ",
    "ਹਾਂਜੀ", "ହଁ", "ٹھیک ہے", "جی ہاں",
])
def test_yes(said):
    assert languages.is_yes(said)


@pytest.mark.parametrize("said", [
    "না", "থামো", "नाही", "नको", "ठीक आहे पण थांबा", "வேண்டாம்", "சரி வேண்டாம்", "లేదు", "సరే ఆగు", "ಬೇಡ",
    "ಸರಿ ನಿಲ್ಲಿ", "വേണ്ട", "ശരി അല്ല", "ਨਹੀਂ", "ਰੁਕੋ", "ନାହିଁ", "نہیں", "مت", "होइन",
    # ordinary sentences and questions are not a yes
    "কি হয়", "ঠিক কোনটা", "के हुन्छ", "எது என்று சொல்லுங்கள் முதலில்", "what is this",
])
def test_no(said):
    assert not languages.is_yes(said)


def test_no_word_is_both_yes_and_no():
    assert not languages.YES_WORDS & languages.NO_WORDS
    for phrase in languages.YES_PHRASES:
        assert not set(phrase.split()) & languages.NO_WORDS, phrase


def test_phrases_are_in_the_normal_form_speech_is_matched_in():
    for data in reflex.phrase_files().values():
        text = json.dumps(data, ensure_ascii=False)
        assert unicodedata.normalize("NFC", text) == text, data["language"]
    for word in languages.YES_WORDS | languages.NO_WORDS | set(languages.YES_PHRASES):
        assert unicodedata.normalize("NFC", word) == word, word


def test_no_phrase_is_listed_under_two_actions():
    seen = {}
    for data in reflex.phrase_files().values():
        assert data["reviewed"] is False
        for action, phrases in data["actions"].items():
            for p in phrases:
                text, target = p if isinstance(p, list) else (p, "")
                assert seen.setdefault((text, target), action) == action, text


@pytest.mark.parametrize("code", LANGS)
def test_fixed_lines(code):
    assert "chrome" in languages.opening("chrome", code) != "chrome"
    assert not languages.searching("cats", code).startswith("Google:")
    question = languages.replace_question("A1:B2", "Book1", code)
    assert "A1:B2" in question and "Book1" in question and not question.startswith("Replace")


@pytest.mark.parametrize("text,amount", [
    ("নিচে স্ক্রোল করো", -5), ("खाली स्क्रोल करा", -5), ("கீழே ஸ்க்ரோல் பண்ணு", -5), ("పైకి స్క్రోల్ చేయండి", 5),
    ("ಕೆಳಗೆ ಸ್ಕ್ರೋಲ್ ಮಾಡಿ", -5), ("മുകളിലേക്ക് സ്ക്രോൾ ചെയ്യൂ", 5), ("ਹੇਠਾਂ ਸਕ੍ਰੋਲ ਕਰੋ", -5), ("نیچے اسکرول کرو۔", -5)])
def test_scrolling_in_more_languages(text, amount):
    from flitli.screen.reflex import match

    assert match(text).kind == "scroll" and match(text).amount == amount


def test_a_direction_alone_does_not_scroll_in_the_new_languages():
    from flitli.screen.reflex import match

    assert match("खाली") is None and match("மேலே") is None and match("वर बघ") is None
