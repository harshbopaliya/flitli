"""Most spoken turns said "I didn't catch that" (#166): Gemini Live sends the
transcript of what the person said "independently of the other server messages
and there is no guaranteed ordering" (Google's Live API reference), so it can
come after the turn's toolCall or turnComplete. flitli waits a moment for it,
never reads a late one as the next turn's words, lets the always-on microphone
drop a sound with no words quietly, and says places by short names, not paths.
Offline: a fake server that sends each message after a set delay."""

from __future__ import annotations

import asyncio
import json

import pytest
from test_lanes import SlowModel, laned
from test_live_session import first_words
from test_voice_layer import _starts_turn

from flitli.lanes import Call
from flitli.voice import gemini_live
from flitli.voice.gemini_live import GeminiLiveSession
from flitli.voice.session import Heard
from flitli.voice.spoken_paths import short_name, speakable
from flitli.voice.talker import GeminiLiveTalker

PCM = b"\0\0" * 1600


class TimedSocket:
    """A Gemini Live server whose answers to each turn come `delay` seconds
    after that turn starts: [(delay, message), ...] per turn, the first for setup."""

    def __init__(self, turns):
        self.turns, self.queue, self.sent = [list(t) for t in turns], [], []

    async def send(self, raw):
        msg = json.loads(raw)
        self.sent.append(msg)
        if _starts_turn(msg) and self.turns:
            now = asyncio.get_running_loop().time()
            self.queue.extend((now + delay, json.dumps(m)) for delay, m in self.turns.pop(0))
            self.queue.sort(key=lambda x: x[0])

    async def recv(self):
        if not self.queue:
            await asyncio.sleep(3600)
        at, raw = self.queue[0]
        wait = at - asyncio.get_running_loop().time()
        if wait > 0:
            await asyncio.sleep(wait)
        self.queue.remove((at, raw))
        return raw

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


SETUP = [(0, {"setupComplete": {}})]
CALL = {"toolCall": {"functionCalls": [{"id": "f1", "name": "do_task", "args": {"brief": "Open Chrome"}}]}}


def said(text):
    return {"serverContent": {"inputTranscription": {"text": text, "languageCode": "hi-IN"}}}


def reply(text):
    return {"serverContent": {"outputTranscription": {"text": text}}}


DONE = {"serverContent": {"turnComplete": True}}


def talker(ws):
    return GeminiLiveTalker("key", language="hi", connect=lambda key: ws)


def run(t, *turns):
    async def go():
        await t.open()
        out = []
        for pause, turn in turns:
            await asyncio.sleep(pause)
            out.append(await turn(t))
        await t.close()
        return out

    return asyncio.run(go())


def hear(t):
    return t.hear(PCM)


def test_a_transcript_that_comes_after_the_tool_call_is_still_heard():
    ws = TimedSocket([SETUP, [(0.01, reply("Theek hai.")), (0.02, CALL), (0.3, said("chrome kholo"))]])
    heard, = run(talker(ws), (0, hear))
    assert heard.text == "chrome kholo" and heard.language == "hi"
    assert heard.calls == [Call("do_task", {"brief": "Open Chrome"}, "f1")]


def test_a_transcript_that_comes_after_turn_complete_is_still_heard():
    ws = TimedSocket([SETUP, [(0.01, reply("Haan.")), (0.02, DONE), (0.25, said("kya chal raha hai"))]])
    heard, = run(talker(ws), (0, hear))
    assert heard.text == "kya chal raha hai" and heard.reply == "Haan."


def test_the_session_also_waits_for_a_late_transcript():
    ws = TimedSocket([SETUP, [(0.01, reply("OK")), (0.02, DONE), (0.2, said("ruko"))]])
    s = GeminiLiveSession("key", language="hi", connect=lambda key: ws)
    heard, = run(s, (0, hear))
    assert heard.text == "ruko" and heard.reply == "OK"


def test_a_transcript_in_pieces_is_joined():
    ws = TimedSocket([SETUP, [(0.01, DONE), (0.1, said("chrome ")), (0.2, said("kholo"))]])
    heard, = run(talker(ws), (0, hear))
    assert heard.text == "chrome kholo"


def test_a_transcript_in_time_costs_no_wait():
    ws = TimedSocket([SETUP, [(0.01, said("chrome kholo")), (0.02, CALL)]])

    async def timed(t):
        start = asyncio.get_running_loop().time()
        heard = await t.hear(PCM)
        return heard, asyncio.get_running_loop().time() - start

    (heard, took), = run(talker(ws), (0, timed))
    assert heard.text == "chrome kholo" and took < 0.5


def test_a_very_late_transcript_is_not_read_as_the_next_turn(monkeypatch):
    monkeypatch.setattr(gemini_live, "GRACE_S", 0.15)
    ws = TimedSocket([SETUP,
                      [(0.01, DONE), (0.4, said("pehli baat"))],  # past the wait: lost for this turn
                      [(0.01, said("doosri baat")), (0.02, DONE)]])
    first, second = run(talker(ws), (0, hear), (0.6, hear))
    assert first.text == ""
    assert second.text == "doosri baat"  # not "pehli baatdoosri baat"


def test_no_transcript_at_all_gives_up_after_the_wait(monkeypatch):
    monkeypatch.setattr(gemini_live, "GRACE_S", 0.2)
    ws = TimedSocket([SETUP, [(0.01, DONE)]])
    heard, = run(talker(ws), (0, hear))
    assert heard.text == "" and heard.calls == []


