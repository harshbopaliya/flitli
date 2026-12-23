"""A report for every request: time, tokens and rupees, also when it is stopped. Offline."""

from __future__ import annotations

from types import SimpleNamespace

from flitli import report
from flitli.config import load
from flitli.live import Live, Turn
from flitli.voice.usage import VoiceUsage


def live_with(tmp_path, events, monkeypatch, **kw):
    cfg = load(None, provider="fake", stt="fake:x", data_dir=str(tmp_path / "data"))
    return Live(cfg, events.append, speak=kw.pop("speak", False), cwd=str(tmp_path), lanes=False, **kw)


def test_a_reflex_reports_no_tokens(tmp_path, monkeypatch):
    from flitli.screen import instant, open_app

    monkeypatch.setattr(open_app, "_index", open_app.Index([open_app.App("excel", "excel.exe")]))
    opened = []
    monkeypatch.setattr(instant, "do", lambda action, target=None: opened.append((action, target)) or
                        instant.Result(True, "Opened Excel"))
    events: list[tuple] = []
    live = live_with(tmp_path, events, monkeypatch, screen=True)
    live.work(text="excel kholo")
    assert opened == [("open_app", "excel")]
    saved = report.load(tmp_path / "data")
    assert len(saved) == 1 and saved[0].how == "reflex" and saved[0].result == "done" and saved[0].tokens == 0
    line = next(e[1] for e in events if e[0] == "report")
    assert "0 tokens" in line and "₹0" in line


def test_opening_an_app_is_said_in_the_persons_language(tmp_path, monkeypatch):
    from flitli.screen import instant, open_app

    monkeypatch.setattr(open_app, "_index", open_app.Index([open_app.App("excel", "excel.exe")]))
    monkeypatch.setattr(instant, "do", lambda action, target=None: instant.Result(True, "Opened Excel"))
    said = []
    live = live_with(tmp_path, [], monkeypatch, screen=True, speak=True)
    monkeypatch.setattr(live, "_say_line", lambda text, language, audio=None: said.append((text, language)))
    live.work(text="એક્સેલ ખોલો")
    live.work(text="open excel")
    assert said[0][1] == "gu" and "Excel" in said[0][0] and "ખુ" in said[0][0]
    assert said[1] == ("Opening Excel", "en")


def test_each_model_and_the_voice_are_listed_with_tokens_and_price():
    from flitli.hands.agent import Outcome

    usage = VoiceUsage(stt_seconds=6, stt_vendor="sarvam", tts_chars=40, tts_vendor="sarvam",
                       talker_calls=[("openai:gpt-6-luna", 1400, 40, 0)])
    out = Outcome(model_calls=3)
    out.models = [SimpleNamespace(name="openai:gpt-6-luna", calls=2, input_tokens=3000, output_tokens=60,
                                  cached_tokens=1000, ms=1800, cost_inr=0.02),
                  SimpleNamespace(name="openai:gpt-6.1-terra", calls=1, input_tokens=1700, output_tokens=50,
                                  cached_tokens=0, ms=1200, cost_inr=0.16)]
    out.add_voice_usage(usage)
    turn = Turn(start=10.5, speech_end=10.0, text=10.7, first=11.9, end=16.2, what="agent", doer=out)
    r = report.build(turn, usage, "open the report", "done")
    assert [p.name for p in r.parts] == ["listening", "talker", "doer", "doer", "speaking"]
    assert r.tokens == 1440 + 3060 + 1750 and not r.unknown
    assert abs(r.inr - (0.049 + out.talker_cost_inr + 0.02 + 0.16 + 0.12)) < 1e-6
    assert r.line().startswith("1.9 s to start · 6.2 s total · 6,250 tokens · ₹")
    assert "gpt-6.1-terra" in r.details() and "1,000 cached" in r.details()


def test_an_unknown_price_is_named_not_counted_as_zero():
    usage = VoiceUsage(talker_calls=[("openai:not-in-the-table", 100, 10, 0)])
    r = report.build(Turn(start=1.0, end=2.0), usage, "hi", "done")
    assert r.unknown == ["talker"] and "talker price unknown" in r.line()


def test_a_stopped_task_still_gets_a_report(tmp_path, monkeypatch):
    events: list[tuple] = []
    live = live_with(tmp_path, events, monkeypatch, screen=False)

    def stopped(*a, **k):
        import asyncio

        raise asyncio.CancelledError

    monkeypatch.setattr(live, "_run_doer", stopped)
    live.work(text="make a long report")
    assert report.load(tmp_path / "data")[0].result == "stopped"


def test_the_file_is_kept_short_and_a_damaged_line_is_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr(report, "KEEP", 3)
    for i in range(5):
        report.save(report.Report(f"task {i}", total_ms=1000 * i), tmp_path)
    assert [r.request for r in report.load(tmp_path)] == ["task 2", "task 3", "task 4"]
    with (tmp_path / report.FILE).open("a", encoding="utf-8") as f:
        f.write("{broken\n")
    assert len(report.load(tmp_path)) == 3
    assert "3 requests" in report.summary(report.load(tmp_path))


def test_a_report_that_cannot_be_saved_never_breaks_the_task(tmp_path, monkeypatch):
    events: list[tuple] = []
    live = live_with(tmp_path, events, monkeypatch, screen=False)
    monkeypatch.setattr(report, "save", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    monkeypatch.setattr(live, "_run_doer", lambda *a, **k: None)
    live.work(text="do something")
    assert any(e[0] == "report" for e in events)
