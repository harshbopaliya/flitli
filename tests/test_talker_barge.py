"""Speaking over the talker's answer stops it, and what was said is the next
request (#178), as it already was for the doer's own lines. While a task runs
in the foreground the microphone goes to the talker instead, so nobody listens
over its lines then. Offline: a fake microphone and a fake speaker."""

from __future__ import annotations

import threading
import time

from test_barge import RATE, mix, pcm, room, speech

from flitli.config import load
from flitli.live import Live
from flitli.voice import tts
from flitli.voice.reply_audio import ReplyAudio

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


def test_no_listening_while_a_task_runs_or_with_barge_in_off(tmp_path, monkeypatch):
    played, calls = [], []
    monkeypatch.setattr(tts, "say", lambda text, language, config, stop=None, echo=None: played.append(text)
                        or tts.Spoken(text, text))
    monkeypatch.setattr(tts, "can_say", lambda language, cfg: True)
    live, _ = make(tmp_path, talking(calls))
    live._task = object()  # a task runs in the foreground: the talker hears the microphone
    live._speak_plain("Kaam chal raha hai.", "hi")
    live._task = None
    off, _ = make(tmp_path, talking(calls), barge_in=False)
    off._speak_plain("Ho gaya.", "hi")
    assert played == ["Kaam chal raha hai.", "Ho gaya."] and calls == []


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
