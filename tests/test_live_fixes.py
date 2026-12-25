"""Failures seen in a live conversation: the same line said twice, a language
switch not followed, a sound cancelling a task, speech recognition that never
ends, a stop shown as an error, and a stopped task losing its figures.
Offline: fake sockets, fake models and fake talkers."""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import threading

import pytest
from test_lanes import Script, call
from test_live_session import first_words
from test_talker_barge import make as barge_live
from test_talker_barge import talking

from flitli import llm
from flitli.config import load
from flitli.lanes import Call, Lanes, instruction
from flitli.live import Live
from flitli.llm.fake import Fake
from flitli.voice import sarvam_stream, tts
from flitli.voice.sarvam_stream import SarvamStreamSTT, STTTimeout
from flitli.voice.session import Heard
from flitli.voice.stt import FakeSTT, SarvamSTT, Transcript
from flitli.voice.talker import OpenAIRealtimeTalker, SarvamTalker
from flitli.voice.turn_language import turn_language


def states(events):
    return [e for e in events if e[0] == "state"]


def spoken_by(monkeypatch):
    said: list[tuple[str, str]] = []
    monkeypatch.setattr(tts, "can_say", lambda language, cfg: True)
    monkeypatch.setattr(tts, "say", lambda text, language, config, stop=None, echo=None: said.append((text, language)))
    return said


def sarvam(*answers):
    return SarvamTalker(Fake(replies=list(answers)), None)


def answer(say, *calls):
    return json.dumps({"say": say, "calls": [{"name": n, "args": a} for n, a in calls]})


# ------------------------------------------------------------ A: one opening line, one finish line
def test_one_opening_line_and_one_finish_line_with_the_sarvam_talker(tmp_path, monkeypatch):
    said = spoken_by(monkeypatch)
    talker = sarvam(answer("I am opening Excel.", ("do_task", {"brief": "Open Excel"})))

    class STT:
        async def stream(self, pcm, rate, on_partial):
            return Transcript("Open Excel for me", "en")

    talker.stt = STT()
    doer = Fake(replies=['say "Opening Excel now."\nwrite "a.txt" <<EOF\nx\nEOF', 'say "Excel is open."\ndone "Excel is open."'])
    monkeypatch.setattr(llm, "get_task_model", lambda *a, **k: doer)
    events: list[tuple] = []
    live = Live(load(None, provider="fake", stt="fake:x"), events.append, speak=True, cwd=str(tmp_path),
                screen=False, barge_in=False, follow=lambda feed, until: until.wait(10), lanes=True,
                talker=lambda lane=None: talker)
    live.work(pcm=first_words())
    live._line_lock.acquire(timeout=5)
    live._line_lock.release()
    lines = [text for text, _ in said]
    assert lines.count("I am opening Excel.") == 1 and "Opening Excel now." not in lines
    assert lines.count("Excel is open.") == 1
    assert len([x for x in lines if not x.startswith("Making")]) == 2  # (the file's name and place is news, #86)
    assert len(talker.model.seen) == 1  # no second model call for "started"
    assert "do not announce it" in doer.seen[0][0].content
    live.stop()


def test_the_doer_still_announces_when_the_talker_said_nothing(tmp_path):
    from flitli.hands.agent import DoAgent, Hooks

    said: list[str] = []
    doer = Fake(replies=['say "Opening it."\nwrite "a.txt" <<EOF\nx\nEOF\nsay "Still at it."',
                         'write "b.txt" <<EOF\ny\nEOF\ndone "Done."'])
    agent = DoAgent(doer, Hooks(confirm=lambda q: True, say=said.append), str(tmp_path / "data"), cwd=str(tmp_path),
                    announced=lambda: False)
    asyncio.run(agent.run("open it"))
    assert [s for s in said if not s.startswith("Making")] == ["Opening it.", "Done."]


@pytest.mark.parametrize("name,result", [("task_status", "running; latest steps (data): planning"),
                                         ("instant_action", "not done: Excel isn't open"),
                                         ("do_task", "busy: 3 tasks are running")])
def test_follow_ups_with_news_are_still_spoken(name, result):
    script = Script(Heard("x", reply="Looking.", calls=[call(name, action="open_app")]),
                    Heard("", reply="Here is the news."))
    spoken: list[str] = []
    lanes = Lanes(script, speak=lambda text, lang: spoken.append(text))
    lanes.run = lambda c: result
    lanes.said("x")
    opening = [] if name == "task_status" else ["Looking."]  # "I will check" is not said: the answer follows
    assert spoken == [*opening, "Here is the news."] and script.asked[1][0] == "results"


