""""Open Wi-Fi settings" by voice: one Windows Settings page opens at once,
with no model call, and nothing in it is changed."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from flitli.screen import instant, open_app, reflex
from flitli.screen.instant import Win

from test_instant import ONE, FakeDesk


@pytest.fixture(autouse=True)
def index(monkeypatch):
    idx = open_app.Index([open_app.App("settings", "SystemSettings.exe"), open_app.App("chrome", "chrome.exe"),
                          open_app.App("notepad", "notepad.exe")])
    monkeypatch.setattr(open_app, "_index", idx)


@pytest.mark.parametrize("target,page,said", [
    ("wifi", "network-wifi", "Opened Wi-Fi settings"), ("bluetooth", "bluetooth", "Opened Bluetooth settings"),
    ("night light", "nightlight", "Opened Night light settings"), ("updates", "windowsupdate", "Opened Updates settings"),
])
def test_one_settings_page(target, page, said):
    d = FakeDesk(ONE, [Win(1, "Chrome", (0, 0, 800, 600))])
    r = instant.do("open_settings", target, d)
    assert r.ok and r.said == said
    assert [(s.kind, s.value) for s in d.applied] == [("settings", page)]
    assert "settings" in instant.STEP_KINDS


def test_an_unknown_page_is_not_guessed():
    d = FakeDesk(ONE, [])
    r = instant.do("open_settings", "passwords", d)
    assert not r.ok and d.applied == []
    assert not instant.do("open_settings", None, d).ok


@pytest.mark.parametrize("said,target", [
    ("open wifi settings", "wifi"), ("wifi settings", "wifi"), ("Open Bluetooth settings.", "bluetooth"),
    ("open the wifi settings", "wifi"), ("open windows update settings", "updates"), ("sound settings", "sound"),
    ("go to display settings", "display"), ("bluetooth settings kholo", "bluetooth"), ("wifi ki settings kholo", "wifi"),
    ("ब्लूटूथ सेटिंग्स खोलो", "bluetooth"), ("वाईफाई सेटिंग्स खोलो", "wifi"), ("વાઇફાઇ સેટિંગ્સ ખોલો", "wifi"),
])
def test_phrases(said, target):
    r = reflex.match(said)
    assert r is not None and r.action == "open_settings" and r.target == target


def test_every_phrase_names_a_known_page():
    for data in reflex.phrase_files().values():
        for phrase in data["actions"].get("open_settings", []):
            assert isinstance(phrase, list) and phrase[1] in instant.SETTINGS_PAGES, phrase


@pytest.mark.parametrize("said,action", [("open settings", "open_app"), ("turn on wifi", None),
                                         ("open chrome settings", None), ("turn off bluetooth", None)])
def test_settings_alone_or_a_change_is_not_a_page(said, action):
    r = reflex.match(said)
    assert (r.action if r else None) == action


def test_off_windows_it_goes_to_the_agent(monkeypatch):
    monkeypatch.setattr(instant, "sys", SimpleNamespace(platform="darwin"))
    assert not instant.do("open_settings", "wifi").ok


def test_windows_opens_only_a_known_page(monkeypatch):
    opened = []
    monkeypatch.setattr(instant.os, "startfile", lambda uri: opened.append(uri), raising=False)
    desk = instant.WindowsDesktop.__new__(instant.WindowsDesktop)
    desk.user32 = None
    desk.apply(instant.Step("settings", value="network-wifi"))
    assert opened == ["ms-settings:network-wifi"]
    with pytest.raises(instant.NotNow):
        desk.apply(instant.Step("settings", value="../evil"))
    assert opened == ["ms-settings:network-wifi"]
