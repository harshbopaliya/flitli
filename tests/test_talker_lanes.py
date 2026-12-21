"""Pick the talker by language (#126): the table for all 22 languages, the
override, falling back to a talker whose keys are set, the Sarvam lane
(streaming speech-to-text, a small model with the same tools, Bulbul),
switching talker when the person changes language, and falling back to
Sarvam when a live talker hears nothing twice. Offline: fake sockets, the
fake model and fake talkers."""

from __future__ import annotations

import asyncio
import json

import pytest
from test_lanes import FakeTalker
from test_live_session import first_words

from flitli import constants, languages, llm
from flitli.config import ConfigError, load
from flitli.lanes import Call
from flitli.live import Live
from flitli.llm.fake import Fake
from flitli.voice import tts
from flitli.voice.sarvam_stream import SarvamStreamSTT, merge
from flitli.voice.session import Heard
from flitli.voice.talker import GeminiLiveTalker, SarvamTalker, lane_ready, make_talker, parse_reply, pick_lane

KEYS = ("SARVAM_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "CLAUDE_API_KEY",
        "FLITLI_TALKER", "FLITLI_VOICE_LAYER", "FLITLI_PROVIDER")


@pytest.fixture
def keys(monkeypatch):
    for env in KEYS:
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setenv("FLITLI_CONFIG", "/nonexistent/flitli.toml")

    def use(*names):
        for env in KEYS:
            monkeypatch.delenv(env, raising=False)
        for name in names:
            monkeypatch.setenv(name, "x")
    return use


# ------------------------------------------------------------ the table and the pick
def test_the_table_covers_all_22_languages_and_english():
    assert set(constants.TALKER_BY_LANGUAGE) == set(languages.INDIAN) | {"en"}
    assert set(constants.TALKER_BY_LANGUAGE.values()) <= set(constants.TALKERS)
    for code in ("ta", "ur", "as", "brx", "doi", "ks", "mni", "sa", "sat"):  # weak or missing in the live models
        assert constants.TALKER_BY_LANGUAGE[code] == "sarvam", code


@pytest.mark.parametrize("code", sorted(set(languages.INDIAN) | {"en"}))
def test_every_language_gets_its_talker_with_every_key(keys, code):
    keys("GEMINI_API_KEY", "SARVAM_API_KEY", "ANTHROPIC_API_KEY")
    assert pick_lane(load(), code) == constants.TALKER_BY_LANGUAGE[code]


def test_falls_back_to_a_talker_whose_keys_are_set(keys):
    keys("GEMINI_API_KEY")
    assert pick_lane(load(), "brx") == "gemini-live"  # no Sarvam key: the live one still answers
    keys("SARVAM_API_KEY", "ANTHROPIC_API_KEY")
    assert pick_lane(load(), "hi") == "sarvam"  # no live key: Sarvam for every language
    keys("SARVAM_API_KEY")  # Sarvam alone: its own model is the talker
    assert pick_lane(load(), "hi") == "sarvam" and lane_ready(load(), "sarvam")
    keys("OPENAI_API_KEY", "SARVAM_API_KEY")
    assert pick_lane(load(voice_layer="openai-live"), "hi") == "openai-live"
    assert pick_lane(load(voice_layer="openai-live"), "ta") == "sarvam"
    keys()
    assert pick_lane(load(), "hi") is None


def test_the_talker_override(keys, monkeypatch):
    keys("GEMINI_API_KEY", "SARVAM_API_KEY")
    assert pick_lane(load(talker="sarvam"), "hi") == "sarvam"
    assert pick_lane(load(talker="openai-live"), "hi") is None  # no OpenAI key
    monkeypatch.setenv("FLITLI_TALKER", "gemini-live")
    assert pick_lane(load(), "ta") == "gemini-live"
    monkeypatch.setenv("FLITLI_TALKER", "robot")
    with pytest.raises(ConfigError):
        load()
    from flitli.cli import build_parser

    assert build_parser().parse_args(["live", "--talker", "sarvam"]).talker == "sarvam"
    monkeypatch.delenv("FLITLI_TALKER")
    assert isinstance(make_talker(load(), "hi"), GeminiLiveTalker)
    assert isinstance(make_talker(load(), "ta"), SarvamTalker)


