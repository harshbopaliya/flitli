"""One voice session for the whole task (#48): the onset lock, stop words,
questions answered mid-task, corrections, and the session's life from the
first word to the final reply. Offline and deterministic: fake sessions,
fake sockets, and sounds made from seeded random numbers (see test_vad).
Time is counted in audio samples or with a clock the test drives."""

from __future__ import annotations

import asyncio
import base64
import threading
from dataclasses import dataclass, field

import pytest
from test_vad import RATE, mix, pcm, room, speech
from test_voice_layer import FakeSocket

from flitli import llm
from flitli.config import ConfigError, load
from flitli.hands.agent import Outcome
from flitli.live import Live
from flitli.llm.fake import Fake
from flitli.llm.pricing import cost_breakdown, session_audio
from flitli.ui.caption import with_badge
from flitli.voice import session as live_session
from flitli.voice import tts, usage
from flitli.voice.gemini_live import GeminiLiveSession
from flitli.voice.openai_realtime import OpenAIRealtimeSession
from flitli.voice.session import Heard, Link, OnsetLock, is_stop, kind

BLOCK = RATE // 20 * 2  # 50 ms of 16-bit audio, as the microphone delivers it


class FakeSession:
    """A voice session that hears what it is told to, with no network."""

    vendor = "fake-live"

    def __init__(self, heard: list[Heard], gate: threading.Event | None = None) -> None:
        self.heard, self.gate = list(heard), gate
        self.seconds, self.expired = 0.0, False
        self.opened = self.closed = False
        self.notes: list[str] = []
        self.audio: list[int] = []

    async def open(self, notes=()) -> None:
        self.opened = True
        self.notes.extend(notes)

    async def note(self, step: str) -> None:
        self.notes.append(step)

    async def hear(self, pcm_: bytes, rate: int = RATE) -> Heard:
        if self.gate is not None:  # the words are not known until the test says so
            await asyncio.to_thread(self.gate.wait, 10)
        self.audio.append(len(pcm_))
        self.seconds += len(pcm_) / 2 / rate
        return self.heard.pop(0) if self.heard else Heard("")

    async def close(self) -> None:
        self.closed = True


def sessions(*scripts: list[Heard], gate: threading.Event | None = None):
    """A session factory that hands out one FakeSession per script, and the list of those made."""
    made: list[FakeSession] = []
    left = list(scripts)

    def make() -> FakeSession:
        made.append(FakeSession(left.pop(0) if left else [], gate))
        return made[-1]

    return make, made


def talk(seed: int, seconds: float = 1.0) -> bytes:
    """The person says something mid-task, in a quiet room, then pauses."""
    return pcm(mix((0.0, room(seconds + 2.2, -66, seed=seed)), (0.5, speech(seconds, -24, seed=seed + 1))))


def feed_all(link: Link, audio: bytes, now: list[float] | None = None) -> None:
    for i in range(0, len(audio), BLOCK):
        block = audio[i:i + BLOCK]
        if now is not None:
            now[0] += len(block) / 2 / RATE
        link.feed(block)


# ------------------------------------------------------------ what was said
def test_only_ruko_bas_or_stop_alone_means_stop():
    for said in ("ruko", "Ruko!", "bas bas", "Stop.", "रुको", "बस", "ruko ruko"):
        assert is_stop(said), said
    for said in ("ruko mat", "stop the music", "bas ek minute aur", "", "nahi, PDF wali file"):
        assert not is_stop(said), said


def test_stop_question_or_correction():
    assert kind(Heard("ruko", reply="OK")) == "stop"
    assert kind(Heard("ruko", reply="Main ruk raha hoon")) == "stop"  # stop words win over any answer
    assert kind(Heard("abhi kya kar rahe ho?", reply="Notepad khol raha hoon.")) == "question"
    assert kind(Heard("nahi, PDF wali file", reply="OK")) == "correction"
    assert kind(Heard("nahi, PDF wali file", reply="ok.")) == "correction"
    assert kind(Heard("PDF wali file lo", reply="")) == "correction"
    assert kind(Heard("", reply="OK")) == ""


