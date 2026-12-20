"""Run one shell command: PowerShell on Windows, sh elsewhere.

Commands that delete, overwrite system state, run downloaded code or publish
need the user's yes first (`needs_confirmation`), along with a plain-language
preview (`preview_command`) of what will change."""

from __future__ import annotations

import glob
import os
import re
import shlex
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
_PREVIEW_LIMIT = 5


def needs_confirmation(command: str) -> str | None:
    """Why `command` needs the user's yes, or None when it is read-only or
    only creates things."""
    line = _NULL.sub(" ", command.lower())
    for pattern, why in RISKY:
        if re.search(pattern, line):
            return why
    return None


def _split_tokens(command: str) -> list[str]:
    try:
        # Keep backslashes intact for UNC shares and PowerShell commands on all platforms.
        posix = (
            sys.platform != "win32"
            and "\\\\" not in command
            and not re.search(r"\b(remove-item|clear-content|clear-recyclebin|stop-process)\b", command, re.I)
        )
        return shlex.split(command, posix=posix)
    except ValueError:
        return command.split()


def _format_names(items: list[str], limit: int = _PREVIEW_LIMIT) -> str:
    shown = ", ".join(items[:limit])
    extra = len(items) - limit
    return f"{shown} (+{extra} more)" if extra > 0 else shown


def _is_network_path(token: str) -> bool:
    """True for UNC / network share paths (`\\\\server\\share`, `//server/share`)."""
    return token.startswith(("\\\\", "//"))


def _resolve_targets(raw_args: list[str], base: Path) -> tuple[list[Path], list[str], list[str]]:
    """Expand local file/folder target arguments relative to `base`,
    returning (existing_paths, missing_names, network_paths). Network paths are never probed."""
    found: list[Path] = []
    missing: list[str] = []
    network: list[str] = []
    seen: set[Path] = set()
    for raw in raw_args:
        for part in raw.split(","):
            token = part.strip().strip("\"'")
            if not token or token.startswith("-") or (token.startswith("/") and sys.platform == "win32" and len(token) <= 4):
                continue
            if _is_network_path(token):
                network.append(token)
                continue
            expanded = os.path.expanduser(token)
            candidate = Path(expanded) if os.path.isabs(expanded) else base / expanded
            try:
                if any(ch in token for ch in "*?["):
                    hits = sorted(Path(p) for p in glob.glob(str(candidate)))
                    if hits:
                        for p in hits:
                            if p not in seen:
                                seen.add(p)
                                found.append(p)
                    else:
                        missing.append(token)
                elif candidate.exists():
                    if candidate not in seen:
                        seen.add(candidate)
                        found.append(candidate)
                else:
                    missing.append(token)
            except OSError:
                missing.append(token)
    return found, missing, network


def _has_multiple_commands(command: str, allow_single_pipe: bool = False) -> bool:
    """True when `command` has multiple lines or chained/piped commands outside quotes."""
    cleaned = _NULL.sub(" ", command)
    if "\n" in cleaned or "\r" in cleaned:
        return True
    cleaned = _strip_unquoted_comment(cleaned)
    quote = ""
    pipes = 0
    for ch in cleaned:
        if ch in ("'", '"'):
            quote = "" if quote == ch else (quote or ch)
        elif not quote:
            if ch in (";", "&"):
                return True
            if ch == "|":
                pipes += 1
                if pipes > (1 if allow_single_pipe else 0):
                    return True
    return False


def _strip_unquoted_comment(command: str) -> str:
    """Drop trailing shell/PowerShell `#` comments outside quotes."""
    quote = ""
    for i, ch in enumerate(command):
        if ch in ("'", '"'):
            quote = "" if quote == ch else (quote or ch)
        elif ch == "#" and not quote and (i == 0 or command[i - 1].isspace()):
            return command[:i].rstrip()
    return command


def _has_dynamic_syntax(command: str) -> bool:
    """True when unquoted subexpressions, script blocks or variable expansions appear."""
    quote = ""
    for ch in command:
        if ch == "`" and quote != "'":
            return True
        if ch in ("'", '"'):
            quote = "" if quote == ch else (quote or ch)
        elif not quote and ch in ("(", ")", "{", "}", "$"):
            return True
    return False


def _extract_delete_args(command: str) -> list[str]:
    tokens = _split_tokens(_strip_unquoted_comment(command))
    delete_verbs = {"rm", "rmdir", "del", "erase", "rd", "unlink", "shred", "remove-item", "clear-content"}
    args: list[str] = []
    collecting = False
    skip_next = False
    for tok in tokens:
        low = tok.lower()
        if skip_next:
            skip_next = False
            continue
        if low in delete_verbs:
            collecting = True
            continue
        if collecting:
            if low in {"-path", "-literalpath"}:
                continue
            if low in {"-filter", "-include", "-exclude"}:
                skip_next = True
                continue
            if low in {";", "&&", "||", "|"}:
                collecting = False
                continue
            args.append(tok)
    return args


