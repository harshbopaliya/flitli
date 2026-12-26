"""The browser through agent-browser (vendor/agent-browser, Apache-2.0).

agent-browser is a CLI: `open URL`, `snapshot -i` (the page as text with a
ref such as @e1 per element), `click @e1`, `fill @e2 "text"`, `get url`.
The browser stays open between commands, so each step is one short call and
the model reads text, not screenshots."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from ..llm.base import scrub
from .shell import ShellResult, clip

# The two steps in README.md. Windows PowerShell 5 does not know `&&`.
INSTALL_HINT = ("; " if sys.platform == "win32" else " && ").join(
    ("npm install -g agent-browser", "agent-browser install"))
MISSING = f"Browser control is not set up, so run `{INSTALL_HINT}` to install agent-browser."
# Subcommands that only read. Everything else may change a page.
READ_ONLY = {"snapshot", "get", "screenshot", "title", "url", "find", "is", "wait", "tab", "tabs"}
SESSION = "flitli"
PROFILE_SESSION = "flitli-profile"
PROFILE_WARNING = (
    "Attach to your signed-in Chrome browser? The AI model will see text from the pages "
    "you open here (including signed-in accounts). Flitli never enters passwords; sign in yourself if asked."
)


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


def _direct(binary: str) -> list[str] | None:
    """How to start `binary` without cmd.exe. npm installs a .cmd launcher on
    Windows, and cmd.exe runs what follows an `&` in a web address as a second
    command, so the script behind it is started with node. None: not found."""
    if not binary.lower().endswith((".cmd", ".bat")):
        return [binary]
    script = Path(binary).parent / "node_modules" / "agent-browser" / "bin" / "agent-browser.js"
    node = shutil.which("node")
    return [node, str(script)] if node and script.is_file() else None


def _browser_step(binary: str) -> str:
    """The command that downloads the Chrome agent-browser drives."""
    if shutil.which("agent-browser"):
        return "agent-browser install"
    return f'& "{binary}" install' if sys.platform == "win32" else f'"{binary}" install'


def _has_chrome(binary: str) -> bool | None:
    """What `agent-browser doctor` says about Chrome; None when it can't tell.
    Offline and quick: no network, no browser is opened."""
    try:
        proc = subprocess.run(
            [*(_direct(binary) or [binary]), "doctor", "--offline", "--quick", "--json"], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=20, stdin=subprocess.DEVNULL,
        )
        checks = json.loads(proc.stdout)["checks"]
        status = next(c["status"] for c in checks if c["id"] == "chrome.installed")
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, StopIteration):
        return None
    return {"pass": True, "fail": False}.get(status)


def status() -> str:
    """One line for `flitli doctor`: ready or not, and the command that fixes it."""
    binary = find_binary()
    if binary is None:
        first = "" if shutil.which("npm") else " (install Node.js first: it provides npm)"
        return f"not ready, agent-browser is not installed. Fix: {INSTALL_HINT}{first}"
    chrome = _has_chrome(binary)
    if chrome is None:
        return f"installed, but Chrome could not be checked. If browsing fails, run: {_browser_step(binary)}"
    if not chrome:
        return f"not ready, no Chrome browser found. Fix: {_browser_step(binary)}"
    return "ready"


def contains_secret(args: list[str]) -> bool:
    """True when `fill`/`type` arguments appear to contain an environment key or token."""
    if not args or args[0].lower() not in {"fill", "type"}:
        return False
    return any(scrub(arg) != arg for arg in args[1:])


def build_argv(
    binary: str,
    args: list[str],
    *,
    auto_connect: bool = False,
    cdp: str = "",
) -> list[str]:
    """Assemble agent-browser CLI arguments, isolating default sessions from opt-in profile connections."""
    if cdp:
        return [binary, "--session", PROFILE_SESSION, "--cdp", cdp, *args]
    if auto_connect:
        return [binary, "--session", PROFILE_SESSION, "--auto-connect", *args]
    return [binary, "--session", SESSION, *args]


def run(
    args: list[str],
    timeout_s: float = 90.0,
    *,
    auto_connect: bool = False,
    cdp: str = "",
    stopped=None,
) -> ShellResult:
    line = "browser " + " ".join(args)
    binary = find_binary()
    if binary is None:
        return ShellResult(line, 127, MISSING)
    if not args:
        return ShellResult(line, 2, "browser needs a subcommand, e.g. browser open example.com")
    argv = build_argv(binary, args, auto_connect=auto_connect, cdp=cdp)
    start = _direct(binary)
    if start is None:
        return ShellResult(line, 127, f"This agent-browser can't be started safely. Install it again: {INSTALL_HINT}")
    argv[:1] = start
    from .shell import STOPPED, run_argv

    try:  # a stop ends the command at once (#192); the browser it drives stays open
        code, stdout, stderr, why = run_argv(argv, None, timeout_s, stopped, tree=False)
    except OSError as exc:
        return ShellResult(line, 127, f"could not start agent-browser: {exc}")
    if why == "timeout":
        return ShellResult(line, 124, f"[agent-browser stopped after {timeout_s:.0f} s]")
    out = stdout + (("\n" + stderr) if stderr.strip() else "")
    if why == "stopped":
        return ShellResult(line, 130, clip((out.strip() + "\n" + STOPPED).strip()))
    if code and ("engine_not_installed" in out or "Chrome not found" in out):
        out = f"Browser control has no Chrome to use, so run `{_browser_step(binary)}` to download it."
    return ShellResult(line, code, clip(out.strip()))
