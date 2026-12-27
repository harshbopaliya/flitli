"""One command, three scripts (#199): what speech-to-text writes in Roman,
Devanagari or Gujarati reaches the same reflex. Offline: a fake app list."""

from __future__ import annotations

import pytest

from flitli.screen import open_app, reflex


@pytest.fixture
def apps(monkeypatch):
    index = open_app.Index([open_app.App("vscode", "code.exe"), open_app.App("chrome", "chrome.exe"),
                            open_app.App("notepad", "notepad.exe")])
    monkeypatch.setattr(open_app, "_index", index)
    return index


@pytest.mark.parametrize("said", ["neeche scroll karo", "नीचे स्क्रॉल करो", "નીચે સ્ક્રોલ કરો", "नीचे स्क्रॉल कर दो"])
def test_scroll_down_in_every_script(said):
    r = reflex.match(said)
    assert r is not None and r.kind == "scroll" and r.amount < 0


@pytest.mark.parametrize("said", ["upar scroll karo", "ऊपर स्क्रॉल करो", "ઉપર સ્ક્રોલ કરો"])
def test_scroll_up_in_every_script(said):
    r = reflex.match(said)
    assert r is not None and r.kind == "scroll" and r.amount > 0


@pytest.mark.parametrize("said,keys", [
    ("ctrl s dabao", "ctrl+s"), ("कंट्रोल एस दबाओ", "ctrl+s"), ("કંટ્રોલ એસ દબાવો", "ctrl+s"),
    ("एंटर दबाओ", "enter"), ("એન્ટર દબાવો", "enter"), ("कंट्रोल ज़ेड दबाओ", "ctrl+z"),
    ("कंट्रोल प्लस दबाओ", "ctrl+plus"), ("press ctrl plus", "ctrl+plus"),
])
def test_keys_in_every_script(said, keys):
    r = reflex.match(said)
    assert r is not None and r.kind == "key" and r.keys == keys


@pytest.mark.parametrize("said,app", [
    ("VS Code kholo", "vscode"), ("वीएस कोड खोलो", "vscode"), ("વીએસ કોડ ખોલો", "vscode"),
    ("chrome kholo", "chrome"), ("क्रोम खोलो", "chrome"), ("ક્રોમ ખોલો", "chrome"),
    ("नोटपैड खोलो", "notepad"), ("નોટપેડ ખોલો", "notepad"),
])
def test_open_app_in_every_script(apps, said, app):
    r = reflex.match(said)
    assert r is not None and r.action == "open_app" and r.target == app


@pytest.mark.parametrize("said", ["कंट्रोल एस", "કંટ્રોલ એસ", "एस दबाओ और फाइल भेजो", "કંટ્રોલ ડબલ્યુ દબાવો"])
def test_not_a_reflex(said):
    assert reflex.match(said) is None  # no press word, a second step, or a key a reflex never presses


def test_polite_words_go_only_as_whole_words():
    assert reflex._clean("नीचे स्क्रॉल करो") == "नीचे स्क्रॉल"
    assert reflex._clean("karobar") == "karobar"  # "karo" inside a word stays