# ------------------------------------------------------------ the onset lock
def test_a_queued_step_waits_until_the_speech_is_understood():
    gate = threading.Event()
    make, made = sessions([Heard("nahi, b.txt banao", reply="OK")], gate=gate)
    lock = OnsetLock()
    link = Link(make, lock, on_heard=lambda heard: heard.text if kind(heard) == "correction" else "", floor_db=-66)
    audio = talk(seed=31)
    onset = len(audio)
    for i in range(0, len(audio), BLOCK):  # the first words: the lock is held from here
        link.feed(audio[i:i + BLOCK])
        if lock.held:
            onset = i
            break
    assert lock.held and made and onset < RATE * 2 * 0.7  # within 200 ms of the speech starting at 0.5 s
    ran = threading.Event()
    got: list[str] = []

    def step() -> None:  # the agent's next step, already queued
        lock.wait()
        got.append(lock.take())
        ran.set()

    worker = threading.Thread(target=step, daemon=True)
    worker.start()
    feed_all(link, audio[onset + BLOCK:])  # they finish and pause; the session is still working on it
    worker.join(0.3)
    assert not ran.is_set() and lock.held  # the step has not run: the words are not known yet
    gate.set()  # now they are
    worker.join(10)
    assert ran.is_set() and got == ["nahi, b.txt banao"]
    link.end()
    assert made[0].closed


def test_flitlis_own_voice_and_yes_no_answers_are_not_corrections():
    make, made = sessions([Heard("should never be heard")])
    talking = {"now": True}
    lock = OnsetLock()
    link = Link(make, lock, busy=lambda: talking["now"], floor_db=-66)
    feed_all(link, talk(seed=41))
    assert not lock.held and not made  # nothing was sent anywhere
    link.end()


def test_an_idle_session_closes_and_a_new_one_gets_the_steps_again():
    now = [0.0]
    make, made = sessions([Heard("kya chal raha hai", reply="Notepad khula hai.")], [Heard("ruko")])
    link = Link(make, OnsetLock(), idle_s=5.0, floor_db=-66, clock=lambda: now[0])
    link.note("Using notepad")
    feed_all(link, talk(seed=51), now)
    link.drain()
    assert len(made) == 1 and made[0].opened and made[0].notes == ["Using notepad"]
    link.note("Writing a.txt")
    link.drain()
    assert made[0].notes == ["Using notepad", "Writing a.txt"]
    link.drain()
    feed_all(link, pcm(room(6.0, -66, seed=52)), now)  # six quiet seconds: past the idle timeout
    assert made[0].closed and not link.is_open
    feed_all(link, talk(seed=53), now)  # they speak again: a new session, told the steps so far
    link.drain()
    assert len(made) == 2 and made[1].notes == ["Using notepad", "Writing a.txt"]
    link.end()
    assert made[1].closed and link.closed == 2


def test_a_session_is_renewed_before_the_providers_limit():
    now = [0.0]
    make, made = sessions([Heard("a")], [Heard("b")])
    link = Link(make, OnsetLock(), idle_s=600.0, max_s=8.0, floor_db=-66, clock=lambda: now[0])
    feed_all(link, talk(seed=61), now)
    link.drain()
    feed_all(link, pcm(room(6.0, -66, seed=62)), now)  # 9 s after it opened, nobody speaking
    assert made[0].closed and not link.is_open
    link.end()


def test_settings_and_flag(monkeypatch):
    from flitli.cli import build_parser

    assert load().stay_connected is False and load().session_idle_s == 120.0
    monkeypatch.setenv("FLITLI_STAY_CONNECTED", "on")
    monkeypatch.setenv("FLITLI_SESSION_IDLE_S", "45")
    cfg = load()
    assert cfg.stay_connected is True and cfg.session_idle_s == 45.0
    monkeypatch.setenv("FLITLI_SESSION_IDLE_S", "soon")
    with pytest.raises(ConfigError):
        load()
    monkeypatch.delenv("FLITLI_SESSION_IDLE_S")
    assert build_parser().parse_args(["live", "--stay-connected"]).stay_connected is True
    assert build_parser().parse_args(["live"]).stay_connected is None
    monkeypatch.setenv("SARVAM_API_KEY", "x")
    with pytest.raises(ConfigError):  # Sarvam has no session that can stay open
        load().session_layer()
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    assert load().session_layer() == "gemini-live"
    assert load(voice_layer="openai-live").voice() == "openai-live"
    with pytest.raises(ConfigError):  # no OpenAI key
        load(voice_layer="openai-live").session_layer()
    assert isinstance(live_session.make_session(load(voice_layer="gemini-live")), GeminiLiveSession)
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    assert isinstance(live_session.make_session(load(voice_layer="openai-live")), OpenAIRealtimeSession)


