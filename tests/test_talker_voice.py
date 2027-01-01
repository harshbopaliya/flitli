"""The talker's own voice (#168): Gemini Live and OpenAI Realtime answer in
audio, and that audio is played as it streams in instead of reading the
transcript out again with a second text-to-speech call. Falls back to
text-to-speech when no audio came; stop() and barge-in cut it off. Offline:
fake sockets, a fake player and fake talkers; no audio device."""

from __future__ import annotations

import asyncio
import base64
import threading
import time

import pytest
from test_lanes import FakeTalker
from test_talker_lanes import live_with
from test_voice_layer import FakeSocket

from flitli.cli import build_parser
from flitli.config import ConfigError, load
from flitli.lanes import Call
from flitli.voice import tts
from flitli.voice.barge import Echo
from flitli.voice.reply_audio import ReplyAudio, play_stream, rate_of
from flitli.voice.session import Heard
from flitli.voice.talker import GeminiLiveTalker, OpenAIRealtimeTalker, make_talker

MS = 24000 // 1000 * 2  # bytes in 1 ms of 24 kHz 16-bit audio


def tone(ms: int, level: int = 3000) -> bytes:
    return int(level).to_bytes(2, "little", signed=True) * (ms * MS // 2)


def b64(pcm: bytes) -> str:
    return base64.b64encode(pcm).decode()


def gemini_audio(pcm: bytes, rate: int = 24000) -> dict:
    return {"serverContent": {"modelTurn": {"parts": [{"inlineData": {"mimeType": f"audio/pcm;rate={rate}",
                                                                      "data": b64(pcm)}}]}}}


def eventually(check, limit: float = 5.0) -> bool:
    end = time.monotonic() + limit
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.01)
    return check()


class GatedSocket(FakeSocket):
    """A Gemini server whose message number `at` comes only once `gate` is set."""

    def __init__(self, replies, at: int, gate: threading.Event) -> None:
        super().__init__(replies)
        self.at, self.gate, self.got = at, gate, 0
        self.opened_by_gate = False  # message `at` came because the gate opened, not after the wait ran out

    async def recv(self):
        if self.got == self.at:
            for _ in range(500):
                if self.gate.is_set():
                    self.opened_by_gate = True
                    break
                await asyncio.sleep(0.01)
        self.got += 1
        return await super().recv()


class FakePlayer:
    """Stands in for the speaker: reads the reply as it streams in, like the real one."""

    def __init__(self) -> None:
        self.played: list[bytes] = []
        self.first = threading.Event()  # the first chunk reached the speaker

    def __call__(self, reply, stop=None, echo=None) -> int:
        def write(piece: bytes) -> None:
            self.first.set()

        got = bytearray()

        def keep(piece: bytes) -> None:
            got.extend(piece)
            write(piece)

        n = play_stream(reply, keep, stop, echo)
        self.played.append(bytes(got))
        return n


# ------------------------------------------------------------ the audio itself
def test_rate_of_reads_the_mime_type():
    assert rate_of("audio/pcm;rate=24000") == 24000
    assert rate_of("audio/pcm; rate=16000") == 16000
    assert rate_of("audio/pcm") == 24000 and rate_of("") == 24000


def test_a_reply_streams_in_order_as_it_arrives():
    reply = ReplyAudio()
    out: list[bytes] = []
    done = threading.Event()

    def player():
        play_stream(reply, out.append)
        done.set()

    threading.Thread(target=player, daemon=True).start()
    reply.add(tone(150, 1000))
    assert eventually(lambda: len(out) >= 3)  # plays before the reply is complete
    assert not done.is_set()
    reply.add(tone(100, 2000))
    reply.finish()
    assert done.wait(5)
    assert b"".join(out) == tone(150, 1000) + tone(100, 2000)
    assert all(len(piece) == 40 * MS for piece in out[:-1])  # 40 ms chunks, as barge.play_chunks


