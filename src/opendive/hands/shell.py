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


def run(command: str, cwd: str | Path | None = None, timeout_s: float = TIMEOUT_S) -> ShellResult:
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    try:
        proc = subprocess.run(
            argv_for(command),
            cwd=str(cwd or Path.home()),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            stdin=subprocess.DEVNULL,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        return ShellResult(command, 124, clip(out + f"\n[stopped after {timeout_s:.0f} s]"))
    except OSError as exc:
        return ShellResult(command, 127, f"could not start the shell: {exc}")
    out = proc.stdout + (("\n" + proc.stderr) if proc.stderr.strip() else "")
    return ShellResult(command, proc.returncode, clip(out.strip()))
