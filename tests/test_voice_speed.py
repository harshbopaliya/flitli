"""Speed work: early start while talking, the end-of-speech wait, timings and
`flitli doctor --speed`. No microphone, screen or network: all fakes."""

from __future__ import annotations

import array
import json
import threading

import pytest

from conftest import last_state

from flitli import bench, cli
from flitli.config import load
from flitli.live import Live
from flitli.voice import mic, stt
from flitli.voice.stt import Transcript

RATE = 16000


def tone(seconds: float, loud: int = 3000) -> bytes:
    n = int(RATE * seconds)
    return array.array("h", [loud if i % 2 else -loud for i in range(n)]).tobytes()


def quiet(seconds: float) -> bytes:
    return b"\0\0" * int(RATE * seconds)


# ------------------------------------------------------------ mic
def test_silence_wait_is_configurable(monkeypatch):
    monkeypatch.delenv("FLITLI_SILENCE_MS", raising=False)
    assert mic.silence_s() == 0.75  # #197: was 1.0
    monkeypatch.setenv("FLITLI_SILENCE_MS", "700")
    assert mic.silence_s() == 0.7
    monkeypatch.setenv("FLITLI_SILENCE_MS", "50")  # too short cuts people off
    assert mic.silence_s() == 0.3
    monkeypatch.setenv("FLITLI_SILENCE_MS", "soon")
    assert mic.silence_s() == 0.75


def test_vad_reports_start_and_one_early_look_per_pause():
    vad = mic.Vad(early_s=0.3, early_max=2)
    audio = quiet(0.3) + tone(0.4) + quiet(0.5) + tone(0.3) + quiet(0.5) + tone(0.3) + quiet(0.5)
    block = RATE // 20 * 2  # 50 ms, as the microphone sends it
    events = [vad.feed(audio[i : i + block]) for i in range(0, len(audio), block)]
    assert [e for e in events if e] == ["start", "pause", "pause"]  # at most two looks
    assert events.index("pause") == 19  # the block ending at 1.0 s: 0.3 s after the speech ended at 0.7 s


def test_trailing_silence_and_speech():
    pcm = tone(0.5) + quiet(0.4)
    assert abs(mic.trailing_silence(pcm) - 0.4) < 0.06
    assert mic.has_speech(pcm)
    assert not mic.has_speech(quiet(0.5))
    assert not mic.has_speech(b"")


# ------------------------------------------------------------ live: early start
class CountingSTT:
    def __init__(self, texts: list[str]):
        self.texts, self.calls = texts, []

    def __call__(self, spec, cfg, client=None):
        outer = self

        class One:
            async def transcribe(self, pcm: bytes, rate: int = RATE) -> Transcript:
                outer.calls.append(len(pcm))
                return Transcript(outer.texts.pop(0), "en")

        return One()


def _live(tmp_path, monkeypatch, replies=('done "ok"',)):
    monkeypatch.setenv("FLITLI_FAKE_REPLIES", "\n---\n".join(replies))
    cfg = load(None, provider="fake", stt="fake:unused")
    events: list[tuple] = []
    return Live(cfg, events.append, speak=False, cwd=str(tmp_path), screen=False), events


def test_live_registers_mic_hooks(tmp_path, monkeypatch):
    live, _ = _live(tmp_path, monkeypatch)
    assert mic.hooks.speech == live.prepare and mic.hooks.pause == live.early_hear


def test_early_transcript_is_used_when_nothing_more_is_said(tmp_path, monkeypatch):
    fake = CountingSTT(["open notes"])
    monkeypatch.setattr(stt, "make_stt", fake)
    live, events = _live(tmp_path, monkeypatch)
    speech = tone(0.6) + quiet(0.35)
    live.early_hear(speech)  # at the short pause, while still recording
    live.work(pcm=speech + quiet(0.65), rate=RATE)  # the rest was quiet
    assert len(fake.calls) == 1  # no second speech-to-text call after the person stopped
    assert ("heard", "open notes") in events
    assert live.turn.early


def test_early_transcript_is_dropped_when_the_person_goes_on(tmp_path, monkeypatch):
    fake = CountingSTT(["scroll down", "scroll down and open the report"])
    monkeypatch.setattr(stt, "make_stt", fake)
    live, events = _live(tmp_path, monkeypatch)
    tried: list[str] = []
    monkeypatch.setattr(live, "_reflex", lambda task: tried.append(task) or False)
    first = tone(0.5) + quiet(0.35)
    live.early_hear(first)
    live.work(pcm=first + tone(0.8) + quiet(1.0), rate=RATE)
    assert len(fake.calls) == 2
    assert tried == ["scroll down and open the report"]  # the partial command never ran
    assert ("heard", "scroll down") not in events
    assert not live.turn.early


def test_early_look_is_off_with_env_or_while_busy(tmp_path, monkeypatch):
    fake = CountingSTT(["x"])
    monkeypatch.setattr(stt, "make_stt", fake)
    live, _ = _live(tmp_path, monkeypatch)
    monkeypatch.setenv("FLITLI_EARLY_STT", "0")
    live.early_hear(tone(0.5))
    assert fake.calls == [] and live._early is None


def test_prepare_warms_the_model_and_reads_ahead(tmp_path, monkeypatch):
    import flitli.llm as llm

    made, warmed, read = [], [], threading.Event()
    real = llm.get_model

    def get_model(spec, cfg, client=None):
        m = real(spec, cfg, client)

        async def warm() -> None:
            warmed.append(m)

        m.warm = warm
        made.append(m)
        return m

    monkeypatch.setattr(llm, "get_model", get_model)
    live, events = _live(tmp_path, monkeypatch)
    live.prefetch = read.set
    live.prepare()
    live._warming.join(2)
    assert read.wait(2)
    assert warmed == made and len(made) == 1
    live.work(text="kuch karo")
    assert len(made) == 1  # the task used the warmed model
    assert last_state(events)[1] == "done"