def test_stop_and_cancel_cut_it_off_within_one_chunk():
    for how in ("stop", "cancel"):
        reply, stop = ReplyAudio(), threading.Event()
        reply.add(tone(400))
        reply.finish()
        pieces: list[bytes] = []

        def write(piece: bytes) -> None:
            pieces.append(piece)
            if len(pieces) == 2:
                stop.set() if how == "stop" else reply.cancel()

        played = play_stream(reply, write, stop)
        assert len(pieces) == 2 and played == 2 * 40 * MS // 2


def test_the_echo_is_told_what_was_played():
    now = [100.0]
    echo = Echo(clock=lambda: now[0])
    reply = ReplyAudio()
    reply.add(tone(80, 8000))
    reply.finish()
    play_stream(reply, lambda piece: None, None, echo)
    assert echo.level(100.0) is not None and echo.level(100.0) > -30


def test_say_audio_reports_how_much_was_heard(monkeypatch):
    reply = ReplyAudio()
    reply.add(tone(1000))
    reply.finish()
    monkeypatch.setattr(tts, "play_reply", lambda r, stop=None, echo=None: r.samples())
    assert tts.say_audio(reply, "Chrome khul raha hai") == tts.Spoken("Chrome khul raha hai", "Chrome khul raha hai")
    stop = threading.Event()
    stop.set()
    monkeypatch.setattr(tts, "play_reply", lambda r, stop=None, echo=None: r.samples() // 2)
    spoken = tts.say_audio(reply, "Chrome khul raha hai abhi", stop=stop)
    assert spoken.cut and spoken.heard == tts.heard_part("Chrome khul raha hai abhi", 0.5) == "Chrome"


# ------------------------------------------------------------ Gemini Live
def test_gemini_talker_keeps_its_own_audio_and_starts_it_at_the_first_chunk():
    first, rest = tone(200, 1000), tone(100, 2000)
    ws = FakeSocket([
        {"setupComplete": {}},
        {"serverContent": {"inputTranscription": {"text": "chrome kholo", "languageCode": "hi-IN"}}},
        gemini_audio(first),
        {"serverContent": {"outputTranscription": {"text": "Theek hai, "}}},
        gemini_audio(rest),
        {"serverContent": {"outputTranscription": {"text": "khol raha hoon."}}},
        {"toolCall": {"functionCalls": [{"id": "f1", "name": "do_task", "args": {"brief": "Open Chrome"}}]}},
    ])
    t = GeminiLiveTalker("key", language="hi", connect=lambda key: ws)
    started: list[tuple] = []
    t.on_audio = lambda reply: started.append((reply, len(ws.replies), reply.pcm()))

    async def go():
        await t.open()
        heard = await t.hear(b"\0\0" * 1600)
        await t.close()
        return heard

    heard = asyncio.run(go())
    assert heard.reply == "Theek hai, khol raha hoon."  # the words shown stay the same
    assert heard.calls == [Call("do_task", {"brief": "Open Chrome"}, "f1")]
    assert heard.audio is started[0][0] and heard.audio.done and not heard.audio.cancelled
    assert heard.audio.pcm() == first + rest and heard.audio.rate == 24000
    assert started[0][1] == 4  # handed over at the first chunk, mid-answer
    assert ws.sent[0]["setup"]["generationConfig"] == {"responseModalities": ["AUDIO"]}


def test_gemini_talker_with_own_voice_off_keeps_only_the_words():
    ws = FakeSocket([{"setupComplete": {}}, gemini_audio(tone(100)),
                     {"serverContent": {"outputTranscription": {"text": "Haan."}}},
                     {"serverContent": {"turnComplete": True}}])
    t = GeminiLiveTalker("key", language="hi", connect=lambda key: ws)
    t.own_voice = False
    t.on_audio = lambda reply: pytest.fail("no audio is kept")

    async def go():
        await t.open()
        return await t.say("kya chal raha hai")

    heard = asyncio.run(go())
    assert heard.reply == "Haan." and heard.audio is None


def test_gemini_talker_drops_audio_the_server_interrupted():
    ws = FakeSocket([{"setupComplete": {}}, gemini_audio(tone(100)),
                     {"serverContent": {"interrupted": True}}, {"serverContent": {"turnComplete": True}}])
    t = GeminiLiveTalker("key", language="hi", connect=lambda key: ws)

    async def go():
        await t.open()
        return await t.say("ruko")

    heard = asyncio.run(go())
    assert heard.audio.cancelled and not heard.audio.has_audio


# ------------------------------------------------------------ OpenAI Realtime
def test_openai_talker_asks_for_audio_and_keeps_it_with_its_transcript():
    ws = FakeSocket([
        {"type": "response.output_audio.delta", "delta": b64(tone(100, 1000))},
        {"type": "response.output_audio_transcript.delta", "delta": "Theek hai."},
        {"type": "response.output_audio.delta", "delta": b64(tone(50, 2000))},
        {"type": "response.function_call_arguments.done", "call_id": "c1", "name": "do_task",
         "arguments": "{\"brief\": \"Open Chrome\"}"},
        {"type": "response.output_audio.done"},
        {"type": "response.output_audio_transcript.done", "transcript": "Theek hai."},
        {"type": "response.done"},
        {"type": "conversation.item.input_audio_transcription.completed", "transcript": "chrome kholo"},
    ])
    t = OpenAIRealtimeTalker("key", language="hi", connect=lambda key, url: ws)
    started: list = []
    t.on_audio = started.append

    async def go():
        await t.open()
        heard = await t.hear(b"\0\0" * 1600)
        await t.close()
        return heard

    heard = asyncio.run(go())
    assert heard.text == "chrome kholo" and heard.reply == "Theek hai."
    assert heard.calls == [Call("do_task", {"brief": "Open Chrome"}, "c1")]
    assert started == [heard.audio] and heard.audio.done
    assert heard.audio.pcm() == tone(100, 1000) + tone(50, 2000) and heard.audio.rate == 24000
    session = ws.sent[0]["session"]
    assert session["output_modalities"] == ["audio"]
    assert session["audio"]["output"] == {"format": {"type": "audio/pcm", "rate": 24000}, "voice": "marin"}
    assert session["audio"]["input"]["turn_detection"] is None  # the input side is unchanged


def test_openai_talker_finishes_its_audio_at_response_done_before_the_late_transcript():
    ws = FakeSocket([
        {"type": "response.output_audio.delta", "delta": b64(tone(50))},
        {"type": "response.done"},
        {"type": "conversation.item.input_audio_transcription.completed", "transcript": "haan"},
    ])
    t = OpenAIRealtimeTalker("key", language="hi", connect=lambda key, url: ws)
    seen: list[bool] = []
    real = ws.recv

    async def recv():
        if not ws.replies[0].startswith('{"type": "response.output_audio'):
            seen.append(bool(started) and started[0].done)
        return await real()

    ws.recv = recv
    started: list = []
    t.on_audio = started.append

    async def go():
        await t.open()
        return await t.hear(b"\0\0" * 1600)

    heard = asyncio.run(go())
    assert heard.text == "haan" and seen == [False, True]  # done before the transcript came


def test_openai_talker_with_own_voice_off_asks_for_text_as_before():
    t = OpenAIRealtimeTalker("key", language="hi")
    t.own_voice = False
    session = t.session()
    assert session["output_modalities"] == ["text"] and "output" not in session["audio"]


# ------------------------------------------------------------ the setting
def test_the_setting_the_flag_and_the_factory(monkeypatch):
    for env in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY", "SARVAM_API_KEY", "FLITLI_TALKER_VOICE"):
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setenv("FLITLI_CONFIG", "/nonexistent/flitli.toml")
    assert load().talker_voice is True
    assert build_parser().parse_args(["live", "--no-talker-voice"]).talker_voice is False
    assert build_parser().parse_args(["live"]).talker_voice is None
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    assert make_talker(load(), lane="gemini-live").own_voice is True
    monkeypatch.setenv("FLITLI_TALKER_VOICE", "off")
    assert load().talker_voice is False
    assert make_talker(load(), lane="gemini-live").own_voice is False
    assert make_talker(load(), lane="openai-live").own_voice is False
    monkeypatch.setenv("FLITLI_TALKER_VOICE", "maybe")
    with pytest.raises(ConfigError):
        load()


# ------------------------------------------------------------ in flitli live
def own_voice_live(monkeypatch, tmp_path, ws, said: list):
    talker = GeminiLiveTalker("key", language="hi", connect=lambda key: ws)
    live, events, made = live_with(monkeypatch, tmp_path, {"gemini-live": talker, "sarvam": FakeTalker([])},
                                   speak=True)
    live.cfg.voice_layer = "gemini-live"  # every line is read in the talker's own voice (see test_one_voice.py)
    monkeypatch.setattr(tts, "say", lambda text, *a, **k: said.append(text))
    return live, events, talker


def test_live_plays_the_talkers_own_voice_before_its_answer_is_complete(monkeypatch, tmp_path):
    gate = threading.Event()
    player = FakePlayer()
    monkeypatch.setattr(tts, "play_reply", lambda reply, stop=None, echo=None: (gate.set(), player(reply, stop))[1])
    ws = GatedSocket([
        {"setupComplete": {}},
        gemini_audio(tone(200, 1000)),
        {"serverContent": {"outputTranscription": {"text": "Namaste! Kya madad karoon?"}}},
        gemini_audio(tone(100, 2000)),
        {"serverContent": {"turnComplete": True}},
    ], at=3, gate=gate)
    said: list[str] = []
    live, events, talker = own_voice_live(monkeypatch, tmp_path, ws, said)
    live.work(text="namaste")  # a typed turn: the talker answers it in its own voice too
    assert talker.on_audio is not None
    assert ws.opened_by_gate  # the player started before the rest of the answer came
    assert eventually(lambda: player.played)
    assert player.played == [tone(200, 1000) + tone(100, 2000)]
    assert said == []  # no second text-to-speech call
    assert ("state", "speaking", "Namaste! Kya madad karoon?", "") in events  # the words still show
    live.stop()


def test_live_reads_the_words_out_when_no_audio_came(monkeypatch, tmp_path):
    monkeypatch.setattr(tts, "play_reply", lambda *a, **k: pytest.fail("there is no audio to play"))
    live, events, _ = live_with(monkeypatch, tmp_path,
                                {"gemini-live": FakeTalker([Heard("namaste", "hi", reply="Namaste!")]),
                                 "sarvam": FakeTalker([])}, speak=True)
    said: list[str] = []
    monkeypatch.setattr(tts, "say", lambda text, *a, **k: said.append(text))
    live.work(text="namaste")
    assert eventually(lambda: said == ["Namaste!"])
    live.stop()


def test_live_plays_audio_handed_over_with_the_words_when_it_did_not_start_early(monkeypatch, tmp_path):
    reply = ReplyAudio()
    reply.add(tone(60))
    reply.finish()
    player = FakePlayer()
    monkeypatch.setattr(tts, "play_reply", player)
    live, events, _ = live_with(monkeypatch, tmp_path,
                                {"gemini-live": FakeTalker([Heard("namaste", "hi", reply="Namaste!", audio=reply)]),
                                 "sarvam": FakeTalker([])}, speak=True)
    said: list[str] = []
    monkeypatch.setattr(tts, "say", lambda text, *a, **k: said.append(text))
    live.work(text="namaste")
    assert eventually(lambda: player.played == [tone(60)])
    assert said == []
    live.stop()


def test_stop_cuts_off_the_talkers_own_voice(monkeypatch, tmp_path):
    reply = ReplyAudio()
    reply.add(tone(2000))
    reply.finish()
    writing, release = threading.Event(), threading.Event()
    pieces: list[bytes] = []
    result: list[tts.Spoken] = []

    def slow(r, stop=None, echo=None):
        def write(piece):
            pieces.append(piece)
            writing.set()
            release.wait(5)

        return play_stream(r, write, stop, echo)

    monkeypatch.setattr(tts, "play_reply", slow)
    real = tts.say_audio
    monkeypatch.setattr(tts, "say_audio", lambda *a, **k: result.append(real(*a, **k)) or result[-1])
    live, events, _ = live_with(monkeypatch, tmp_path, {"gemini-live": FakeTalker([]), "sarvam": FakeTalker([])},
                                speak=True)
    live._say_line("Chrome khol raha hoon", "hi", reply)
    assert writing.wait(5)
    live.stop()  # Esc, or speech over the reply: the same hush as a spoken line
    release.set()
    assert eventually(lambda: result)
    assert len(pieces) == 1 and result[0].cut  # stopped before its next 40 ms chunk


def test_switching_talker_stops_the_old_talkers_voice(monkeypatch, tmp_path):
    reply = ReplyAudio()
    reply.add(tone(100))
    gemini = FakeTalker([Heard("குரோம் திற", "ta", reply="சரி.", audio=reply)])
    sarvam = FakeTalker([Heard("குரோம் திற", "ta", reply="சரி.")])
    live, events, made = live_with(monkeypatch, tmp_path, {"gemini-live": gemini, "sarvam": sarvam})
    monkeypatch.setattr(live, "_lane_for", lambda language: "sarvam")
    live._heard_turn = gemini.script[0]
    live._lanes_for("ta")
    live._lane = "gemini-live"
    live._do("குரோம் திற", "ta")
    assert reply.cancelled  # the new talker answers; the old one's voice is not played as well
    assert sarvam.turns == [("say", "குரோம் திற")]
    live.stop()


def test_typed_tasks_without_lanes_still_use_text_to_speech(monkeypatch, tmp_path):
    from flitli import llm
    from flitli.live import Live
    from flitli.llm.fake import Fake

    monkeypatch.setattr(llm, "get_task_model", lambda *a, **k: Fake(replies=['say "Ho gaya"', 'done "ok"']))
    monkeypatch.setattr(tts, "play_reply", lambda *a, **k: pytest.fail("no talker audio without lanes"))
    said: list[str] = []
    monkeypatch.setattr(tts, "say", lambda text, *a, **k: said.append(text))
    monkeypatch.setattr(tts, "can_say", lambda *a, **k: True)
    live = Live(load(None, provider="fake", stt="fake:x"), lambda e: None, speak=True, cwd=str(tmp_path),
                screen=False, barge_in=False, lanes=False)
    live.work(text="kuch karo")
    assert "Ho gaya" in said


def test_a_language_the_talkers_voice_does_not_cover_is_not_played(monkeypatch, tmp_path):
    monkeypatch.setattr(tts, "play_reply", lambda *a, **k: pytest.fail("not in the talker's own voice"))
    live, events, _ = live_with(monkeypatch, tmp_path, {"gemini-live": FakeTalker([]), "sarvam": FakeTalker([])},
                                speak=True)
    reply = ReplyAudio()
    reply.add(tone(60))
    reply.finish()
    live._say_line("ᱥᱟᱱᱛᱟᱲᱤ", "sat", reply)
    assert reply.cancelled
    assert any(e[0] == "state" and "aren't available yet" in e[3] for e in events)  # shown and said so, as before
    early = ReplyAudio()
    live._task_language = "sat"
    live._reply_started(early)
    assert not early.claimed  # not started early either
    live.stop()
