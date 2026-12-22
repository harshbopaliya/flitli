"""Get names and places right when creating files and folders (#86).

A spoken folder name was once heard as "Ed", and the folder went into the
home folder, where the person never saw it. So:

- Before something is created, Flitli says its name and place ("Making the
  folder "Demo" on your Desktop"), unless the agent already said so.
- With no place named, flitli live puts new folders and documents on the
  Desktop (the real one, also with OneDrive), not in the home folder.
- A name that looks unclear (one or two letters, or no letters at all) gets
  one short question first; a clear name gets none.
- Your own words (names of people, shops, projects) live in a small local
  file, ~/.config/flitli/words.txt, one per line. They are given to the
  model so it spells them your way; the file itself stays on your computer.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

WORDS_FILE = Path.home() / ".config" / "flitli" / "words.txt"
MAX_WORDS = 200
MAX_WORD_CHARS = 60


# "Desktop" as people say it, for telling whether a task named the Desktop (#159)
DESKTOP_WORDS = ("desktop", "डेस्कटॉप", "डेस्कटॉप", "ડેસ્કટોપ", "ডেস্কটপ", "டெஸ்க்டாப்", "డెస్క్‌టాప్", "డెస్క్టాప్",
                 "ಡೆಸ್ಕ್‌ಟಾಪ್", "ഡെസ്ക്ടോപ്പ്", "ਡੈਸਕਟਾਪ", "ଡେସ୍କଟପ", "ڈیسک ٹاپ")


def unclear(name: str) -> bool:
    """True when a file or folder name may be misheard: one or two letters, or
    no letters at all ("Ed", "x", "123")."""
    stem = Path(name.strip().strip("\"'")).stem if "." in name else name.strip().strip("\"'")
    letters = [ch for ch in stem if ch.isalpha()]
    if not letters:
        return True
    return len(stem.replace(" ", "")) <= 2


def place(folder: Path, folders: dict[str, Path]) -> str:
    """"your Desktop", "Bills on your Desktop", or the folder's full path."""
    for name, path in folders.items():
        try:
            if Path(folder).resolve() == Path(path).resolve():
                return f"your {name}"
        except OSError:
            continue
        if Path(folder).parent == Path(path):
            return f"{Path(folder).name} on your {name}"
    return str(folder)


_MKDIR = re.compile(r"(?i)(?:^|[;&|]\s*)(?:mkdir|md|new-item)\b")


def made_folders(command: str) -> list[str]:
    """Folder paths a simple command creates: mkdir "x", md x, New-Item -ItemType Directory -Path "x"."""
    if not _MKDIR.search(command):
        return []
    try:
        parts = shlex.split(command.replace("\\", "/"), posix=True)
    except ValueError:
        return []
    out, i = [], 0
    while i < len(parts):
        word = parts[i].lower()
        if word in ("mkdir", "md"):
            i += 1
            while i < len(parts) and not parts[i].startswith((";", "&", "|")):
                token, end = parts[i], parts[i].endswith((";", "&", "|"))
                token = token.rstrip(";&|")
                if token and not token.startswith("-"):
                    out.append(token)
                i += 1
                if end:
                    break
            continue
        if word == "new-item":
            args = parts[i + 1:]
            low = [a.lower() for a in args]
            if "directory" in low or "-itemtype" in low and any(a.lower() == "directory" for a in args):
                for flag in ("-path", "-name"):
                    if flag in low and low.index(flag) + 1 < len(args):
                        out.append(args[low.index(flag) + 1])
                        break
                else:
                    first = next((a for a in args if not a.startswith("-") and a.lower() != "directory"), None)
                    if first:
                        out.append(first)
        i += 1
    return [p.rstrip(";") for p in out if p and not p.startswith("$")]


# ------------------------------------------------------------ your own words
def load_words(path: Path | None = None) -> list[str]:
    path = path or WORDS_FILE
    if not path.is_file():
        return []
    words = []
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        w = " ".join(raw.split())[:MAX_WORD_CHARS]
        if w and not w.startswith("#") and w not in words:
            words.append(w)
    return words[:MAX_WORDS]


def save_words(words: list[str], path: Path | None = None) -> None:
    path = path or WORDS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(words) + ("\n" if words else ""), encoding="utf-8")


def add_word(word: str, path: Path | None = None) -> bool:
    word = " ".join(word.split())[:MAX_WORD_CHARS]
    words = load_words(path)
    if not word or word in words:
        return False
    save_words(words + [word], path)
    return True


def remove_word(word: str, path: Path | None = None) -> bool:
    words = load_words(path)
    keep = [w for w in words if w.lower() != " ".join(word.split()).lower()]
    if keep == words:
        return False
    save_words(keep, path)
    return True


def words_block(words: list[str]) -> str:
    if not words:
        return ""
    return ("\nThe user's own words (people, shops, projects). When you hear something close to one of these, "
            "it is that word: spell it exactly like this.\n  " + "; ".join(words) + "\n")
