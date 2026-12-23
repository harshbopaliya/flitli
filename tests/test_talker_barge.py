"""Speaking over the talker's answer stops it, and what was said is the next
request (#178), as it already was for the doer's own lines. While a task runs
in the foreground the microphone goes to the talker instead, so nobody listens
over its lines then. Offline: a fake microphone and a fake speaker."""

from __future__ import annotations

import threading
import time

import pytest
from test_barge import RATE, mix, pcm, room, speech

from flitli.config import load
from flitli.live import Live
from flitli.voice import tts
from flitli.voice.reply_audio import ReplyAudio
from flitli.voice.stt import Transcript

TALK = pcm(mix((0, room(3.0, -66, seed=24)), (0.4, speech(0.8, -24, seed=25))))


def talking(calls):
    def overhear(cut, until):  # the person talks over the line
        calls.append(cut)
        for i in range(0, len(TALK), RATE // 10):
            cut.feed(TALK[i: i + RATE // 10])
            if cut.finished():
                return

    return overhear


def quiet(calls):
    def overhear(cut, until):
        calls.append(cut)
        until.wait(10)

    return overhear


def make(tmp_path, overhear, barge_in=True):
    cfg = load(None, provider="fake", stt="fake:unused")
    events: list[tuple] = []
    live = Live(cfg, events.append, speak=True, cwd=str(tmp_path), screen=False, overhear=overhear, barge_in=barge_in)
    return live, events


def playing(monkeypatch, played):
    def say(text, language, config, stop=None, echo=None):  # plays until stopped (or 2 s)
        played.append(text)
        stopped = stop.wait(2)
        return tts.Spoken(text, "" if stopped else text, cut=stopped)

    monkeypatch.setattr(tts, "say", say)
    monkeypatch.setattr(tts, "can_say", lambda language, cfg: True)


def test_speaking_over_a_talker_line_stops_it_and_is_the_next_request(tmp_path, monkeypatch):
    played, calls, started = [], [], []
    playing(monkeypatch, played)
    live, events = make(tmp_path, talking(calls))
    monkeypatch.setattr(live, "start_audio", lambda audio, rate, by_ear=False: started.append(audio))
    begun = time.monotonic()
    live._speak_plain("Chrome khul gaya hai, aur kuch?", "hi")
    assert time.monotonic() - begun < 1.9  # cut, not played to its end
    assert played == ["Chrome khul gaya hai, aur kuch?"] and len(calls) == 1
    assert started and len(started[0]) > RATE  # what they said, from before they started
    assert ("state", "listening", "", "") in events


def cut_then_whole(monkeypatch, played):
    """A speaker whose first line is cut after two words when `stop` is set."""
    def say(text, language, config, stop=None, echo=None):
        played.append(text)
        stopped = stop.wait(2) if echo is not None else stop.is_set()
        return tts.Spoken(text, "Excel khuli" if stopped else text, cut=stopped)

    monkeypatch.setattr(tts, "say", say)
    monkeypatch.setattr(tts, "can_say", lambda language, cfg: True)


LINE = "Excel khuli gayu chhe have. Biju kai karvu chhe?"


@pytest.mark.parametrize("words", ["", "excel khuli gayu chhe"])  # noise, or flitli's own voice coming back
def test_a_sound_without_words_does_not_leave_the_reply_unfinished(tmp_path, monkeypatch, words):
    played, started = [], []
    cut_then_whole(monkeypatch, played)
    live, events = make(tmp_path, talking([]))
    monkeypatch.setattr(live, "start_audio", lambda *a, **k: started.append(a))
    monkeypatch.setattr(live, "_recognise", lambda pcm: Transcript(words, "gu") if words else None)
    live._speak_plain(LINE, "gu")
    assert played == [LINE, LINE] and started == []  # again from the start of the sentence that was cut


def test_the_next_line_in_the_queue_is_still_said_after_a_false_alarm(tmp_path, monkeypatch):
    played = []
    cut_then_whole(monkeypatch, played)
    calls = []
    live, _ = make(tmp_path, lambda cut, until: (talking(calls) if not calls else quiet(calls))(cut, until))
    monkeypatch.setattr(live, "_recognise", lambda pcm: None)
    live._say_line(LINE, "gu")
    live._say_line("Notepad pan khulyu.", "gu")
    deadline = time.monotonic() + 8
    while live.speaking and time.monotonic() < deadline:
        time.sleep(0.02)
    assert played == [LINE, LINE, "Notepad pan khulyu."]


def test_a_stop_during_the_check_keeps_flitli_quiet(tmp_path, monkeypatch):
    played = []
    cut_then_whole(monkeypatch, played)
    live, _ = make(tmp_path, talking([]))
    monkeypatch.setattr(live, "_recognise", lambda pcm: live._stopped.set())
    live._speak_plain(LINE, "gu")
    assert played == [LINE]


def test_the_rest_of_a_cut_line_starts_at_its_sentence():
    text = "Main file bana raha hoon. Phir usko Desktop par rakhunga. Uske baad mail."
    assert tts.Spoken(text, "Main file bana raha hoon. Phir usko", cut=True).rest() == (
        "Phir usko Desktop par rakhunga. Uske baad mail.")
    assert tts.Spoken(text, "", cut=True).rest() == text and tts.Spoken(text, text).rest() == ""


def test_silence_over_a_line_changes_nothing(tmp_path, monkeypatch):
    played, calls, started = [], [], []
    monkeypatch.setattr(tts, "say", lambda text, language, config, stop=None, echo=None: played.append(text)
                        or tts.Spoken(text, text))
    monkeypatch.setattr(tts, "can_say", lambda language, cfg: True)
    live, events = make(tmp_path, quiet(calls))
    monkeypatch.setattr(live, "start_audio", lambda *a, **k: started.append(a))
    live._speak_plain("Ho gaya.", "hi")
    assert played == ["Ho gaya."] and len(calls) == 1 and started == []


def test_the_talkers_own_voice_stops_too(tmp_path, monkeypatch):
    calls, started = [], []
    live, events = make(tmp_path, talking(calls))
    monkeypatch.setattr(live, "start_audio", lambda audio, rate, by_ear=False: started.append(audio))
    seen = {}

    def say_audio(reply, text, stop=None, echo=None):
        seen["echo"] = echo
        stopped = stop.wait(2)
        return tts.Spoken(text, "", cut=stopped)

    monkeypatch.setattr(tts, "say_audio", say_audio)
    reply = ReplyAudio(24000)
    reply.add(b"\0\0" * 2400)
    reply.finish()
    begun = time.monotonic()
    live._speak_own(reply, "Haan, ho gaya.")
    assert time.monotonic() - begun < 1.9 and started and seen["echo"] is not None


def test_listening_while_a_task_runs_but_not_with_barge_in_off(tmp_path, monkeypatch):
    played, calls = [], []
    monkeypatch.setattr(tts, "say", lambda text, language, config, stop=None, echo=None: played.append(text)
                        or tts.Spoken(text, text))
    monkeypatch.setattr(tts, "can_say", lambda language, cfg: True)
    live, _ = make(tmp_path, quiet(calls))
    live._task = object()  # a task runs in the foreground: its own microphone is deaf during a line
    live._speak_plain("Kaam chal raha hai.", "hi")
    live._task = None
    off, _ = make(tmp_path, talking(calls), barge_in=False)
    off._speak_plain("Ho gaya.", "hi")
    assert played == ["Kaam chal raha hai.", "Ho gaya."] and len(calls) == 1


def test_speech_over_a_line_while_the_last_task_ends_comes_next(tmp_path, monkeypatch):
    live, _ = make(tmp_path, quiet([]))
    started = []
    monkeypatch.setattr(live, "start_audio", lambda audio, rate, by_ear=False: started.append(audio))
    busy = threading.Event()
    busy.set()
    monkeypatch.setattr(type(live), "busy", property(lambda self: busy.is_set()))
    live._next_turn(b"\1\0" * 100)
    assert live._pending == b"\1\0" * 100 and started == []  # the worker takes it if it can
    busy.clear()  # the worker ended without taking it
    deadline = time.monotonic() + 3
    while not started and time.monotonic() < deadline:
        time.sleep(0.02)
    assert started == [b"\1\0" * 100] and live._pending == b""


def test_speech_taken_by_the_worker_is_not_started_twice(tmp_path, monkeypatch):
    live, _ = make(tmp_path, quiet([]))
    started = []
    monkeypatch.setattr(live, "start_audio", lambda audio, rate, by_ear=False: started.append(audio))
    busy = threading.Event()
    busy.set()
    monkeypatch.setattr(type(live), "busy", property(lambda self: busy.is_set()))
    live._next_turn(b"\2\0" * 100)
    live._pending = b""  # the worker took it
    busy.clear()
    time.sleep(0.3)
    assert started == []
