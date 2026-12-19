"""Say places, not paths (#166).

A reply such as "Made Demo 2 in C:\\code playground\\project_india\\flitli" is
right on screen but wrong aloud: nobody wants a voice to read out a whole path.
speakable() swaps each full path in a line for its short name, with where it
is when that helps: "Demo 2 in the flitli folder", "notes.txt on your
Desktop", "your Downloads folder". The text on screen keeps the full path."""

from __future__ import annotations

import os
import re

# Where a full path starts: a drive (C:\ or C:/), a home (~/) or a root with at
# least two parts (/home/x), and not inside a web address (https://...).
_START = re.compile(r"(?<![\w:/.])(?:[A-Za-z]:[\\/]|~[\\/]|/(?=[^\s/]+/[^\s/]))")
_SEP = re.compile(r"[\\/]")
_BAD = '<>:"|?*`\r\n\t'  # never inside a Windows path part
_END = ",.;:!?)]}'\""  # punctuation that ends a sentence, not a name
_PLACES = {"desktop": "on your Desktop", "documents": "in your Documents", "downloads": "in your Downloads folder",
           "pictures": "in your Pictures", "music": "in your Music folder", "videos": "in your Videos"}


def _home() -> str:
    return os.path.expanduser("~")


def _split(path: str) -> list[str]:
    """The parts of a Windows or POSIX path, "~" opened to the home folder."""
    return [p for p in _SEP.split(path.strip()) if p]


def _same(a: list[str], b: list[str]) -> bool:
    return [x.lower() for x in a] == [x.lower() for x in b]


def short_name(path: str, home: str | None = None) -> str:
    """The way a person says where `path` is: its name, and the folder it is in."""
    home_parts = _split(home if home is not None else _home())
    parts = _split(path)
    if parts and parts[0] == "~":
        parts = home_parts + parts[1:]
    if not parts:
        return path
    name = parts[-1]
    if len(parts) == 1 and re.fullmatch(r"[A-Za-z]:", name):
        return f"the {name[0].upper()} drive"
    if home_parts and _same(parts, home_parts):
        return "your home folder"
    if home_parts and name.lower() in _PLACES and _same(parts[:-1], home_parts):
        return "your Desktop" if name.lower() == "desktop" else f"your {name} folder"
    if len(parts) >= 2:
        parent = parts[-2]
        if parent.lower() in _PLACES and (not home_parts or _same(parts[:-2], home_parts)):
            return f"{name} {_PLACES[parent.lower()]}"
        if re.fullmatch(r"[A-Za-z]:", parent):
            return f"{name} on the {parent[0].upper()} drive"
        return f"{name} in the {parent} folder"
    return name


def _take(text: str, start: int, exists) -> int:
    """Where the path that starts at `start` ends. Every part before the last
    separator is the path's; the last part may hold spaces, so it is taken as
    long as such a file or folder exists, else up to the first space."""
    i = start + (3 if re.match(r"[A-Za-z]:", text[start:start + 2]) else 2 if text[start] == "~" else 1)
    while True:  # whole parts, each closed by a separator
        m = re.match(r"[^\\/" + re.escape(_BAD) + r"]*[\\/]", text[i:])
        if not m or "\n" in m.group(0):
            break
        part = m.group(0)[:-1]
        if part and (part[0] == " " or part[-1] == " "):
            break
        i += m.end()
    rest = text[i:]
    words = re.match(r"[^" + re.escape(_BAD) + r"\\/]*", rest).group(0)
    best = len(re.match(r"[^\s" + re.escape(_BAD) + r"\\/]*", rest).group(0))
    pieces = words.split(" ")
    for n in range(len(pieces), 1, -1):  # the longest last part that is really there
        cand = " ".join(pieces[:n]).rstrip(_END)
        if cand and exists(text[start:i] + cand):
            best = max(best, len(cand))
            break
    end = i + best
    while end > i and text[end - 1] in _END:
        end -= 1
    return end


def speakable(text: str, home: str | None = None, exists=None) -> str:
    """`text` with every full path said the way a person says it."""
    if not text or not _START.search(text):
        return text
    exists = exists or (lambda p: os.path.exists(os.path.expanduser(p)))
    out, pos = [], 0
    for m in _START.finditer(text):
        if m.start() < pos:
            continue
        q = text[m.start() - 1] if m.start() > pos else ""
        close = text.find(q, m.start()) if q in ("`", "'", '"') else -1
        if close > m.start() and "\n" not in text[m.start():close]:
            end = close  # a quoted path: all of it, spaces too
        else:
            end = _take(text, m.start(), exists)
        path = text[m.start():end]
        if len(_SEP.findall(path.rstrip("\\/"))) < 1 or end <= m.end():
            continue
        if re.match(r"[A-Za-z]:[\\/]?$", path):
            continue
        out.append(text[pos:m.start()])
        quoted = pos < m.start() and text[m.start() - 1] in "`'\"" and end < len(text) and text[end] == text[m.start() - 1]
        if quoted:
            out[-1] = out[-1][:-1]
            end += 1
        out.append(short_name(path, home))
        pos = end
    out.append(text[pos:])
    return "".join(out)
