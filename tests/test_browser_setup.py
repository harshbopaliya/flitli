"""Browser control setup: what `flitli doctor`, a task and the installer say
when agent-browser or its Chrome is missing. agent-browser itself is never run."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from flitli.hands import browser

INSTALLER = (Path(__file__).resolve().parents[1] / "install.ps1").read_text(encoding="utf-8")


def fake(monkeypatch, stdout="", code=0, binary="ab", on_path=("agent-browser", "npm")):
    monkeypatch.setattr(browser, "find_binary", lambda: binary)
    monkeypatch.setattr(browser.shutil, "which", lambda name: name if name in on_path else None)
    monkeypatch.setattr(browser.subprocess, "run",
                        lambda argv, **kw: subprocess.CompletedProcess(argv, code, stdout, ""))
    from flitli.hands import shell  # browser.run goes through shell.run_argv (#192)

    monkeypatch.setattr(shell, "run_argv", lambda argv, cwd, timeout_s, stopped=None, env=None, tree=True:
                        (code, stdout, "", ""))


def checks(status):
    return json.dumps({"checks": [{"id": "chrome.installed", "status": status}]})


def test_status_when_agent_browser_is_missing(monkeypatch):
    fake(monkeypatch, binary=None)
    assert browser.status() == f"not ready, agent-browser is not installed. Fix: {browser.INSTALL_HINT}"
    fake(monkeypatch, binary=None, on_path=())
    assert "install Node.js first" in browser.status()


def test_status_when_chrome_is_missing_or_present(monkeypatch):
    fake(monkeypatch, checks("fail"), code=1)
    assert browser.status() == "not ready, no Chrome browser found. Fix: agent-browser install"
    fake(monkeypatch, checks("pass"), code=1)  # another check may fail; Chrome is what counts
    assert browser.status() == "ready"


@pytest.mark.parametrize("output", ["", "Unknown command: doctor", "{}", '{"checks": []}', "[]"])
def test_status_when_chrome_cannot_be_checked(monkeypatch, output):
    fake(monkeypatch, output, binary="/x y/agent-browser", on_path=())
    said = browser.status()
    assert said.startswith("installed, but Chrome could not be checked")
    assert '"/x y/agent-browser" install' in said


def test_a_task_gets_one_sentence_naming_the_fix(monkeypatch):
    fake(monkeypatch, binary=None)
    said = browser.run(["open", "example.com"]).output
    assert said == browser.MISSING and browser.INSTALL_HINT in said and said.count(". ") == 0
    fake(monkeypatch, "engine_not_installed: Chrome not found. Checked:\n  - a\n  - b", code=1)
    assert browser.run(["open", "example.com"]).output == (
        "Browser control has no Chrome to use, so run `agent-browser install` to download it.")


def test_the_installer_asks_first_and_never_fails_on_the_browser():
    body = INSTALLER.split("function Install-Browser", 1)[1].split("\n    try {\n        if ($env:OS", 1)[0]
    assert body.index("Confirm-Optional") < body.index("install -g agent-browser\n")
    assert "Stop-Install" not in body and "catch {" in body
    assert "IsInputRedirected) { return $false }" in INSTALLER
    assert "$choices, 1)" in INSTALLER  # the default answer is No


def test_an_address_is_never_read_by_cmd_exe(tmp_path, monkeypatch):
    """`&` in a web address must reach agent-browser, not start a second command."""
    from flitli.hands import browser

    shim = tmp_path / "agent-browser.cmd"
    shim.write_text("@echo off\n")
    ran = []
    monkeypatch.setattr(browser, "find_binary", lambda: str(shim))
    monkeypatch.setattr(browser.shutil, "which", lambda name: "node" if name == "node" else None)
    from flitli.hands import shell

    monkeypatch.setattr(shell, "run_argv", lambda argv, cwd, timeout_s, stopped=None, env=None, tree=True:
                        ran.append(argv) or (0, "ok", "", ""))
    assert browser.run(["open", "https://x.test/?a=1&calc"]).code == 127 and ran == []  # nothing safe to start

    script = tmp_path / "node_modules" / "agent-browser" / "bin" / "agent-browser.js"
    script.parent.mkdir(parents=True)
    script.write_text("")
    browser.run(["open", "https://x.test/?a=1&calc"])
    assert ran[0][:2] == ["node", str(script)] and ran[0][-1] == "https://x.test/?a=1&calc"
