"""With --always-listen the microphone opened again 1.2 s after a task ended,
while the talker's spoken answer could still be playing in the background, so
flitli heard its own voice as a new request (#176). Live.speaking is True
while any line waits or plays, and the always-on microphone stays shut then."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest
from test_voice_speed import _live


def test_speaking_while_a_line_plays_in_the_background(tmp_path, monkeypatch):
    live, _ = _live(tmp_path, monkeypatch)
    release, started = threading.Event(), threading.Event()

    def slow(text, language, hush):
        started.set()
        release.wait(5)

    monkeypatch.setattr(live, "_speak_plain", slow)
    assert not live.speaking
    live._say_line("Chrome khul gaya.", "hi")
    assert live.speaking  # from the moment it is queued, before it plays
    assert started.wait(5)
    assert live.speaking
    release.set()
    deadline = time.monotonic() + 5
    while live.speaking and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not live.speaking


def test_two_lines_keep_it_speaking_until_both_end(tmp_path, monkeypatch):
    live, _ = _live(tmp_path, monkeypatch)
    release = threading.Event()
    played = []

    def slow(text, language, hush):
        played.append(text)
        release.wait(5)

    monkeypatch.setattr(live, "_speak_plain", slow)
    live._say_line("one", "hi")
    live._say_line("two", "hi")
    time.sleep(0.05)
    assert played == ["one"] and live.speaking  # one line at a time
    release.set()
    deadline = time.monotonic() + 5
    while live.speaking and time.monotonic() < deadline:
        time.sleep(0.01)
    assert played == ["one", "two"] and not live.speaking


def test_a_line_that_fails_still_ends(tmp_path, monkeypatch):
    live, _ = _live(tmp_path, monkeypatch)

    def broken(text, language, hush):
        raise OSError("no speaker")

    monkeypatch.setattr(live, "_speak_plain", broken)
    live._say_line("x", "hi")
    deadline = time.monotonic() + 5
    while live.speaking and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not live.speaking


def test_interruption_invalidates_waiting_lines(tmp_path, monkeypatch):
    live, _ = _live(tmp_path, monkeypatch)
    started, interrupted = threading.Event(), threading.Event()
    played = []

    def speak(text, language, hush):
        played.append(text)
        if text == "first":
            started.set()
            if hush.wait(2):
                interrupted.set()

    monkeypatch.setattr(live, "_speak_plain", speak)
    live._say_line("first", "hi")
    assert started.wait(2)
    live._say_line("old queued reply", "hi")
    live._discard_lines()
    assert interrupted.wait(2)
    live._say_line("new reply", "hi")
    deadline = time.monotonic() + 3
    while live.speaking and time.monotonic() < deadline:
        time.sleep(0.01)
    assert played == ["first", "new reply"] and not live.speaking


def test_the_talkers_own_voice_counts_too(tmp_path, monkeypatch):
    from flitli.voice.reply_audio import ReplyAudio

    live, _ = _live(tmp_path, monkeypatch)
    live.speak_enabled = True
    release = threading.Event()
    monkeypatch.setattr(live, "_speak_own", lambda reply, text, hush: release.wait(5))
    reply = ReplyAudio(24000)
    reply.add(b"\0\0" * 2400)
    live._reply_started(reply)
    assert live.speaking
    release.set()
    deadline = time.monotonic() + 5
    while live.speaking and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not live.speaking


# ------------------------------------------------------------ the always-on microphone
def bar(speaking: bool, since: float = 10.0):
    pytest.importorskip("tkinter")
    return SimpleNamespace(
        live=SimpleNamespace(busy=False, speaking=speaking), kind="done", always_listen=True,
        recorder=None, answer_rec=None, entry_win=None, ear_stream=None, ear=None,
        last_work=time.monotonic() - since, events=SimpleNamespace(put=lambda e: None))


def tick(ui, monkeypatch):
    from flitli import overlay
    from flitli.voice import mic

    opened = []
    monkeypatch.setattr(mic, "EarStream", lambda ear, cb: opened.append(ear) or "stream")
    overlay.Overlay._ear_tick(ui)
    return opened


def test_the_microphone_stays_shut_while_flitli_speaks(monkeypatch):
    ui = bar(speaking=True)
    assert tick(ui, monkeypatch) == [] and ui.ear_stream is None
    assert time.monotonic() - ui.last_work < 1  # the rest starts again when it stops speaking


def test_the_microphone_opens_once_flitli_is_quiet(monkeypatch):
    ui = bar(speaking=False)
    assert tick(ui, monkeypatch) and ui.ear_stream == "stream"


def test_session_reopens_after_speech_and_stops_with_shortcut(monkeypatch):
    pytest.importorskip("tkinter")
    from flitli import overlay
    from unittest.mock import Mock

    ui = bar(speaking=False)
    ui.kind = "speaking"
    ui._set = lambda kind: setattr(ui, "kind", kind)
    assert tick(ui, monkeypatch) and ui.kind == "idle"
    stream = ui.ear_stream = Mock()
    ui.annotation = None
    ui.listen_var = Mock()
    ui.listen_var.get.return_value = False
    ui._say = Mock()
    ui._toggle_listen = lambda: overlay.Overlay._toggle_listen(ui)
    overlay.Overlay._toggle_session(ui)
    ui.listen_var.set.assert_called_once_with(False)
    assert not tick(ui, monkeypatch) and ui.ear_stream is None
    stream.close.assert_called_once()


def test_shortcut_requires_all_three_keys(monkeypatch):
    pytest.importorskip("tkinter")
    from flitli import overlay

    pressed = {0x11, ord("P")}
    monkeypatch.setattr(overlay, "key_down", pressed.__contains__)
    monkeypatch.setattr(overlay.sys, "platform", "win32")
    assert not overlay.shortcut_down()
    pressed.add(ord("K"))
    assert overlay.shortcut_down()


def test_a_sound_caught_while_flitli_speaks_is_dropped(monkeypatch):
    pytest.importorskip("tkinter")
    from flitli import overlay

    started = []
    ui = SimpleNamespace(live=SimpleNamespace(busy=False, speaking=True, start_audio=lambda *a, **k: started.append(a)),
                         recorder=None, always_listen=True)
    overlay.Overlay._ear_heard(ui, b"\0\0" * 100)
    assert started == []