def test_real_sarvam_lane_does_not_require_a_realtime_session(keys):
    keys("SARVAM_API_KEY", "OPENAI_API_KEY")
    cfg = load(provider="openai:gpt-6-luna", voice_layer="sarvam", talker="sarvam")
    live = Live(cfg, lambda event: None, speak=False, screen=False, lanes=True)
    assert live.lanes_on and live._lane == "sarvam"
    link = live._link_for_task()
    assert link.max_s is None
    assert isinstance(live._new_talker(), SarvamTalker)


# ------------------------------------------------------------ Sarvam streaming speech-to-text
class Socket:
    """A Sarvam streaming socket that answers with a transcript as audio arrives."""

    def __init__(self, transcripts, language="ta-IN"):
        self.transcripts, self.language = list(transcripts), language
        self.sent: list[dict] = []
        self.url = self.key = ""

    async def send(self, raw):
        self.sent.append(json.loads(raw))

    async def recv(self):
        while True:
            audio = sum(1 for m in self.sent if "audio" in m)
            flushed = any(m.get("type") == "flush" for m in self.sent)
            if self.transcripts and (audio >= self.transcripts[0][0] or flushed):
                _, text = self.transcripts.pop(0)
                return json.dumps({"type": "data", "data": {"transcript": text, "language_code": self.language}})
            if flushed and not self.transcripts:
                await asyncio.sleep(10)  # quiet after the last transcript
            await asyncio.sleep(0)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def connect_to(sock):
    def connect(url, key):
        sock.url, sock.key = url, key
        return sock
    return connect


def test_merge_keeps_the_text_so_far():
    assert merge("", "நான்") == "நான்"
    assert merge("நான்", "நான் குரோம்") == "நான் குரோம்"
    assert merge("open chrome", "and search") == "open chrome and search"
    assert merge("abc", "") == "abc" and merge("abc def", "def") == "abc def"


def test_flush_shortens_an_already_pending_read():
    sock = Socket([(1, "open notes")])
    stt = SarvamStreamSTT("key", connect=connect_to(sock), quiet_s=0.03)

    async def go():
        return await asyncio.wait_for(stt.stream(bytes(16000)), 1)

    assert asyncio.run(go()).text == "open notes"


def test_gujarati_english_bridge_and_history(monkeypatch):
    from flitli.ui.setup import validate_bridge
    from flitli.voice import translate

    monkeypatch.setenv("SARVAM_API_KEY", "test")
    monkeypatch.setattr(translate, "translate", lambda text, lang, *args: "ખોલું છું")
    cfg = load(provider="ollama:qwen3", language="gu", talker="sarvam", english_brain=True)
    validate_bridge(cfg)
    talker = make_talker(cfg)
    assert talker.stt.mode == "translate"
    sock = Socket([(1, "Open notes.txt")])
    sock.language = "gu-IN"
    talker.stt.connect = connect_to(sock)
    talker.stt.quiet_s = 0.02
    talker.model = Fake(replies=['{"say":"Opening notes.txt","calls":[{"name":"do_task","args":{"brief":"Open notes.txt"}}]}'])

    async def go():
        await talker.open()
        for n in range(100):
            await talker.note(f"step {n}")
        return await talker.hear(bytes(6400))

    heard = asyncio.run(go())
    assert heard.reply == "ખોલું છું (notes.txt)"
    assert heard.calls[0].args["brief"] == "Open notes.txt"
    assert len(talker.history) <= talker.history_limit + 1
    assert talker.history[0].role == "system"
    assert talker.history[-2].content == "Open notes.txt"


def test_bridge_for_all_indian_languages(monkeypatch):
    from flitli.ui.setup import validate_bridge
    from flitli.voice.translate import Replies

    monkeypatch.setenv("SARVAM_API_KEY", "test")
    for lang in languages.INDIAN:
        cfg = load(provider="fake", language=lang, english_brain=True)
        validate_bridge(cfg)
        assert Replies(lang, cfg).model_language == "en"
    with pytest.raises(ConfigError):
        validate_bridge(load(provider="fake", language="auto", english_brain=True))