# ------------------------------------------------------------ in flitli live
@dataclass
class WaitFirst(Fake):
    """A model that starts thinking, then waits with its first reply until the test has finished talking."""

    thinking: threading.Event = field(default_factory=threading.Event)
    ready: threading.Event = field(default_factory=threading.Event)

    async def stream(self, messages, max_tokens: int = 1500):
        if not self.seen:
            self.thinking.set()
            await asyncio.to_thread(self.ready.wait, 10)
        async for chunk in super().stream(messages, max_tokens):
            yield chunk


def staying(tmp_path, monkeypatch, model, said_mid_task: bytes | None, *heard: Heard, on_follow=None):
    """flitli live with a session that stays connected, a fake session and fake microphone audio."""
    monkeypatch.setattr(llm, "get_task_model", lambda *a, **k: model)
    monkeypatch.setattr(tts, "can_say", lambda language, cfg: True)
    spoken: list[str] = []
    monkeypatch.setattr(tts, "say", lambda text, language, config, stop=None, echo=None: spoken.append(text))
    make, made = sessions(list(heard))

    def follow(feed, until):  # the microphone, for the whole task
        if on_follow is not None:
            on_follow()
        model.thinking.wait(10)  # they talk while the model works out its first steps
        if said_mid_task:
            for i in range(0, len(said_mid_task), BLOCK):
                feed(said_mid_task[i:i + BLOCK])
        model.ready.set()
        until.wait(10)

    cfg = load(None, provider="fake", stt="fake:never used")
    events: list[tuple] = []
    live = Live(cfg, events.append, speak=True, cwd=str(tmp_path), screen=False, barge_in=False,
                stay=True, session=make, follow=follow)
    return live, events, made, spoken


def first_words() -> bytes:
    return pcm(mix((0.0, room(2.0, -66, seed=71)), (0.3, speech(0.8, -24, seed=72))))


def test_one_session_from_the_first_word_to_the_final_reply(tmp_path, monkeypatch):
    model = WaitFirst(replies=['write "a.txt" <<EOF\nx\nEOF', 'done "a.txt bana di"'])
    live, events, made, spoken = staying(tmp_path, monkeypatch, model, None, Heard("a.txt banao", "hi"))
    live.work(pcm=first_words())
    assert len(made) == 1  # one session for the whole task
    s = made[0]
    assert s.opened and s.closed and len(s.audio) == 1  # it heard the task, and closed at the end
    assert "Writing a.txt" in s.notes and "told the user: a.txt bana di" in s.notes  # told every step
    assert ("heard", "a.txt banao") in events
    done = [e for e in events if e[:2] == ("state", "done")][-1]
    assert done[2] == "a.txt bana di" and "voice session 2.0 s audio" in done[3]  # audio time in the usage
    assert ("session", "") == [e for e in events if e[0] == "session"][-1]  # the status is cleared at the end
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "x\n"


def test_a_question_mid_task_is_answered_and_the_task_goes_on(tmp_path, monkeypatch):
    model = WaitFirst(replies=['write "a.txt" <<EOF\nx\nEOF', 'write "b.txt" <<EOF\ny\nEOF', 'done "dono ban gayi"'])
    live, events, made, spoken = staying(
        tmp_path, monkeypatch, model, talk(seed=81),
        Heard("a.txt aur b.txt banao", "hi"),
        Heard("abhi kya kar rahe ho", "hi", reply="Main a.txt likhne wala hoon."),
    )
    live.work(pcm=first_words())
    assert spoken[0] == "Main a.txt likhne wala hoon."  # answered aloud...
    answered = events.index(("state", "speaking", "Main a.txt likhne wala hoon.", ""))
    first_step = events.index(("state", "acting", "Writing a.txt", "a.txt aur b.txt banao"))
    assert answered < first_step  # ...while the queued step waited
    assert (tmp_path / "a.txt").exists() and (tmp_path / "b.txt").exists()  # ...and nothing was cancelled
    assert [e for e in events if e[0] == "state"][-1][1:3] == ("done", "dono ban gayi")
    assert len(made) == 1 and made[0].closed and len(made[0].audio) == 2
    assert all("While you were working" not in m.content for turn in model.seen for m in turn)


