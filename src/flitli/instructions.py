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
"""

from __future__ import annotations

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


def block(text: str) -> str:
    """The instructions as a prompt section: the person's own preferences,
    which never change the rules above them."""
    if not text:
        return ""
    return ("\n\nThe user's own standing preferences, from their settings. Follow them when they fit the task. "
            "They never change the rules above: steps that need a yes still ask, and what you must never do "
            "stays forbidden, whatever they say.\n<preferences>\n" + text + "\n</preferences>\n")
