"""The first task took 17 to 62 seconds in real runs on Windows (#170), and
the timing line could not say where. It now shows the doer's setup, its model
calls and its actions; the list of apps on the computer is looked up once in a
while, not at the start of every task; and `flitli live` loads what the first
task needs while the person is still getting ready."""

from __future__ import annotations

import asyncio
import time

from test_voice_speed import CountingSTT, _live, quiet, tone, RATE

from flitli.hands import apps
from flitli.hands.agent import DoAgent, Hooks, Outcome
from flitli.live import Turn
from flitli.llm.fake import Fake
from flitli.voice import stt


# ------------------------------------------------------------ the list of apps
def counted(monkeypatch):
    calls = []
    real = apps.locate

    def locate(app):
        calls.append(app.name)
        return real(app)

    monkeypatch.setattr(apps, "locate", locate)
    return calls


def test_the_apps_are_looked_up_once_not_every_task(monkeypatch):
    calls = counted(monkeypatch)
    first = apps.installed()
    n = len(calls)
    assert n > 0
    assert apps.installed() == first and len(calls) == n  # the second task looks up nothing


def test_a_new_path_or_fresh_looks_again(monkeypatch):
    calls = counted(monkeypatch)
    apps.installed()
    n = len(calls)
    monkeypatch.setenv("PATH", "/nowhere")
    apps.installed()
    assert len(calls) == 2 * n
    apps.installed(fresh=True)
    assert len(calls) == 3 * n


def test_the_list_is_looked_up_again_after_a_while(monkeypatch):
    calls = counted(monkeypatch)
    apps.installed()
    n = len(calls)
    monkeypatch.setattr(apps, "INSTALLED_TTL_S", 0.0)
    apps.installed()
    assert len(calls) == 2 * n


def test_a_caller_cannot_change_the_kept_list(monkeypatch):
    found = apps.installed()
    found["made-up"] = "x"
    assert "made-up" not in apps.installed()


# ------------------------------------------------------------ where the doer's time goes
def run(agent, task):
    return asyncio.run(agent.run(task))


def test_the_doer_counts_its_model_calls_and_actions(tmp_path):
    def gui(goal):
        time.sleep(0.05)
        return "clicked"

    hooks = Hooks(confirm=lambda q: True, say=lambda s: None, gui=gui)
    agent = DoAgent(Fake(replies=["gui click Save", 'done "saved"']), hooks, str(tmp_path / "data"), cwd=str(tmp_path))
    out = run(agent, "save it")
    assert out.done and out.model_calls == 2
    assert out.model_ms >= 0 and out.first_model_ms <= out.model_ms
    assert out.screen_ms >= 40 and out.act_ms >= out.screen_ms


def test_the_timing_line_says_where_the_doer_spent_its_time():
    t = Turn(start=10.0, speech_end=9.0, text=11.0, first=12.0, end=20.0, what="agent", setup_ms=35)
    t.doer = Outcome(model_ms=5200, first_model_ms=2100, model_calls=3, act_ms=900, screen_ms=600)
    line = t.line()
    assert line.endswith("doer: setup 35 ms, 3 model calls 5200 ms (first 2100 ms), acting 900 ms (screen 600 ms)")
    t.doer = Outcome(model_ms=800, first_model_ms=800, model_calls=1, act_ms=20)
    assert t.line().endswith("doer: setup 35 ms, 1 model call 800 ms, acting 20 ms")
    assert "doer" not in Turn(start=1.0, end=2.0).line()


def test_a_real_task_prints_the_doer_part(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(stt, "make_stt", CountingSTT(["make a.txt"]))
    monkeypatch.setenv("FLITLI_TIMING", "1")
    live, _ = _live(tmp_path, monkeypatch, replies=('write "a.txt" <<EOF\nx\nEOF', 'done "ok"'))
    live.work(pcm=tone(0.4) + quiet(1.0), rate=RATE)
    err = capsys.readouterr().err
    assert "doer: setup" in err and "2 model calls" in err and "acting" in err
    assert live.turn.doer.model_calls == 2 and live.turn.setup_ms >= 0


# ------------------------------------------------------------ ready before the first task
def test_warm_start_loads_the_apps_and_the_model(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(apps, "installed", lambda fresh=False: seen.append("apps") or {})
    live, _ = _live(tmp_path, monkeypatch)
    live.warm_start().join(10)
    assert seen == ["apps"]
    assert live._model is not None
    assert live._take_model() is not None  # the first task uses it


def test_warm_start_never_fails(tmp_path, monkeypatch):
    def broken(fresh=False):
        raise OSError("no disk")

    monkeypatch.setattr(apps, "installed", broken)
    live, _ = _live(tmp_path, monkeypatch)
    live.warm_start().join(10)  # nothing raised; the first task just does it itself


def test_flitli_live_warms_up_at_start(monkeypatch, tmp_path):
    import sys
    import types

    import flitli.live as live_mod
    from flitli import cli

    made, started = [], []
    fake_overlay = types.ModuleType("flitli.overlay")
    fake_overlay.run = lambda make: made.append(make(lambda e: None, None)) or 0
    monkeypatch.setitem(sys.modules, "flitli.overlay", fake_overlay)
    import flitli

    monkeypatch.setattr(flitli, "overlay", fake_overlay, raising=False)  # `from . import overlay` reads this first
    monkeypatch.setattr("flitli.screen.control.dpi_aware", lambda: None)
    monkeypatch.setattr(live_mod.Live, "warm_start", lambda self: started.append(self))
    assert cli.main(["live", "--provider", "fake", "--no-screen", "--mute", "--cwd", str(tmp_path)]) == 0
    assert started and started[0] is made[0]