def test_translation_starts_before_tool_arguments_finish():
    import threading

    started = threading.Event()
    lines = []

    class Translator:
        def text(self, line):
            lines.append(line)
            started.set()
            return "ખોલું છું"

    class Model:
        async def stream(self, messages, max_tokens):
            yield '{"say":"Opening, '
            assert not started.is_set()
            yield 'one moment",'
            assert await asyncio.to_thread(started.wait, 2)
            yield '"calls":[{"name":"do_task","args":{"brief":"Open Notes"}}]}'

    async def go():
        talker = SarvamTalker(Model(), None, "gu")
        talker.bridge = Translator()
        await talker.open()
        return await talker.say("Open Notes")

    heard = asyncio.run(go())
    assert lines == ["Opening, one moment"]
    assert heard.reply == "ખોલું છું" and heard.calls[0].args == {"brief": "Open Notes"}


def test_sarvam_streaming_shows_partials_and_returns_the_final_transcript():
    sock = Socket([(3, "குரோம்"), (8, "குரோம் திற"), (99, "குரோம் திற, கூகிள் தேடு")])
    stt = SarvamStreamSTT("key", language="ta", connect=connect_to(sock), quiet_s=0.2)
    partials: list[str] = []
    heard = asyncio.run(stt.stream(b"\x01\x00" * 16000, 16000, on_partial=partials.append))
    assert partials[:2] == ["குரோம்", "குரோம் திற"]  # shown while the audio was still going out
    assert heard.text == "குரோம் திற, கூகிள் தேடு" and heard.language == "ta"
    audio = [m for m in sock.sent if "audio" in m]
    assert len(audio) == 10 and audio[0]["audio"]["sample_rate"] == "16000" and sock.sent[-1] == {"type": "flush"}
    assert "language-code=ta-IN" in sock.url and "flush_signal=true" in sock.url and sock.key == "key"


def test_parse_reply():
    say, calls = parse_reply('{"say": "சரி", "calls": [{"name": "do_task", "args": {"brief": "Open Chrome"}}]}')
    assert say == "சரி" and calls == [Call("do_task", {"brief": "Open Chrome"}, "call-0")]
    assert parse_reply("just words") == ("just words", [])
    assert parse_reply("{broken") == ("{broken", [])


def test_the_sarvam_talker_answers_only_the_final_transcript():
    sock = Socket([(3, "குரோம்"), (99, "குரோம் திற")])
    model = Fake(replies=['{"say": "சரி, திறக்கிறேன்.", "calls": [{"name": "do_task", "args": {"brief": "Open Chrome"}}]}',
                          '{"say": "", "calls": []}'])
    partials: list[str] = []
    talker = SarvamTalker(model, SarvamStreamSTT("key", connect=connect_to(sock), quiet_s=0.2), language="ta",
                          on_partial=partials.append)

    async def go():
        await talker.open(["[conversation] user: namaste"])
        heard = await talker.hear(b"\x01\x00" * 16000)
        after = await talker.results([(heard.calls[0], "started")])
        return heard, after

    heard, after = asyncio.run(go())
    assert partials and partials[0] == "குரோம்"
    assert heard.text == "குரோம் திற" and heard.reply == "சரி, திறக்கிறேன்." and heard.calls[0].name == "do_task"
    first = model.seen[0]
    assert first[0].role == "system" and "do_task" in first[0].content and '"say"' in first[0].content
    assert [m.content for m in first[1:]] == ["[conversation] user: namaste", "குரோம் திற"]  # the final text only
    assert "[results]" in model.seen[1][-1].content and after.reply == ""