def test_typed_turns_and_tool_results_do_not_wait():
    ws = TimedSocket([SETUP, [(0.01, reply("Ho gaya.")), (0.02, DONE)]])

    async def timed(t):
        start = asyncio.get_running_loop().time()
        heard = await t.say("kya hua?")
        return heard, asyncio.get_running_loop().time() - start

    (heard, took), = run(talker(ws), (0, timed))
    assert heard.text == "kya hua?" and heard.reply == "Ho gaya." and took < 0.5


def test_go_away_while_waiting_is_remembered():
    ws = TimedSocket([SETUP, [(0.01, DONE), (0.05, {"goAway": {"timeLeft": "10s"}}), (0.1, said("haan"))]])
    t = talker(ws)
    heard, = run(t, (0, hear))
    assert heard.text == "haan" and t.expired


# ---------------------------------------------------------------- Live
def test_a_talker_that_called_a_tool_without_a_transcript_still_does_the_task(tmp_path, monkeypatch):
    model = SlowModel(replies=['write "a.txt" <<EOF\nx\nEOF', 'done "a.txt bana di"'])
    model.ready.set()
    live, events, made, spoken = laned(tmp_path, monkeypatch, model, [
        Heard("", "hi", reply="Theek hai.", calls=[Call("do_task", {"brief": "Create a.txt containing x"}, "c1")]),
        Heard("", reply=""),
    ])
    live.work(pcm=first_words())
    assert not any(e[:3] == ("state", "error", "I didn't catch that") for e in events)
    assert model.seen[0][1].content.startswith("Create a.txt containing x")
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "x\n"
    live.stop()


def test_the_always_on_microphone_drops_a_sound_with_no_words_quietly(tmp_path, monkeypatch):
    live, events, made, spoken = laned(tmp_path, monkeypatch, SlowModel(replies=[]), [Heard("", reply="")] * 3)
    live.by_ear = True
    for _ in range(3):
        live.work(pcm=first_words())
    assert not any(e[:2] == ("state", "error") for e in events)
    assert ("state", "done", "", "nothing heard") in events
    assert live._lane != "sarvam"  # noise is no reason to change talkers
    live.stop()


def test_a_click_with_no_words_still_says_so(tmp_path, monkeypatch):
    live, events, made, spoken = laned(tmp_path, monkeypatch, SlowModel(replies=[]), [Heard("", reply="")])
    live.work(pcm=first_words())
    assert ("state", "error", "I didn't catch that", "Click the mic and try again") in events
    live.stop()


def test_start_audio_marks_where_the_sound_came_from(tmp_path, monkeypatch):
    live, events, made, spoken = laned(tmp_path, monkeypatch, SlowModel(replies=[]), [])
    monkeypatch.setattr(live, "_start", lambda fn: None)
    live.start_audio(b"", 16000, by_ear=True)
    assert live.by_ear
    live.start_audio(b"", 16000)
    assert not live.by_ear


# ---------------------------------------------------------------- spoken paths
HOME = r"C:\Users\harsh"
THERE = {r"C:\code playground\project_india\flitli\Demo 2", r"C:\Users\harsh\Desktop\Demo 2"}


@pytest.mark.parametrize("text,spoken", [
    (r"Created C:\code playground\project_india\flitli\Demo 2 for you.", "Created Demo 2 in the flitli folder for you."),
    (r"Saved C:\Users\harsh\Desktop\notes.txt", "Saved notes.txt on your Desktop"),
    (r"Opened C:\Users\harsh\Desktop\Demo 2 in VS Code", "Opened Demo 2 on your Desktop in VS Code"),
    (r"It is in C:\Users\harsh\Documents.", "It is in your Documents folder."),
    (r'Opened "C:\Users\harsh\Downloads\my file.pdf" now', "Opened my file.pdf in your Downloads folder now"),
    (r"Opened `C:\Users\harsh\Downloads\a.pdf`.", "Opened a.pdf in your Downloads folder."),
    ("Wrote C:/code playground/x/main.py", "Wrote main.py in the x folder"),
    ("Look in ~/Desktop/x.txt", "Look in x.txt on your Desktop"),
    (r"Use D:\games\run.exe", "Use run.exe in the games folder"),
    ("See https://example.com/a/b/c for more", "See https://example.com/a/b/c for more"),
    ("and/or, 3/4, 1/2/3 stay as they are", "and/or, 3/4, 1/2/3 stay as they are"),
    ("Main file bana raha hoon.", "Main file bana raha hoon."),
])
def test_paths_are_said_by_short_name(text, spoken):
    assert speakable(text, home=HOME, exists=lambda p: p in THERE) == spoken


def test_short_names():
    assert short_name(r"C:\Users\harsh", HOME) == "your home folder"
    assert short_name(r"C:\Users\harsh\Desktop", HOME) == "your Desktop"
    assert short_name(r"C:\Users\harsh\Desktop\Demo", HOME) == "Demo on your Desktop"
    assert short_name("C:\\", HOME) == "the C drive"
    assert short_name(r"C:\Demo", HOME) == "Demo on the C drive"


def test_what_is_spoken_has_no_full_path(monkeypatch):
    from flitli.voice import tts

    played = []
    monkeypatch.setattr(tts, "_voice", lambda language, config: lambda text: played.append(text) or b"")
    monkeypatch.setattr(tts, "play", lambda wav: None)
    spoken = tts.say(r"Demo 2 bana diya: C:\code playground\project_india\flitli\Demo2 mein.", "hi", None)
    assert played and all("C:" not in p and "\\" not in p for p in played)
    assert "Demo2 in the flitli folder" in spoken.text


def test_the_talker_is_told_to_say_short_names():
    from flitli.lanes import instruction
    from flitli.voice.session import instruction as session_instruction

    assert "never a full" in instruction("hi") and "never a full path" in session_instruction("hi")
