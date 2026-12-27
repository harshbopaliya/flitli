"""flitli doctor --live (#174): each live voice service tried with one short
text turn, and a plain line for each. Offline: fake talkers."""

from __future__ import annotations

import asyncio

from flitli import cli
from flitli.config import load
from flitli.voice import live_check
from flitli.voice.reply_audio import ReplyAudio
from flitli.voice.session import Heard


class Talker:
    def __init__(self, reply="OK", audio_s=0.0, fail=None, hang=False, model="gemini-4-live"):
        self.reply, self.audio_s, self.fail, self.hang, self.model = reply, audio_s, fail, hang, model
        self.opened = self.closed = False
        self.said = []
        self.on_audio = "player"

    async def open(self, notes=()):
        if self.fail == "open":
            raise RuntimeError("received 1007 (invalid frame payload data) the model is not supported")
        self.opened = True

    async def say(self, text):
        self.said.append(text)
        if self.hang:
            await asyncio.sleep(60)
        if self.fail == "say":
            raise RuntimeError("HTTP 400: bad request")
        audio = None
        if self.audio_s:
            audio = ReplyAudio(24000)
            audio.add(b"\0\0" * int(24000 * self.audio_s))
            audio.finish()
        return Heard(text, reply=self.reply, audio=audio)

    async def close(self):
        self.closed = True


def keys(monkeypatch, *names):
    for env in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY", "SARVAM_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(env, raising=False)
    for env in names:
        monkeypatch.setenv(env, "k")


def test_each_service_with_a_key_is_tried_once(monkeypatch):
    keys(monkeypatch, "GEMINI_API_KEY", "OPENAI_API_KEY")
    made = {}

    def make(cfg, lane):
        made[lane] = Talker(audio_s=0.8 if lane == "gemini-live" else 0)
        return made[lane]

    checks = live_check.run(load(None), make=make)
    by = {c.lane: c for c in checks}
    assert set(made) == {"gemini-live", "openai-live"}
    assert by["gemini-live"].ok and by["gemini-live"].reply == "OK" and abs(by["gemini-live"].audio_s - 0.8) < 0.01
    assert by["openai-live"].ok and by["openai-live"].audio_s == 0
    assert by["sarvam"].skipped == "no SARVAM_API_KEY and a model key"
    for t in made.values():
        assert t.opened and t.closed and t.said == [live_check.PROMPT]
        assert t.on_audio is None  # measured, not played


def test_a_failure_shows_the_servers_own_words(monkeypatch):
    keys(monkeypatch, "GEMINI_API_KEY")
    t = Talker(fail="open")
    checks = live_check.run(load(None), lanes=("gemini-live",), make=lambda cfg, lane: t)
    assert not checks[0].ok and "1007" in checks[0].error and t.closed
    assert checks[0].line().startswith("  Gemini Live (gemini-4-live): FAILED.")


def test_no_answer_is_a_timeout_not_a_hang(monkeypatch):
    keys(monkeypatch, "GEMINI_API_KEY")
    checks = live_check.run(load(None), lanes=("gemini-live",), make=lambda cfg, lane: Talker(hang=True),
                            timeout_s=0.2)
    assert not checks[0].ok and checks[0].error == "no answer in 0.2 s"


def test_connected_but_silent_is_a_failure(monkeypatch):
    keys(monkeypatch, "GEMINI_API_KEY")
    checks = live_check.run(load(None), lanes=("gemini-live",), make=lambda cfg, lane: Talker(reply=""))
    assert not checks[0].ok and checks[0].error == "it connected but sent no reply"


def test_the_lines_read_plainly():
    ok = live_check.Check("openai-live", "gpt-realtime-2", ok=True, reply="OK", open_ms=410, reply_ms=820, audio_s=0.6)
    assert ok.line() == '  OpenAI Realtime (gpt-realtime-2): OK, connected in 410 ms, replied "OK" in 820 ms, 0.6 s of its own voice'
    assert live_check.Check("sarvam", skipped="no SARVAM_API_KEY").line() == "  Sarvam: not tried, no SARVAM_API_KEY"


