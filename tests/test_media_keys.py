"""Play, pause and skip by voice: "pause", "next song", "gaana roko" press
the keyboard's media keys at once, with no model call."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from flitli.live import _has_stop_word
from flitli.screen import instant, reflex
from flitli.screen.instant import Win

from test_instant import ONE, FakeDesk

KEYS = {"play_pause": 0xB3, "next_track": 0xB0, "previous_track": 0xB1}


@pytest.mark.parametrize("action", sorted(KEYS))
def test_each_is_one_media_key_press(action):
    d = FakeDesk(ONE, [Win(1, "Spotify", (0, 0, 800, 600))])
    r = instant.do(action, None, d)
    assert r.ok and r.said == instant.MEDIA_SAID[action]
    assert [(s.kind, s.value, s.amount) for s in d.applied] == [("media", action, 1)]
    assert instant.VK_VOLUME[action] == KEYS[action]
    assert action in instant.TOOL["parameters"]["properties"]["action"]["enum"]


def test_volume_still_moves_five_steps():
    d = FakeDesk(ONE, [])
    instant.do("volume_up", None, d)
    assert d.applied[0].amount == instant.VOLUME_PRESSES


@pytest.mark.parametrize("said,action", [
    ("play", "play_pause"), ("pause", "play_pause"), ("Pause.", "play_pause"), ("pause the music", "play_pause"),
    ("resume the video", "play_pause"), ("next song", "next_track"), ("skip", "next_track"),
    ("skip this song", "next_track"), ("previous song", "previous_track"),
    ("gaana roko", "play_pause"), ("गाना चलाओ", "play_pause"), ("pause karo", "play_pause"),
    ("agla gaana", "next_track"), ("अगला गाना", "next_track"), ("pichla gaana", "previous_track"),
    ("ગીત ચલાવો", "play_pause"), ("આગળનું ગીત", "next_track"), ("પાછલું ગીત", "previous_track"),
])
def test_phrases(said, action):
    r = reflex.match(said)
    assert r is not None and r.kind == "instant" and r.action == action and r.target == ""


@pytest.mark.parametrize("said", ["play despacito on youtube", "play the next episode of my show on netflix",
                                  "skip the intro and go to the chorus", "pause the download in chrome"])
def test_anything_more_goes_to_the_agent(said):
    r = reflex.match(said)
    assert r is None or r.action not in KEYS


def test_no_phrase_is_also_a_stop_word():
    """A stop word stops the running task, so a pause phrase must not hold one."""
    for data in reflex.phrase_files().values():
        for action in KEYS:
            for phrase in data["actions"].get(action, []):
                assert not _has_stop_word(phrase), phrase


def test_not_done_on_half_heard_words():
    for said in ("play", "pause", "next song", "skip"):
        assert reflex.early(said) is None


class FakeInput:
    pressed: list[str] = []

    def press(self, combo):
        FakeInput.pressed.append(combo)


@pytest.mark.parametrize("platform", ["darwin", "linux"])
@pytest.mark.parametrize("action,key", sorted(instant.PORTABLE_MEDIA.items()))
def test_mac_and_linux_media_keys(monkeypatch, platform, action, key):
    from flitli.screen import portable

    FakeInput.pressed = []
    monkeypatch.setattr(instant, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(portable, "Input", FakeInput)
    r = instant.do(action)
    assert r.ok and r.said == instant.MEDIA_SAID[action] and FakeInput.pressed == [key]


def test_pynput_knows_the_media_key_names():
    keyboard = pytest.importorskip("pynput.keyboard", exc_type=ImportError)
    for name in instant.PORTABLE_MEDIA.values():
        assert name in keyboard.Key.__members__