def test_falling_back_to_do_task_does_not_announce_again():
    script = Script(Heard("x", reply="Opening Excel.", calls=[call("instant_action", action="open_app")]),
                    Heard("", reply="Let me open Excel.", calls=[call("do_task", brief="Open Excel")]))
    spoken: list[str] = []
    lanes = Lanes(script, speak=lambda text, lang: spoken.append(text), instant=lambda args: "not done: no such app")
    assert lanes.said("open excel") == "Open Excel"
    assert spoken == ["Opening Excel."] and lanes.told(lanes.started_id)


def test_openai_realtime_asks_for_no_answer_after_the_opening_line():
    sent: list[dict] = []

    class Socket:
        async def send(self, raw):
            sent.append(json.loads(raw))

    talker = OpenAIRealtimeTalker("key")
    talker._socket = lambda: Socket()
    assert asyncio.run(talker.acknowledge([(Call("do_task", {}, "c1"), "started")], True)) is None
    assert [m["type"] for m in sent] == ["conversation.item.create"]


# ------------------------------------------------------------ B: the language follows the person
@pytest.mark.parametrize("text,detected,current,want", [
    ("VS Code kholi sakho", "en", "", "gu"),
    ("Excel kholo", "en", "gu", "gu"),
    ("mujhe Excel dikhao", "en", "gu", "hi"),
    ("ok", "en", "gu", "gu"),
    ("Excel", "en", "gu", "gu"),
    ("VS Code", "en", "gu", "gu"),
    ("ओके", "hi", "gu", "gu"),
    ("please open the calculator", "en", "gu", "en"),
    ("Excel खोलो", "hi", "gu", "hi"),
    ("ఎక్సెల్ తెరవండి", "te", "hi", "te"),
    ("एक्सेल उघडा", "mr", "gu", "mr"),
])
def test_turn_language(text, detected, current, want):
    assert turn_language(text, detected, current) == want


def test_a_language_set_by_hand_wins():
    assert turn_language("please open the calculator", "en", "gu", "ta") == "ta"


def test_a_switch_mid_conversation_reaches_the_talker_the_doer_and_the_voice(tmp_path, monkeypatch):
    said = spoken_by(monkeypatch)
    talker = sarvam(answer("ठीक है।"), answer("સારું."), answer("સારું."))
    heard = [Transcript("Excel खोल दो", "hi"), Transcript("Excel kholi sakho", "en"), Transcript("ok", "en")]

    class STT:
        async def stream(self, pcm, rate, on_partial):
            return heard.pop(0)

    talker.stt = STT()
    events: list[tuple] = []
    live = Live(load(None, provider="fake", stt="fake:x", talker="sarvam"), events.append, speak=True,
                cwd=str(tmp_path), screen=False, barge_in=False, lanes=True, talker=lambda lane=None: talker)
    monkeypatch.setattr(live, "_reflex", lambda task: False)
    for _ in range(3):
        live.work(pcm=first_words())
        live._line_lock.acquire(timeout=5)
        live._line_lock.release()
    systems = [seen[0].content for seen in talker.model.seen]
    assert ["in Hindi," in s for s in systems] == [True, False, False]
    assert "in Gujarati," in systems[1] and "in Gujarati," in systems[2]  # "ok" switches nothing back
    assert live._lanes.language == "gu" and said[-1][1] == "gu"
    live.stop()


def test_the_doer_is_told_when_the_language_changes_mid_task(tmp_path):
    from flitli.hands.agent import DoAgent, Hooks

    now = [""]
    doer = Fake(replies=['write "a.txt" <<EOF\nx\nEOF', 'done "ok"'])
    agent = DoAgent(doer, Hooks(confirm=lambda q: True, say=lambda s: None, log=lambda s: now.__setitem__(0, "gu"),
                                language=lambda: now[0]),
                    str(tmp_path / "data"), language="hi", cwd=str(tmp_path))
    asyncio.run(agent.run("a.txt banao"))
    assert "speaks Gujarati" not in doer.seen[0][-1].content and "speaks Gujarati" in doer.seen[1][-1].content


