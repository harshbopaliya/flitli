"""The browser through agent-browser (vendor/agent-browser, Apache-2.0).

agent-browser is a CLI: `open URL`, `snapshot -i` (the page as text with a
ref such as @e1 per element), `click @e1`, `fill @e2 "text"`, `get url`.
The browser stays open between commands, so each step is one short call and
the model reads text, not screenshots."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from .shell import ShellResult, clip

INSTALL_HINT = "npm install -g agent-browser && agent-browser install"
# Subcommands that only read. Everything else may change a page.
READ_ONLY = {"snapshot", "get", "screenshot", "title", "url", "find", "is", "wait", "tab", "tabs"}
SESSION = "flitli"


def find_binary() -> str | None:
    """agent-browser on PATH, FLITLI_AGENT_BROWSER, or a build of the
    vendored source (cargo build --release in vendor/agent-browser/cli)."""
    env = os.environ.get("FLITLI_AGENT_BROWSER")
    if env and Path(env).is_file():
        return env
    found = shutil.which("agent-browser")
    if found:
        return found
    exe = "agent-browser.exe" if sys.platform == "win32" else "agent-browser"
    repo = Path(__file__).resolve().parents[3]
    built = repo / "vendor" / "agent-browser" / "cli" / "target" / "release" / exe
    return str(built) if built.is_file() else None


def available() -> bool:
    return find_binary() is not None


def run(args: list[str], timeout_s: float = 90.0) -> ShellResult:
    line = "browser " + " ".join(args)
    binary = find_binary()
    if binary is None:
        return ShellResult(line, 127, f"agent-browser is not installed. Install it with: {INSTALL_HINT}")
    if not args:
        return ShellResult(line, 2, "browser needs a subcommand, e.g. browser open example.com")
    argv = [binary, "--session", SESSION, *args]
    try:
        proc = subprocess.run(
            argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout_s, stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return ShellResult(line, 124, f"[agent-browser stopped after {timeout_s:.0f} s]")
    except OSError as exc:
        return ShellResult(line, 127, f"could not start agent-browser: {exc}")
    out = proc.stdout + (("\n" + proc.stderr) if proc.stderr.strip() else "")
    return ShellResult(line, proc.returncode, clip(out.strip()))
