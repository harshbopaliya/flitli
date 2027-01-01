"""One voice for every line, and lines said to their end. In a recorded demo
Gemini Live answered in a woman's voice and Sarvam read the results in a
man's; "Opening new Exc-" stopped in the middle of a word because the tool
call came while Gemini was still talking; and "can you open YouTube" misheard
as "YouTube par hi sab" searched for those words and said "Google". Offline."""

from __future__ import annotations

import asyncio
import threading

import pytest
from test_lanes import FakeTalker
from test_talker_lanes import live_with
from test_talker_voice import FakePlayer, eventually, gemini_audio, tone
from test_voice_layer import FakeSocket

from flitli import languages
from flitli.screen import instant
from flitli.screen.reflex import match
from flitli.voice import tts
from flitli.voice.audio import to_wav
from flitli.voice.reply_audio import Revoiced
from flitli.voice.session import Heard
from flitli.voice.talker import GeminiLiveTalker


def said(text: str) -> dict:
    return {"serverContent": {"outputTranscription": {"text": text}}}


CALL = {"toolCall": {"functionCalls": [{"id": "f1", "name": "do_task", "args": {"brief": "Open Excel"}}]}}
DONE = {"serverContent": {"turnComplete": True}}


class TalksOn(FakeSocket):
    """As measured on the real server: its line goes on after the tool call, before any answer to the call."""

    async def send(self, raw):
        await super().send(raw)
        if "setup" not in self.sent[-1]:
            self.replies, self.pending = self.replies + self.pending, []


def ask(messages, **attrs):
    ws = TalksOn([{"setupComplete": {}}, *messages])
    t = GeminiLiveTalker("key", language="en", connect=lambda key: ws)
    for name, value in attrs.items():
        setattr(t, name, value)

    async def go():
        await t.open()
        return await t.say("open a new excel")

    return asyncio.run(go()), ws


# ------------------------------------------------------------ the line is said to its end
def test_a_line_goes_on_after_the_tool_call_in_the_middle_of_it():
    heard, ws = ask([said("Opening Excel and "), CALL, said("writing numbers."), DONE], own_voice=False)
    assert heard.reply == "Opening Excel and writing numbers." and heard.calls[0].name == "do_task"
    assert len(ws.replies) == 1  # the line is complete: the doer doesn't wait for the turn to end


def test_its_own_voice_goes_on_after_the_tool_call_too():
    heard, _ = ask([gemini_audio(tone(100, 1000)), said("Opening "), CALL, gemini_audio(tone(100, 2000)), said("Excel."), DONE])
    assert heard.audio.pcm() == tone(100, 1000) + tone(100, 2000) and heard.reply == "Opening Excel."


def test_a_tool_call_with_nothing_said_starts_at_once():
    heard, ws = ask([CALL, said("Opening Excel."), DONE])
    assert heard.calls and heard.reply == "" and len(ws.replies) == 2


# ------------------------------------------------------------ one voice
def test_the_words_are_made_in_our_voice_a_sentence_at_a_time():
    made: list[str] = []

    def make(text):
        made.append(text)
        return tone(40, len(made)), 24000

    started: list = []
    heard, _ = ask([gemini_audio(tone(100)), said("Theek hai. Excel "), gemini_audio(tone(100)), said("khol raha hoon."), DONE],
                   revoice=make, on_audio=started.append)
    assert isinstance(heard.audio, Revoiced) and started == [heard.audio]
    assert heard.audio.wait(5) and made == ["Theek hai.", "Excel khol raha hoon."]
    assert heard.audio.pcm() == tone(40, 1) + tone(40, 2)  # none of Gemini's own audio


def test_a_failing_voice_ends_the_reply_and_a_cancelled_one_makes_no_more():
    def fail(text):
        raise RuntimeError("no network")

    r = Revoiced(fail)
    r.write("Hello there.")
    assert r.wait(5) and not r.has_audio
    gate, made = threading.Event(), []

    def slow(text):
        made.append(text)
        gate.wait(5)
        return tone(20), 24000

    r = Revoiced(slow)
    r.write("One line. Another line. ")
    assert eventually(lambda: made)
    r.cancel()
    gate.set()
    r._thread.join(5)
    assert len(made) == 1


def live_in(monkeypatch, tmp_path, ws, layer: str):
    talker = GeminiLiveTalker("key", language="hi", connect=lambda key: ws)
    live, events, _ = live_with(monkeypatch, tmp_path, {"gemini-live": talker, "sarvam": FakeTalker([])}, speak=True)
    live.cfg.voice_layer = layer
    return live, talker


@pytest.mark.parametrize("layer, own", [("sarvam", False), ("gemini-live", True)])
def test_live_uses_the_talkers_own_voice_only_when_every_line_is_read_in_it(monkeypatch, tmp_path, layer, own):
    ws = FakeSocket([{"setupComplete": {}}, gemini_audio(tone(100, 9)), said("Namaste!"), DONE])
    live, talker = live_in(monkeypatch, tmp_path, ws, layer)
    monkeypatch.setattr(tts, "make", lambda text, language, cfg: to_wav(tone(50, 5), 24000))
    player = FakePlayer()
    monkeypatch.setattr(tts, "play_reply", player)
    monkeypatch.setattr(tts, "say", lambda *a, **k: pytest.fail("the line is not read twice"))
    live.work(text="namaste")
    assert eventually(lambda: player.played == [tone(100, 9) if own else tone(50, 5)])
    live.stop()


@pytest.mark.parametrize("talking", [True, False])
def test_an_instant_action_is_announced_once(monkeypatch, tmp_path, talking):
    live, _, _ = live_with(monkeypatch, tmp_path, {"gemini-live": FakeTalker([]), "sarvam": FakeTalker([])}, speak=True)
    live.screen = True
    lines: list[str] = []
    monkeypatch.setattr(live, "_say_line", lambda text, language, audio=None: lines.append(text))
    monkeypatch.setattr(instant, "do", lambda action, target="": instant.Result(True, "Opened YouTube in Edge", [], 1.0))
    audio = Revoiced(lambda text: (tone(20), 24000))
    if talking:
        audio.claim()
    live._heard_turn = Heard("open youtube", "en", reply="Opening YouTube.", audio=audio)
    live._do("open youtube", "en")
    assert len(lines) == (0 if talking else 1) and audio.cancelled is not talking


# ------------------------------------------------------------ what was heard
@pytest.mark.parametrize("text", ["YouTube पर ही सब", "YouTube par hi sab", "Google par search karo", "YouTube पर"])
def test_grammar_after_a_sites_name_is_not_a_search(text):
    assert match(text) is None


@pytest.mark.parametrize("text, action, target", [
    ("YouTube par A R Rahman songs search karo", "youtube_search", "a r rahman songs"),
    ("google par mausam search karo", "web_search", "mausam"),
    ("google maps api", "web_search", "maps api"),
    ("શું તમે YouTube ખોલી શકો?", "open_site", "youtube"),
])
def test_real_searches_and_sites_still_work(text, action, target):
    r = match(text)
    assert (r.action, r.target) == (action, target)


def test_a_youtube_search_says_youtube():
    for code in languages.SEARCHING:
        google, youtube = languages.searching("x", code), languages.searching("x", code, youtube=True)
        assert youtube != google, code
    assert languages.searching("गाने", "hi", youtube=True) == "यूट्यूब पर गाने खोज रहा हूँ"
