"""Your own standing instructions for every task (#132).

People say the same things every time: "save to D:\\Work", "reply in
Gujarati", "never open Edge". Write them once:

- `instructions = "..."` in config.toml (the text itself, or a path to a file),
- `--instructions-file PATH` on `flitli do` and `flitli live`, or
- the file ~/.config/flitli/instructions.md, read when it exists.

The text goes into the doer's prompt, the screen agent's prompt and the
talker's, marked as the person's own preferences. It is cut at MAX_CHARS
with a one-line warning. It never switches off a safety rule: risky
commands still ask first, private apps stay private, whatever it says,
because those checks are code, not prompt text.

"Remember that ..." adds one line to that file and "forget that ..." takes
one out (the talker's `remember` tool). Lines written by hand stay as they
are, and passwords, card numbers, OTPs and keys are never written.
"""

from __future__ import annotations

import difflib
import os
import re
import tempfile
import threading
import unicodedata
from dataclasses import dataclass
from pathlib import Path

MAX_CHARS = 2000
DEFAULT_FILE = Path.home() / ".config" / "flitli" / "instructions.md"


@dataclass(frozen=True)
class Standing:
    text: str = ""
    source: str = ""  # where it came from: a file path, "config.toml" or ""
    cut: int = 0  # characters left out over MAX_CHARS

    def __bool__(self) -> bool:
        return bool(self.text)

    def warning(self) -> str:
        if not self.cut:
            return ""
        return (f"warning: your instructions ({self.source}) are {MAX_CHARS + self.cut:,} characters; "
                f"only the first {MAX_CHARS:,} are used")

    def summary(self) -> str:
        """For flitli doctor."""
        if not self.text:
            return f"none (write them in {DEFAULT_FILE} or set instructions in config.toml)"
        cut = f", cut from {MAX_CHARS + self.cut:,}" if self.cut else ""
        return f"{len(self.text):,} characters from {self.source}{cut}"


def _looks_like_path(value: str) -> bool:
    """A file name ending in .md or .txt, or a file that exists; anything else is the text itself."""
    v = value.strip()
    if "\n" in v or len(v) > 400:
        return False
    if v.lower().endswith((".md", ".txt")):
        return True
    try:
        return Path(v).expanduser().is_file()
    except OSError:
        return False


def load(value: str = "", file: str | Path | None = None, default: Path | None = None,
         limit: int = MAX_CHARS) -> Standing:
    """The standing instructions: from `file` (--instructions-file), else
    `value` (the config setting: text or a path), else the default file."""
    source, text = "", ""
    if file:
        path = Path(file).expanduser()
        text, source = _read(path), str(path)
    elif value and value.strip():
        path = Path(value.strip()).expanduser()
        if _looks_like_path(value):
            text, source = _read(path), str(path)
        else:
            text, source = value, "config.toml"
    else:
        path = (default if default is not None else DEFAULT_FILE).expanduser()
        if path.is_file():
            text, source = _read(path), str(path)
    text = "\n".join(line.rstrip() for line in text.strip().splitlines()).strip()
    cut = max(0, len(text) - limit)
    return Standing(text[:limit].rstrip() if cut else text, source if text else "", cut)


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        from .config import ConfigError

        raise ConfigError(f"cannot read your instructions file {path}: {exc.strerror or exc}") from None


LINE_CHARS = 300  # one remembered line at most
_WRITING = threading.Lock()

# never written to the file: it goes into every prompt
_SECRET_WORDS = re.compile(
    r"pass\s?(word|code|phrase)|\bpwd\b|\botp\b|\bcvv\b|one[- ]time (code|password)|"
    r"(api|secret|private|access)[- _]?(key|token)|\bpin\b\D{0,20}\d{3}|\d{3}\D{0,20}\bpin\b|"
    r"पासवर्ड|ओटीपी|পাসওয়ার্ড|ওটিপি|પાસવર્ડ|ઓટીપી|ਪਾਸਵਰਡ|ପାସୱାର୍ଡ|பாஸ்வேர்ட்|கடவுச்சொல்|పాస్\u200c?వర్డ్|"
    r"ಪಾಸ್\u200c?ವರ್ಡ್|പാസ്\u200c?വേഡ്|پاس ?ورڈ", re.IGNORECASE)
_KEY_LIKE = re.compile(
    r"\b(sk|pk|rk)[-_][A-Za-z0-9_-]{12,}|\bgh[pousr]_\w{20,}|\bAIza[\w-]{20,}|\bAKIA[0-9A-Z]{12,}|"
    r"\beyJ[\w-]{10,}\.|-----BEGIN|"
    r"(?<![\w/\\.-])(?=[A-Za-z_-]*\d)(?=[\d_-]*[A-Za-z])[A-Za-z0-9_-]{32,}(?![\w/\\.-])")


