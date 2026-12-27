"""Stop at once, even in the middle of a long command (#190). A `run` or
`app` step that is already running is ended within a moment of a stop, with
everything it started, and the model is told the user stopped it."""

from __future__ import annotations

import asyncio
import json
import sys
import threading
import time

from test_hands import _agent

from flitli.hands import apps, shell

PY = sys.executable.replace("\\", "/")


def stop_after(seconds: float):
    flag = threading.Event()
    threading.Timer(seconds, flag.set).start()
    return flag.is_set


def sleeper(seconds: int = 30) -> str:
    code = f"import time; time.sleep({seconds})"
    return f'& "{PY}" -c "{code}"' if sys.platform == "win32" else f'"{PY}" -c "{code}"'


def test_a_running_command_ends_soon_after_a_stop(tmp_path):
    start = time.monotonic()
    res = shell.run(sleeper(), cwd=tmp_path, stopped=stop_after(0.3))
    took = time.monotonic() - start
    assert took < 5, took  # not the 30 s it would have run
    assert res.code == 130 and shell.STOPPED in res.output


def test_what_it_printed_before_the_stop_is_kept():
    code = "import sys, time; print('half done'); sys.stdout.flush(); time.sleep(30)"
    code_, out, err, why = shell.run_argv([sys.executable, "-c", code], None, 60, stop_after(1.0))
    assert why == "stopped" and "half done" in out


def test_everything_the_command_started_is_ended(tmp_path):
    marker = tmp_path / "late.txt"
    child = f"import time; time.sleep(2); open({str(marker)!r}, 'w').write('x')"
    parent = (f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {child!r}]); "
              "time.sleep(30)")
    _, _, _, why = shell.run_argv([sys.executable, "-c", parent], tmp_path, 60, stop_after(0.6))
    assert why == "stopped"
    time.sleep(3)
    assert not marker.exists()  # the grandchild was ended too


def test_the_time_limit_still_applies():
    res = shell.run(sleeper(), timeout_s=0.5)
    assert res.code == 124 and "[stopped after" in res.output


def test_a_command_that_finishes_is_unchanged(tmp_path):
    cmd = f'& "{PY}" -c "print(42)"' if sys.platform == "win32" else f'"{PY}" -c "print(42)"'
    res = shell.run(cmd, cwd=tmp_path, stopped=lambda: False)
    assert res.code == 0 and res.output == "42"


def test_without_a_stop_check_it_still_runs():
    _, out, _, why = shell.run_argv([sys.executable, "-c", "print('ok')"], None, 30)
    assert why == "" and out.strip() == "ok"


def test_an_app_command_ends_on_a_stop(monkeypatch):
    app = apps.AppCLI("slowtool", "a slow converter", "--go", ("slowtool",))
    monkeypatch.setattr(apps, "lookup", lambda name: app)
    monkeypatch.setattr(apps, "locate", lambda a: sys.executable)
    start = time.monotonic()
    res = apps.run("slowtool", ["-c", "import time; time.sleep(30)"], stopped=stop_after(0.3))
    assert time.monotonic() - start < 5
    assert res.code == 130 and shell.STOPPED in res.output


def test_the_task_stops_in_the_middle_of_a_step(tmp_path):
    agent, model, said, asked = _agent(tmp_path, ["run " + json.dumps(sleeper()), 'done "finished"'])
    agent.hooks.stopped = stop_after(0.5)
    start = time.monotonic()
    out = asyncio.run(agent.run("do the slow thing"))
    assert time.monotonic() - start < 6
    assert not out.done and out.summary == "Stopped by the user."
    assert not any("finished" in s for s in said)


# ---------------------------------------------------------------- browser steps (#192)
def test_a_browser_step_ends_on_a_stop(tmp_path, monkeypatch):
    from flitli.hands import browser

    monkeypatch.setattr(browser, "find_binary", lambda: sys.executable)
    monkeypatch.setattr(browser, "_direct", lambda binary: [sys.executable, "-c", "import time; time.sleep(30)", "--"])
    start = time.monotonic()
    res = browser.run(["open", "https://example.com"], stopped=stop_after(0.3))
    assert time.monotonic() - start < 5
    assert res.code == 130 and shell.STOPPED in res.output


def test_a_browser_step_leaves_its_helper_running(tmp_path):
    marker = tmp_path / "helper.txt"
    helper = f"import time; time.sleep(1.5); open({str(marker)!r}, 'w').write('alive')"
    client = (f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {helper!r}]); "
              "time.sleep(30)")
    _, _, _, why = shell.run_argv([sys.executable, "-c", client], tmp_path, 60, stop_after(0.5), tree=False)
    assert why == "stopped"
    deadline = time.monotonic() + 6
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(0.1)
    assert marker.read_text() == "alive"  # the browser's helper outlives the stopped command
