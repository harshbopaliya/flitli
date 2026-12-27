"""Run one shell command: PowerShell on Windows, sh elsewhere.

Commands that delete, overwrite system state, run downloaded code or publish
need the user's yes first (`needs_confirmation`)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

MAX_OUTPUT = 6000
TIMEOUT_S = 120.0

# Each pattern names a kind of command that can lose data, change the system
# or reach other people. Matching is on the lowercased command line.
RISKY: list[tuple[str, str]] = [
    (r"(^|[\s;&|(])(rm|rmdir|del|erase|rd|unlink|shred)(\s|$)", "deletes files"),
    (r"remove-item|clear-content|clear-recyclebin", "deletes files"),
    (r"(^|[\s;&|])(format|mkfs\S*|diskpart|fdisk|dd)(\s|$)", "touches a disk"),
    (r"(^|[\s;&|])(shutdown|reboot|halt|poweroff|restart-computer|stop-computer)(\s|$)", "turns the computer off"),
    (r"(^|[\s;&|])(sudo|runas|su)(\s|$)|start-process\b.*-verb\s+runas", "runs as administrator"),
    (r"(^|[\s;&|])(kill|pkill|killall|taskkill)(\s|$)|stop-process", "stops programs"),
    (r"reg(\.exe)?\s+(delete|add)|remove-itemproperty|set-itemproperty|new-itemproperty", "changes the registry"),
    (r"set-executionpolicy|bcdedit|netsh|sc(\.exe)?\s+(delete|config|stop)", "changes system settings"),
    (r"(curl|wget|iwr|invoke-webrequest|irm|invoke-restmethod)\b.*\|\s*(sh|bash|zsh|iex|invoke-expression|python)", "runs code from the internet"),
    (r"(^|[\s;&|])(iex|invoke-expression)(\s|$)", "runs generated code"),
    (r"git\s+(push|reset\s+--hard|clean\s+-\w*f)|git\s+branch\s+-d", "changes a git repository for good"),
    (r"(npm|pnpm|yarn|cargo|twine|gem)\s+publish", "publishes a package"),
    (r"(pip|pip3|npm|winget|choco|brew|apt|apt-get|dnf|pacman|scoop)\s+(uninstall|remove|purge)", "uninstalls software"),
    (r"(winget|choco|brew|apt|apt-get|dnf|pacman|scoop|npm\s+-g|npm\s+install\s+-g)\s+install|install\s+--global", "installs software"),
    (r"(^|[^>])>(?!>)\s*[^\s&|]", "overwrites a file"),
    (r"chmod\s+-r|chown\s+-r|icacls|takeown", "changes permissions"),
    (r"(send-mailmessage|sendmail|mailx?)\b", "sends email"),
]
# Redirection to the null device is not an overwrite.
_NULL = re.compile(r"\s(2>|>)\s*(\$null|nul|/dev/null)\b|2>&1", re.I)


def needs_confirmation(command: str) -> str | None:
    """Why `command` needs the user's yes, or None when it is read-only or
    only creates things."""
    line = _NULL.sub(" ", command.lower())
    for pattern, why in RISKY:
        if re.search(pattern, line):
            return why
    return None


@dataclass
class ShellResult:
    command: str
    code: int
    output: str

    def text(self) -> str:
        return f"exit {self.code}\n{self.output}".rstrip()


def shell_name() -> str:
    return "PowerShell" if sys.platform == "win32" else "sh"


# PowerShell writes output in the console code page unless told otherwise,
# which turns Hindi, Tamil and other scripts into "?????".
UTF8_PRELUDE = (
    "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
    "$OutputEncoding = [System.Text.Encoding]::UTF8; "
)


def argv_for(command: str) -> list[str]:
    if sys.platform == "win32":
        exe = shutil.which("pwsh") or shutil.which("powershell") or "powershell"
        return [exe, "-NoProfile", "-NonInteractive", "-Command", UTF8_PRELUDE + command]
    return [shutil.which("bash") or "/bin/sh", "-c", command]


def clip(text: str, limit: int = MAX_OUTPUT) -> str:
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n... [{len(text) - limit} characters cut] ...\n{text[-half:]}"


STOPPED = "[stopped by the user]"
POLL_S = 0.2  # how often a running command checks whether the user stopped the task (#190)


def kill_tree(proc: subprocess.Popen) -> None:
    """End `proc` and everything it started: a shell's command, a build's compilers."""
    if proc.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            import signal

            os.killpg(proc.pid, signal.SIGKILL)  # started in a session of its own
    except (OSError, ProcessLookupError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


def run_argv(argv, cwd: str | Path | None, timeout_s: float, stopped=None, env: dict | None = None,
             tree: bool = True):
    """Run `argv` and collect what it prints, checking every POLL_S whether the
    user stopped the task: then, and at the time limit, the whole process tree
    is ended at once (with tree=False only the process itself: a client whose
    helper must outlive it). Returns (exit code, stdout, stderr, why) where why
    is "stopped", "timeout" or "". Raises OSError when it can't start."""
    import time

    proc = subprocess.Popen(argv, cwd=str(cwd) if cwd is not None else None, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                            errors="replace", env=env, start_new_session=tree and sys.platform != "win32")
    end = time.monotonic() + timeout_s
    why = ""
    while True:
        try:
            out, err = proc.communicate(timeout=POLL_S)
            break
        except subprocess.TimeoutExpired:
            if stopped is not None and stopped():
                why = "stopped"
            elif time.monotonic() >= end:
                why = "timeout"
            if why:
                if tree:
                    kill_tree(proc)
                else:
                    proc.kill()
                try:
                    out, err = proc.communicate(timeout=5)
                except subprocess.TimeoutExpired:  # a grandchild still holds the pipe
                    out, err = "", ""
                break
    return proc.returncode, out or "", err or "", why


def run(command: str, cwd: str | Path | None = None, timeout_s: float = TIMEOUT_S, stopped=None) -> ShellResult:
    """Run `command` in the shell. `stopped()` True ends it at once (#190)."""
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    try:
        code, stdout, stderr, why = run_argv(argv_for(command), cwd or Path.home(), timeout_s, stopped, env)
    except OSError as exc:
        return ShellResult(command, 127, f"could not start the shell: {exc}")
    out = stdout + (("\n" + stderr) if stderr.strip() else "")
    if why == "stopped":
        return ShellResult(command, 130, clip((out.strip() + "\n" + STOPPED).strip()))
    if why == "timeout":
        return ShellResult(command, 124, clip(out + f"\n[stopped after {timeout_s:.0f} s]"))
    return ShellResult(command, code, clip(out.strip()))