def _preview_delete(command: str, base: Path) -> str:
    cleaned = _strip_unquoted_comment(command)
    if "clear-recyclebin" in cleaned.lower():
        return "empty the Recycle Bin"
    verb = "clear" if "clear-content" in cleaned.lower() else "delete"
    if _has_dynamic_syntax(cleaned):
        return f"{verb} targets resolved at runtime (contains subexpression or variable; review carefully)"
        tokens_low = {t.lower() for t in _split_tokens(cleaned)}

    recursive_flags = {
        "-recurse",
        "-recursive",
        "--recursive",
        "/s",
    }

    if tokens_low & recursive_flags or any(
        re.fullmatch(r"-[a-z]*r[a-z]*", token)
        for token in tokens_low
    ):
        return f"{verb} files and subfolders recursively; read it fully"    args = _extract_delete_args(cleaned)
    found, missing, network = _resolve_targets(args, base)
    parts: list[str] = []
    if found:
        dirs = [p for p in found if p.is_dir()]
        files = [p for p in found if not p.is_dir()]
        if files and not dirs:
            label = "file" if len(files) == 1 else "files"
            parts.append(f"{verb} {len(files)} {label}: {_format_names([p.name for p in files])}")
        elif dirs and not files:
            label = "folder" if len(dirs) == 1 else "folders"
            parts.append(f"{verb} {len(dirs)} {label}: {_format_names([p.name for p in dirs])}")
        else:
            parts.append(
                f"{verb} {len(files)} files and {len(dirs)} folders: "
                f"{_format_names([p.name for p in found])}"
            )
    if missing:
        prefix = "not found" if found or network else f"{verb} (not found)"
        parts.append(f"{prefix}: {_format_names(missing)}")
    if network:
        parts.append(f"network path (not checked): {_format_names(network)}")
    return "; ".join(parts) if parts else f"{verb} matching files"


def _preview_overwrite(command: str, base: Path) -> str:
    cleaned = _NULL.sub(" ", _strip_unquoted_comment(command))
    if _has_dynamic_syntax(cleaned):
        return "overwrite a file chosen at runtime (review carefully)"
    m = re.search(r"(?:^|[^>])>(?!>)\s*([^\s;&|]+)", cleaned)
    if not m:
        return "overwrite an output file"
    target = m.group(1).strip("\"'")
    if _is_network_path(target):
        return f"write network path {target} (not checked)"
    try:
        path = Path(os.path.expanduser(target))
        if not path.is_absolute():
            path = base / path
        if path.exists() and path.is_file():
            return f"overwrite existing file {target} ({path.stat().st_size} bytes)"
    except OSError:
        pass
    return f"write file {target}"


def _preview_packages(command: str, why: str) -> str:
    cleaned = _strip_unquoted_comment(command)
    tokens = _split_tokens(cleaned)
    action = "uninstall" if "uninstall" in why else "install"
    pkgs = [
        t for t in tokens[1:]
        if not t.startswith("-") and t.lower() not in {"install", "uninstall", "remove", "purge", "-g", "--global"}
    ]
    if pkgs and not _has_dynamic_syntax(cleaned):
        return f"{action} {_format_names(pkgs)}"
    return f"{action} software"


def _preview_stop(command: str) -> str:
    cleaned = _strip_unquoted_comment(command)
    if _has_dynamic_syntax(cleaned):
        return "stop running programs"
    tokens = _split_tokens(cleaned)
    names = [t for t in tokens[1:] if not t.startswith("-") and not t.startswith("/") and t.lower() != "-name"]
    if names:
        return f"stop process {_format_names(names)}"
    return "stop running programs"


def _preview_git(command: str) -> str:
    cleaned = _strip_unquoted_comment(command)
    low = cleaned.lower()
        if "push" in low:
        tokens = _split_tokens(cleaned)

        rest = [
            t for t in tokens[2:]
            if not t.startswith("-")
        ]

        target = (
            " ".join(rest[:2])
            if rest and not _has_dynamic_syntax(cleaned)
            else "remote"
        )

        force_push = any(
            token in {"--force", "--force-with-lease", "-f"}
            or token.startswith("--force-with-lease=")
            or re.fullmatch(r"-[a-zA-Z]*f[a-zA-Z]*", token)
            for token in tokens[2:]
        )

        if force_push:
            return (
                f"force-push commits to {target}. "
                "This can overwrite history on the remote"
            )

        return f"push commits to {target}"
    if "reset --hard" in low:
        return "discard all uncommitted local changes"
    if "clean" in low:
        return "permanently remove untracked files"
    if "branch -d" in low:
        tokens = _split_tokens(cleaned)
        branches = [t for t in tokens[2:] if not t.startswith("-")]
        return f"delete git branch {_format_names(branches)}" if branches else "delete a git branch"
    return "change git history"


def preview_command(command: str, cwd: str | Path | None = None) -> str | None:
    """Return a plain-language summary of what a risky command will change, or None if safe.

    Uses only static Python text analysis and read-only filesystem checks; never runs any subprocess."""
    why = needs_confirmation(command)
    if why is None:
        return None
    if _has_multiple_commands(command, allow_single_pipe=(why == "runs code from the internet")):
        return "more than one command or multiple lines; read it fully"
    base = Path(cwd or Path.home()).expanduser()
    if why == "deletes files":
        return _preview_delete(command, base)
    if why == "overwrites a file":
        return _preview_overwrite(command, base)
    if why in {"installs software", "uninstalls software"}:
        return _preview_packages(command, why)
    if why == "stops programs":
        return _preview_stop(command)
    if why == "changes a git repository for good":
        return _preview_git(command)
    if why == "runs code from the internet":
        urls = re.findall(r"https?://[^\s'\"]+", command)
        return f"download and run script from {urls[0]}" if urls else "download and run code from the internet"
    if why == "turns the computer off":
        return "restart or shut down this computer"
    return why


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