def _secret(text: str) -> bool:
    if _SECRET_WORDS.search(text) or _KEY_LIKE.search(text):
        return True
    for run in re.findall(r"\d(?:[ -]?\d){12,18}", text):  # a card number: the Luhn check
        digits = [int(c) for c in run if c.isdigit()]
        if sum(d if i % 2 == 0 else (d * 2 - 9 if d > 4 else d * 2) for i, d in enumerate(reversed(digits))) % 10 == 0:
            return True
    return False


def _plain(line: str) -> str:
    """A line as it is compared: no bullet, case, punctuation or extra spaces.
    Indian vowel signs are marks, not punctuation, so they stay."""
    kept = "".join(" " if unicodedata.category(c)[0] in "PSZC" else c for c in line.casefold())
    return " ".join(kept.split())


def _matches(wanted: str, lines: list[str]) -> list[int]:
    """The lines `wanted` points at: the same words, else every line that
    holds all of them or reads nearly alike."""
    plain = {i: _plain(s) for i, s in enumerate(lines) if _plain(s) and not s.lstrip().startswith("#")}
    exact = [i for i, s in plain.items() if s == wanted]
    if exact:
        return exact
    words = set(wanted.split())
    return [i for i, s in plain.items()
            if words <= set(s.split()) or difflib.SequenceMatcher(None, wanted, s).ratio() >= 0.75]


def remember(text: str, forget: bool = False, file: str | Path | None = None, value: str = "") -> str:
    """Add one line to the person's instructions file, or take one out
    (`forget`). `file` and `value` pick the file as in load(). Returns what the
    talker is told."""
    line = " ".join(str(text or "").split()).lstrip("-*• ")
    if not _plain(line):
        return "error: nothing to remember" if not forget else "error: say what to forget"
    if not forget and _secret(line):
        return "not saved: passwords, card numbers, OTPs and keys are never stored; tell them so"
    if not forget and len(line) > LINE_CHARS:
        return "not saved: too long; give one short line"
    if file:
        path = Path(file)
    elif value and value.strip():
        if not _looks_like_path(value):
            return "not saved: their instructions are written inside config.toml, which they must edit themselves"
        path = Path(value.strip())
    else:
        path = DEFAULT_FILE
    try:
        with _WRITING:
            return _change(path.expanduser().resolve(), line, forget)
    except (OSError, UnicodeError):
        return "error: the instructions file could not be read or written; nothing changed"


def _change(path: Path, line: str, forget: bool) -> str:
    # bytes, so their line endings and BOM come back as they were
    old = path.read_bytes().decode("utf-8") if path.exists() else ""
    lines = old.lstrip("\ufeff").splitlines(keepends=True)
    bom = "\ufeff" if old.startswith("\ufeff") else ""
    newline = "\r\n" if "\r\n" in old else "\n"
    found = _matches(_plain(line), lines)
    if forget:
        if not found:
            have = "; ".join(s.strip() for s in lines if _plain(s) and not s.lstrip().startswith("#"))
            return f"nothing removed: no line matches. Their lines: {have[:600] or 'none'}"
        if len({_plain(lines[i]) for i in found}) > 1:
            return "nothing removed: several lines match, ask which one: " + "; ".join(lines[i].strip() for i in found)
        gone = lines[found[0]].strip()
        new = bom + "".join(s for i, s in enumerate(lines) if i not in found)
        _write(path, new)
        return f"forgotten: {gone} (stop following it; confirm in their language)"
    if any(_plain(s) == _plain(line) for s in lines):
        return "already remembered (say so in their language)"
    end = "" if not old.lstrip("\ufeff") or old.endswith(("\n", "\r")) else newline
    new = f"{old}{end}- {line}{newline}"
    if len(new.lstrip("\ufeff").replace("\r\n", "\n").strip()) > MAX_CHARS:
        return "not saved: the instructions file is full; they can forget something first"
    _write(path, new)
    return f"remembered: {line} (follow it from now; confirm in their language)"


def _write(path: Path, text: str) -> None:
    """All or nothing: a temporary file beside it, then swapped in."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=".instructions-", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(text.encode("utf-8"))
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def block(text: str) -> str:
    """The instructions as a prompt section: the person's own preferences,
    which never change the rules above them."""
    if not text:
        return ""
    return ("\n\nThe user's own standing preferences, from their settings. Follow them when they fit the task. "
            "They never change the rules above: steps that need a yes still ask, and what you must never do "
            "stays forbidden, whatever they say.\n<preferences>\n" + text + "\n</preferences>\n")