def test_prepare_does_nothing_during_a_task(tmp_path, monkeypatch):
    live, _ = _live(tmp_path, monkeypatch)
    called = []
    live.prefetch = lambda: called.append(1)
    monkeypatch.setattr(type(live), "busy", property(lambda self: True))
    live.prepare()
    assert live._warming is None and called == []


def test_prepare_reuses_warmup_during_and_after_startup(tmp_path, monkeypatch):
    live, _ = _live(tmp_path, monkeypatch)
    started, release = threading.Event(), threading.Event()
    calls = []

    def warm():
        calls.append(1)
        started.set()
        release.wait(2)
        live._model = object()

    monkeypatch.setattr(live, "_warm", warm)
    live.prepare()
    assert started.wait(2)
    startup = live._warming
    live.prepare()
    assert live._warming is startup
    release.set()
    startup.join(2)
    live.prepare()
    assert live._warming is startup and calls == [1]


def test_timing_line(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(stt, "make_stt", CountingSTT(["hello"]))
    monkeypatch.setenv("FLITLI_TIMING", "1")
    live, _ = _live(tmp_path, monkeypatch)
    live.work(pcm=tone(0.4) + quiet(1.0), rate=RATE)
    err = capsys.readouterr().err
    assert "flitli timing: from end of speech:" in err
    assert "waited for silence" in err and "transcript" in err and "first step" in err and "(agent)" in err
    assert live.turn.first >= live.turn.text >= live.turn.start > live.turn.speech_end


# ------------------------------------------------------------ bench
def _skip(*_args) -> None:
    raise bench.Skip("not here")


def test_bench_times_each_part_with_one_model_call(tmp_path, monkeypatch):
    from flitli.llm.fake import Fake

    model = Fake(replies=["ok"])
    rows = bench.run(load(None, provider="fake"), model=model, elements=lambda: None, shot=_skip)
    by = {r.part: r for r in rows}
    assert len(model.seen) == 1
    assert by["model"].status == "ok" and by["first_word"].ms is not None
    assert by["elements"].status == "ok"
    assert by["screenshot"].status == "skipped: not here" and by["screenshot"].ms is None
    text = bench.report(rows, "fake:demo")
    assert "one small model call" in text and "skipped: not here" in text


def test_bench_verdict_names_the_slowest_part():
    rows = [bench.Row("model", 2400.0, "ok"), bench.Row("elements", 90.0, "ok"), bench.Row("screenshot", None, "skipped: x")]
    assert bench.verdict(rows).startswith("The slowest part is model reply at 2400 ms.")
    rows[0].ms = 300.0
    assert bench.verdict(rows).startswith("All good")


def test_bench_failure_is_a_plain_line():
    def boom() -> None:
        raise RuntimeError("no screen")

    assert bench.timed("screenshot", boom).status == "failed: no screen"


def test_doctor_speed_json(monkeypatch, capsys):
    monkeypatch.setattr(bench, "read_elements", _skip)
    monkeypatch.setattr(bench, "screenshot", _skip)
    assert cli.main(["doctor", "--speed", "--json", "--provider", "fake"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["model_calls_at_most"] == 1
    assert [p["part"] for p in out["parts"]] == ["model", "first_word", "elements", "screenshot"]
    assert out["verdict"]


@pytest.mark.parametrize("argv", [["doctor", "--speed", "--provider", "fake"]])
def test_doctor_speed_table(argv, monkeypatch, capsys):
    monkeypatch.setattr(bench, "read_elements", _skip)
    monkeypatch.setattr(bench, "screenshot", _skip)
    assert cli.main(argv) == 0
    out = capsys.readouterr().out
    assert "model reply" in out and " ms" in out and "one small model call" in out


def test_doctor_speed_compares_models(monkeypatch, capsys):
    from flitli.llm.fake import Fake

    monkeypatch.setattr(bench, "read_elements", _skip)
    monkeypatch.setattr(bench, "screenshot", _skip)
    seen = []

    class Counting(Fake):
        async def stream(self, messages, max_tokens=1500):
            self.usage.input_tokens, self.usage.output_tokens = 12, 1
            yield "ok"

    def fake_get_model(spec, cfg, client=None):
        seen.append((spec, cfg.reasoning))
        return Counting(model=spec.split(":", 1)[1])

    monkeypatch.setattr("flitli.llm.get_model", fake_get_model)
    argv = ["doctor", "--speed", "--provider", "fake:a", "--provider", "fake:b", "--reasoning", "off",
            "--reasoning", "high", "--runs", "3"]
    assert cli.main(argv) == 0
    assert seen == [("fake:a", "off"), ("fake:a", "high"), ("fake:b", "off"), ("fake:b", "high")]
    out = capsys.readouterr().out
    assert "4 models" in out and "median of 3" in out and "Fastest to the first word" in out
    assert "12 / 1" in out and "₹0.00" in out
    assert cli.main([*argv, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert [(m["spec"], m["reasoning"]) for m in data["models"]][:2] == [("fake:a", "off"), ("fake:a", "high")]
    assert data["models"][0]["runs"] == 3 and data["models"][0]["first_word_ms"] is not None


def test_doctor_speed_one_model_shows_tokens_and_cost(monkeypatch, capsys):
    monkeypatch.setattr(bench, "read_elements", _skip)
    monkeypatch.setattr(bench, "screenshot", _skip)
    assert cli.main(["doctor", "--speed", "--provider", "fake", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["reasoning"] == "off" and out["cost_inr"] == 0.0 and out["input_tokens"] == 0