def test_doctor_live_runs_it_and_fails_when_one_failed(monkeypatch, capsys):
    keys(monkeypatch, "GEMINI_API_KEY")
    monkeypatch.setattr(live_check, "run", lambda cfg, lanes=live_check.LANES, make=None: [
        live_check.Check("gemini-live", ok=True, reply="OK"), live_check.Check("openai-live", error="HTTP 401: bad key"),
        live_check.Check("sarvam", skipped="no SARVAM_API_KEY")])
    assert cli.main(["doctor", "--live"]) == 1
    out = capsys.readouterr().out
    assert "Gemini Live: OK" in out and "OpenAI Realtime: FAILED. HTTP 401: bad key" in out and "Sarvam: not tried" in out


def test_doctor_live_with_no_keys_says_so(monkeypatch, capsys):
    keys(monkeypatch)
    assert cli.main(["doctor", "--live"]) == 1
    assert "No live voice service has a key set." in capsys.readouterr().out


# ------------------------------------------------------------ --hear (#182)
class Hearer(Talker):
    def __init__(self, text="chrome kholo", language="hi", **kw):
        super().__init__(**kw)
        self.text, self.language, self.heard_pcm = text, language, []

    async def hear(self, pcm, rate=16000):
        self.heard_pcm.append((len(pcm), rate))
        return Heard(self.text, self.language, reply=self.reply)


def test_hear_sends_the_same_recording_to_each_talker(monkeypatch, capsys):
    keys(monkeypatch, "GEMINI_API_KEY", "OPENAI_API_KEY")
    made = {}

    def make(cfg, lane):
        made[lane] = Hearer(text="chrome kholo" if lane == "gemini-live" else "", reply="Theek hai.")
        return made[lane]

    pcm = b"\0\0" * 16000
    assert live_check.hear_main(load(None), make=make, listen=lambda: pcm) == 0
    out = capsys.readouterr().out
    assert "Recorded 1.0 s." in out
    assert 'Gemini Live (gemini-4-live): heard "chrome kholo" (hi) in' in out and 'replied "Theek hai."' in out
    assert "OpenAI Realtime (gemini-4-live): heard no words in" in out
    assert "Sarvam: not tried" in out
    assert all(t.heard_pcm == [(len(pcm), 16000)] for t in made.values())


def test_hear_with_nothing_said_stops_early(monkeypatch, capsys):
    keys(monkeypatch, "GEMINI_API_KEY")
    made = []
    assert live_check.hear_main(load(None), make=lambda cfg, lane: made.append(1), listen=lambda: b"") == 1
    assert "Nothing was heard" in capsys.readouterr().out and made == []


def test_hear_without_a_microphone_says_so(monkeypatch, capsys):
    keys(monkeypatch, "GEMINI_API_KEY")

    def broken():
        raise RuntimeError('the microphone needs the voice extra: pip install -e ".[voice]"')

    assert live_check.hear_main(load(None), listen=broken) == 1
    assert "The microphone didn't record: the microphone needs the voice extra" in capsys.readouterr().out


def test_hear_failure_shows_the_error(monkeypatch, capsys):
    keys(monkeypatch, "GEMINI_API_KEY")
    t = Hearer(fail="open")
    assert live_check.hear_main(load(None), lanes=("gemini-live",), make=lambda cfg, lane: t,
                                listen=lambda: b"\0\0" * 1600) == 1
    assert "FAILED." in capsys.readouterr().out


def test_doctor_hear_is_wired(monkeypatch):
    called = []
    monkeypatch.setattr(live_check, "hear_main", lambda cfg: called.append(cfg) or 0)
    assert cli.main(["doctor", "--hear"]) == 0 and called