# ------------------------------------------------------------ in flitli live
def live_with(monkeypatch, tmp_path, talkers, doer=None, speak=False):
    """flitli live with every key set, the fake model as the doer, and fake talkers per lane."""
    for env in KEYS:
        monkeypatch.delenv(env, raising=False)
    for env in ("GEMINI_API_KEY", "SARVAM_API_KEY"):
        monkeypatch.setenv(env, "x")
    monkeypatch.setattr(llm, "get_task_model", lambda *a, **k: doer or Fake(replies=['done "ok"']))
    monkeypatch.setattr(tts, "say", lambda *a, **k: None)
    made: list[tuple[str, object]] = []

    def make(lane=None):
        t = talkers[lane]() if callable(talkers[lane]) else talkers[lane]
        made.append((lane, t))
        return t

    events: list[tuple] = []
    cfg = load(None, provider="fake", stt="fake:never used")
    live = Live(cfg, events.append, speak=speak, cwd=str(tmp_path), screen=False, barge_in=False,
                follow=lambda feed, until: until.wait(10), lanes=True, talker=make)
    return live, events, made


def test_switching_language_switches_the_talker_and_keeps_the_conversation(monkeypatch, tmp_path):
    gemini = FakeTalker([Heard("क्रोम खोलो", "hi", reply="ठीक है।")])
    sarvam = FakeTalker([Heard("குரோம் திற", "ta", reply="சரி.")])
    live, events, made = live_with(monkeypatch, tmp_path, {"gemini-live": gemini, "sarvam": sarvam})
    assert live._lane == "gemini-live"
    live.work(text="क्रोम खोलो")
    live.work(text="குரோம் திற")  # the person moves to Tamil
    assert [lane for lane, _ in made] == ["gemini-live", "sarvam"] and live._lane == "sarvam"
    assert gemini.closed and sarvam.turns == [("say", "குரோம் திற")]
    assert "[conversation] user: क्रोम खोलो" in sarvam.notes and "[conversation] flitli: ठीक है।" in sarvam.notes
    assert ("session", "Tamil via Sarvam") in events
    assert ("state", "speaking", "சரி.", "") in events
    live.stop()


def test_a_live_talker_that_hears_nothing_twice_hands_over_to_sarvam(monkeypatch, tmp_path):
    gemini = FakeTalker([Heard(""), Heard("")])
    live, events, made = live_with(monkeypatch, tmp_path, {"gemini-live": gemini, "sarvam": lambda: FakeTalker([])})
    live.work(pcm=first_words())
    assert live._lane == "gemini-live"
    live.work(pcm=first_words())
    assert live._lane == "sarvam"
    assert ("session", "Switched to Sarvam: the live model heard nothing twice") in events
    live.stop()


def test_the_sarvam_lane_shows_partials_and_starts_work_from_the_final_transcript(monkeypatch, tmp_path):
    sock = Socket([(3, "a.txt"), (99, "a.txt உருவாக்கு")])
    model = Fake(replies=['{"say": "சரி.", "calls": [{"name": "do_task", "args": {"brief": "Create a.txt with x"}}]}',
                          '{"say": "", "calls": []}'])
    doer = Fake(replies=['write "a.txt" <<EOF\nx\nEOF', 'done "ok"'])
    talker = SarvamTalker(model, SarvamStreamSTT("key", connect=connect_to(sock), quiet_s=0.2), language="ta")
    live, events, made = live_with(monkeypatch, tmp_path, {"gemini-live": talker, "sarvam": talker}, doer=doer)
    live.cfg.talker = "sarvam"
    live._lane = "sarvam"
    live.work(pcm=first_words())
    hearing = [e for e in events if e[:2] == ("state", "hearing") and e[3] == "partial"]
    assert hearing and hearing[0][2] == "a.txt"  # shown while they spoke
    assert ("heard", "a.txt உருவாக்கு") in events
    assert len(model.seen) == 2 and model.seen[0][-1].content == "a.txt உருவாக்கு"  # only the final one went on
    assert doer.seen[0][1].content.startswith("Create a.txt with x")
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "x\n"
    live.stop()


def test_a_language_without_a_voice_is_shown_and_said_so_once(monkeypatch, tmp_path):
    live, events, _ = live_with(monkeypatch, tmp_path, {"gemini-live": FakeTalker([]), "sarvam": FakeTalker([])},
                                speak=True)
    live._say_line("ᱥᱟᱱᱛᱟᱲᱤ", "sat")
    live._say_line("ᱟᱨ ᱢᱤᱫ", "sat")
    notes = [e for e in events if e[0] == "state" and "aren't available yet" in e[3]]
    assert len(notes) == 1 and "Santali" in notes[0][3]