def test_a_correction_mid_task_changes_the_running_task(tmp_path, monkeypatch):
    model = WaitFirst(replies=['write "a.txt" <<EOF\nx\nEOF\nwrite "c.txt" <<EOF\nz\nEOF',
                               'write "b.txt" <<EOF\ny\nEOF', 'done "b.txt bana di"'])
    live, events, made, spoken = staying(
        tmp_path, monkeypatch, model, talk(seed=91),
        Heard("a.txt banao", "hi"),
        Heard("nahi, a.txt nahi, b.txt banao", "hi", reply="OK"),
    )
    live.work(pcm=first_words())
    assert not (tmp_path / "a.txt").exists() and not (tmp_path / "c.txt").exists()  # held, then not run
    assert (tmp_path / "b.txt").read_text(encoding="utf-8") == "y\n"
    told = model.seen[1][-1].content
    assert "nahi, a.txt nahi, b.txt banao" in told and "[1] and the actions after it did not run" in told
    assert ("heard", "nahi, a.txt nahi, b.txt banao") in events
    assert [e for e in events if e[0] == "state"][-1][1] == "done"


def test_ruko_alone_stops_the_task_and_closes_the_session(tmp_path, monkeypatch):
    model = WaitFirst(replies=['write "a.txt" <<EOF\nx\nEOF', 'done "a"'])
    live, events, made, spoken = staying(
        tmp_path, monkeypatch, model, talk(seed=101), Heard("a.txt banao", "hi"), Heard("ruko", "hi", reply="OK"))
    live.work(pcm=first_words())
    assert not (tmp_path / "a.txt").exists()
    assert [e for e in events if e[0] == "state"][-1][1:3] == ("idle", "Stopped")
    assert made[0].closed


def test_esc_closes_the_session(tmp_path, monkeypatch):
    model = WaitFirst(replies=['write "a.txt" <<EOF\nx\nEOF', 'done "a"'])
    box: dict = {}
    live, events, made, spoken = staying(tmp_path, monkeypatch, model, None, Heard("a.txt banao", "hi"),
                                         on_follow=lambda: box["live"].stop())
    box["live"] = live
    live.work(pcm=first_words())
    assert made[0].closed and live._link is None
    assert not (tmp_path / "a.txt").exists()
    assert [e for e in events if e[0] == "state"][-1][1:3] == ("idle", "Stopped")


def test_the_screen_agent_holds_its_next_step_for_a_correction():
    from flitli.screen.agent import CORRECTED
    from test_screen import FakeControl, agent

    control = FakeControl()
    a, _, _, _ = agent([{"action": "click", "x": 1, "y": 1, "why": "OK"}], control, hold=lambda: True)
    assert a.run("click OK") == CORRECTED and control.calls == []