# ------------------------------------------------------------ C: a sound is not an interruption
@pytest.mark.parametrize("words,final", [("", True), ("", False), ("aur ek kaam", True), ("ruko", False)])
def test_speech_over_a_reply_counts_only_when_it_has_words(tmp_path, monkeypatch, words, final):
    monkeypatch.setattr(tts, "can_say", lambda language, cfg: True)
    line = "Ho gaya." if final else "Bana raha hoon."
    playing = threading.Event()

    def say(text, language, config, stop=None, echo=None):
        if text != line or calls:
            return tts.Spoken(text, text)
        playing.set()
        return tts.Spoken(text, "", cut=stop.wait(10))

    monkeypatch.setattr(tts, "say", say)
    calls: list = []
    loud = talking(calls)

    def overhear(cut, until):  # the person makes a sound while `line` plays, once
        while not until.is_set() and not playing.wait(0.01):
            pass
        if playing.is_set() and not calls:
            loud(cut, until)
        else:
            until.wait(10)

    models = [Fake(replies=['say "Bana raha hoon."\nwrite "a.txt" <<EOF\nx\nEOF\ndone "Ho gaya."']),
              Fake(replies=['done "second"'])]
    monkeypatch.setattr(llm, "get_task_model", lambda *a, **k: models.pop(0))
    events: list[tuple] = []
    live = Live(load(None, provider="fake", stt=f"fake:{words}"), events.append, speak=True, cwd=str(tmp_path),
                screen=False, overhear=overhear, barge_in=True)
    live.work(text="a.txt banao")
    finals = [e[2] for e in states(events) if e[1] in ("done", "error", "idle")]
    assert calls, "the reply was talked over"
    if not words:  # a sound: the task goes on and ends as it did, nothing else happens
        assert (tmp_path / "a.txt").exists() and finals == ["Ho gaya."]
        assert not [e for e in events if e[0] == "heard" and e[1] != "a.txt banao"]
    elif final:  # the task was done already: it stays done, then the next one runs
        assert finals == ["Ho gaya.", "second"]
    else:  # real words stop the task before its next step
        assert not (tmp_path / "a.txt").exists() and ("heard", "ruko") in events and finals[-1] == "second"


def test_noise_over_a_talker_line_is_let_go_quietly(tmp_path, monkeypatch):
    live, events = barge_live(tmp_path, talking([]))
    started: list = []
    monkeypatch.setattr(live, "start_audio", lambda audio, rate, by_ear=False: started.append(by_ear))
    live._next_turn(b"\1\0" * 100)
    assert started == [True]


def test_noise_over_a_question_does_not_answer_no(tmp_path):
    live = Live(load(None, provider="fake", stt="fake:"), lambda e: None, speak=False, cwd=str(tmp_path), screen=False)
    live._hear_answer(b"\1\0" * 1600)
    assert not live._answer.is_set()


# ------------------------------------------------------------ D: recognition is bounded
class Dead:
    """A connection that takes audio and never answers, and never closes cleanly."""

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await asyncio.sleep(30)

    async def send(self, data):
        pass

    async def recv(self):
        await asyncio.sleep(30)


@pytest.fixture
def quick(monkeypatch):
    for name, value in (("TOTAL_S", 0.3), ("FINAL_S", 0.1), ("WAIT_S", 5.0)):
        monkeypatch.setattr(sarvam_stream, name, value)


async def blocks():
    yield bytes(3200)


def test_the_retry_shares_the_time_limit(quick, monkeypatch):
    async def slow(self, pcm, rate=16000):
        await asyncio.sleep(30)

    monkeypatch.setattr(SarvamSTT, "transcribe", slow)
    stt = SarvamStreamSTT("key", connect=lambda *a: Dead())

    async def go():
        began = asyncio.get_running_loop().time()
        with pytest.raises(STTTimeout, match="say that again"):
            await stt.realtime(blocks())
        return asyncio.get_running_loop().time() - began

    assert asyncio.run(go()) < 2
    assert stt.retried


def test_recorded_audio_is_bounded_too(quick):
    stt = SarvamStreamSTT("key", connect=lambda *a: Dead())
    with pytest.raises(STTTimeout):
        asyncio.run(asyncio.wait_for(stt.stream(bytes(32000)), 3))


def test_a_long_recording_is_not_cut_off_while_they_speak(quick):
    class Socket(Dead):
        def __init__(self):
            self.ended = asyncio.Event()

        async def __aexit__(self, *exc):
            pass

        async def send(self, data):
            if isinstance(data, str) and "speech_end" in data:
                self.ended.set()

        async def recv(self):
            await self.ended.wait()
            self.ended.clear()
            return json.dumps({"event": "transcript.final", "text": "a long sentence"})

    async def speaking():
        for _ in range(5):
            await asyncio.sleep(0.1)  # longer in all than the limit after speech
            yield bytes(3200)

    async def go():
        return await SarvamStreamSTT("key", connect=lambda *a: Socket()).realtime(speaking())

    assert asyncio.run(go()).text == "a long sentence"


def test_a_timeout_is_a_short_request_to_repeat(tmp_path, monkeypatch):
    async def never(self, pcm, rate=16000):
        raise STTTimeout(sarvam_stream.REPEAT)

    monkeypatch.setattr(FakeSTT, "transcribe", never)
    events: list[tuple] = []
    live = Live(load(None, provider="fake", stt="fake:x"), events.append, speak=False, cwd=str(tmp_path), screen=False)
    live.work(pcm=first_words())
    assert states(events)[-1][1:] == ("error", "Please say that again", sarvam_stream.REPEAT)


# ------------------------------------------------------------ E: a stop is not an error
@pytest.mark.parametrize("error", [asyncio.CancelledError, concurrent.futures.CancelledError])
def test_cancelled_shows_as_stopped(tmp_path, monkeypatch, error):
    async def cancelled(self, pcm, rate=16000):
        raise error()

    monkeypatch.setattr(FakeSTT, "transcribe", cancelled)
    events: list[tuple] = []
    live = Live(load(None, provider="fake", stt="fake:x"), events.append, speak=False, cwd=str(tmp_path), screen=False)
    live.work(pcm=first_words())
    assert states(events)[-1][1:3] == ("idle", "Stopped")
    assert not [e for e in states(events) if e[1] == "error"]


# ------------------------------------------------------------ F: the figures are kept
class Counting(Fake):
    """Uses tokens, then does as told on its second call."""

    def __init__(self, then):
        super().__init__(replies=['write "a.txt" <<EOF\nx\nEOF'])
        self.then, self.asked = then, 0

    async def stream(self, messages, max_tokens=1500):
        self.asked += 1
        self.usage.input_tokens, self.usage.output_tokens = 100, 10
        if self.asked == 2:
            await self.then()
        yield self.replies[0]


@pytest.mark.parametrize("ending", ["stopped", "failed"])
def test_a_task_cut_short_keeps_its_figures(tmp_path, monkeypatch, ending):
    events: list[tuple] = []
    live = Live(load(None, provider="fake", stt="fake:make a.txt"), events.append, speak=False, cwd=str(tmp_path),
                screen=False)

    async def then():
        if ending == "failed":
            raise RuntimeError("connection lost")
        live.stop()
        await asyncio.sleep(10)

    monkeypatch.setattr(llm, "get_task_model", lambda *a, **k: Counting(then))
    live.work(pcm=first_words())
    out = live.turn.doer
    assert out.steps and out.model_calls == 2 and out.input_tokens == 200 and out.output_tokens == 20
    assert out.stt_seconds > 0 and out.model_ms > 0 and not out.done
    assert states(events)[-1][1] == ("error" if ending == "failed" else "idle")


# ------------------------------------------------------------ G: opening apps
def test_an_app_that_would_not_open_goes_to_the_agent(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from flitli.screen import instant, reflex

    monkeypatch.setattr(reflex, "match", lambda task: SimpleNamespace(kind="instant", action="open_app",
                                                                      target="excel", why="Open Excel"))
    monkeypatch.setattr(instant, "do", lambda action, target: SimpleNamespace(ok=False, said="no", ms=1))
    live = Live(load(None, provider="fake"), lambda e: None, speak=False, cwd=str(tmp_path))
    assert live._reflex("open excel") is False


def test_the_talker_is_told_how_to_open_apps():
    text = instruction()
    assert "open_app" in text and "'not done'" in text and "gas code" in text


@pytest.mark.parametrize("slow", [True, False])
def test_slow_internet_gets_longer_to_answer(quick, monkeypatch, slow):
    """The final transcript comes 0.2 s after the usual limit (0.1 s): kept only on a slow connection."""
    monkeypatch.setattr(sarvam_stream, "SLOW_CONNECT_S", 0.05)
    monkeypatch.setattr(sarvam_stream, "SLOW_TIMES", 10)

    class Socket(Dead):
        def __init__(self):
            self.ended = asyncio.Event()

        async def __aenter__(self):
            await asyncio.sleep(0.15 if slow else 0)
            return self

        async def __aexit__(self, *exc):
            pass

        async def send(self, data):
            if isinstance(data, str) and "speech_end" in data:
                self.ended.set()

        async def recv(self):
            await self.ended.wait()
            await asyncio.sleep(0.2)
            return json.dumps({"event": "transcript.final", "text": "their words"})

    async def again(self, pcm, rate=16000):
        await asyncio.sleep(30)

    monkeypatch.setattr(SarvamSTT, "transcribe", again)
    stt = SarvamStreamSTT("key", connect=lambda *a: Socket())
    if slow:
        assert asyncio.run(stt.realtime(blocks())).text == "their words" and not stt.retried
    else:
        with pytest.raises(STTTimeout):
            asyncio.run(stt.realtime(blocks()))