# ------------------------------------------------------------ the providers
def test_gemini_live_session():
    ws = FakeSocket([
        {"setupComplete": {}},
        {"serverContent": {"inputTranscription": {"text": "abhi kya ", "languageCode": "hi-IN"}}},
        {"serverContent": {"inputTranscription": {"text": "kar rahe ho"}}},
        {"goAway": {"timeLeft": "50s"}},
        {"serverContent": {"modelTurn": {"parts": [{"text": "Notepad mein "}, {"text": "likh raha hoon."}]}}},
        {"serverContent": {"turnComplete": True}},
    ])
    s = GeminiLiveSession("key", language="hi", connect=lambda key: ws)

    async def go():
        await s.open(["Using notepad"])
        heard = await s.hear(b"\1\0" * 16000)
        await s.close()
        return heard

    heard = asyncio.run(go())
    assert heard == Heard("abhi kya kar rahe ho", "hi", "Notepad mein likh raha hoon.")
    assert kind(heard) == "question" and s.expired and s.seconds == 1.0
    setup = ws.sent[0]["setup"]
    assert setup["realtimeInputConfig"]["automaticActivityDetection"]["disabled"] is True  # speech is found here
    assert "OK" in setup["systemInstruction"]["parts"][0]["text"]
    assert ws.sent[1] == {"clientContent": {"turns": [{"role": "user", "parts": [{"text": "[step] Using notepad"}]}],
                                            "turnComplete": False}}  # a note gets no reply
    inputs = [m["realtimeInput"] for m in ws.sent[2:]]
    assert inputs[0] == {"activityStart": {}} and inputs[-1] == {"activityEnd": {}}
    assert sum(len(base64.b64decode(i["audio"]["data"])) for i in inputs[1:-1]) == 32000


def test_openai_realtime_session():
    ws = FakeSocket([
        {"type": "response.output_text.delta", "delta": "OK"},
        {"type": "response.done"},
        {"type": "conversation.item.input_audio_transcription.completed", "transcript": "PDF wali file lo"},
    ])
    urls = []

    def connect(key, url):
        urls.append(url)
        return ws

    s = OpenAIRealtimeSession("key", language="hi", connect=connect)

    async def go():
        await s.open(["Looking for resume"])
        heard = await s.hear(b"\1\0" * 16000)
        await s.close()
        return heard

    heard = asyncio.run(go())
    assert heard == Heard("PDF wali file lo", "hi", "OK") and kind(heard) == "correction"  # transcript after the reply
    assert urls == ["wss://api.openai.com/v1/realtime?model=gpt-realtime"] and s.seconds == 1.0
    session = ws.sent[0]["session"]
    assert session["output_modalities"] == ["text"] and session["audio"]["input"]["turn_detection"] is None
    assert ws.sent[1]["type"] == "conversation.item.create" and "response.create" == ws.sent[-1]["type"]
    assert [m["type"] for m in ws.sent[2:-2]] == ["input_audio_buffer.append"] * len(ws.sent[2:-2])
    assert ws.sent[-2]["type"] == "input_audio_buffer.commit"


def test_openai_realtime_errors_are_plain():
    from flitli.voice.stt import STTError

    ws = FakeSocket([{"type": "error", "error": {"message": "session expired"}}])
    s = OpenAIRealtimeSession("key", connect=lambda key, url: ws)

    async def go():
        await s.open()
        await s.hear(b"\0\0" * 100)

    with pytest.raises(STTError, match="session expired"):
        asyncio.run(go())
    with pytest.raises(STTError, match="OPENAI_API_KEY"):
        asyncio.run(OpenAIRealtimeSession(None).open())


# ------------------------------------------------------------ usage and status
def test_audio_time_of_each_session_is_in_the_usage():
    usage.reset()
    usage.add_session_seconds(1, 2.0, "gemini-live")
    usage.add_session_seconds(1, 1.5, "gemini-live")
    usage.add_session_seconds(2, 0.75, "gemini-live")
    out = Outcome(model_cost_inr=1.0, input_tokens=10)
    out.add_voice_usage(usage.read())
    assert out.session_seconds == [3.5, 0.75] and "voice session" in out.cost_missing  # no price for it yet
    line = cost_breakdown(out)
    assert line.startswith("Cost: ₹1.00") and line.endswith("(voice sessions 3.5 s + 0.8 s audio)")
    assert session_audio([]) == "" and session_audio([12.4]) == "voice session 12.4 s audio"
    usage.reset()


def test_caption_shows_a_small_status():
    assert with_badge("3 steps", "Live voice · 4 s") == "3 steps  ·  ● Live voice · 4 s"
    assert with_badge("", "Live voice") == "● Live voice"
    assert with_badge("3 steps", "") == "3 steps"
    assert live_session.status_text(True, 0.2) == "Live voice"
    assert live_session.status_text(True, 4.4) == "Live voice · 4 s"
    assert live_session.status_text(False, 9) == ""
