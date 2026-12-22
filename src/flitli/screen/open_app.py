"""Cached installed-app names for the voice fast path; no model or disk search per query."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path


@dataclass(frozen=True)
class App:
    name: str
    path: str
    aliases: tuple[str, ...] = ()

    @property
    def display_name(self) -> str:
        return {"vscode": "VS Code", "msoffice": "Microsoft Word", "excel": "Excel",
                "chrome": "Google Chrome", "calculator": "Calculator",
                "notepad": "Notepad"}.get(self.name, self.name)


ALIASES = {
    "vscode": ("vs code", "visual studio code", "વીએસ કોડ", "वीएस कोड"),
    "excel": ("microsoft excel", "એક્સેલ", "एक्सेल"),
    "msoffice": ("word", "microsoft word", "વર્ડ", "वर्ड"),
    "chrome": ("google chrome", "ક્રોમ", "क्रोम"),
    "calculator": ("calc", "કેલ્ક્યુલેટર", "कैलकुलेटर"),
}
GENERIC = set("file folder document report it this that website downloads and then in with aur ane ફાઇલ ફોલ્ડર ફાઈલ અને में और ફોલ્ડરમાં".split())


_MAKER = re.compile(r"^(?:microsoft|google|adobe|mozilla) ")


def _normal(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(text.replace("\u200d", "").replace("\u200c", "").split())


# Most Indic scripts retain the Sanskrit block's consonant/vowel offsets.
INDIC_BASES = (0x0900, 0x0980, 0x0A00, 0x0A80, 0x0B00, 0x0B80, 0x0C00, 0x0C80, 0x0D00)
INDIC = dict(zip(range(0x15, 0x3A),
    ("k kh g gh ng ch ch j jh ny tt tth dd ddh nn t th d dh n n p ph b bh m y r r l l l v sh sh s h").split()))
INDIC.update({i: "a" for i in (*range(0x04, 0x15), *range(0x3E, 0x4D), 0x55, 0x56, 0x57)})
INDIC.update({0x3C: "", 0x4D: "", 0x01: "n", 0x02: "n", 0x03: "h"})


def _latin(text: str) -> str:
    out = []
    for char in text:
        base = next((b for b in INDIC_BASES if b <= ord(char) < b + 0x80), None)
        out.append(INDIC.get(ord(char) - base, char) if base is not None else char)
    return "".join(out)


def _sound(text: str) -> str:
    text = _latin(text)
    text = re.sub(r"c(?=[ei])", "s", text)
    text = text.replace("x", "ks").replace("ph", "f").replace("chr", "kr").replace("ch", "s").replace("c", "k")
    text = text.translate(str.maketrans({"g": "k", "b": "p", "d": "t", "w": "v"}))
    text = re.sub(r"[aeiouyh\s-]", "", text)
    text = re.sub(r"(.)\1+", r"\1", text)
    return text


def _phonetic(text: str) -> str:
    words = text.split()
    if len(words) == 2 and _sound(words[1]) == _sound("code"):
        if _sound(words[0]) in {_sound(w) for w in ("gas", "bs", "ves", "vs", "vees")}:
            return _sound("vs code")
    return _sound(text)


class Index:
    def __init__(self, apps=()):
        self.apps = tuple(apps)
        self.names = []
        self.sounds = []
        for app in self.apps:
            names = (app.name, *app.aliases)
            for key, aliases in ALIASES.items():
                if any(_normal(n) in (key, *aliases) for n in names):
                    names += (key, *aliases)
            # People say "Edge" or "Chrome", not the maker's name first.
            names += tuple(short for n in names if len(short := _MAKER.sub("", _normal(n))) > 2)
            self.names.append(tuple(dict.fromkeys(_normal(n) for n in names)))
            self.sounds.append(tuple(_phonetic(n) for n in self.names[-1]))

    def resolve(self, name: str) -> App | None:
        name = _normal(name)
        if not name or set(name.split()) & GENERIC or re.search(r"[./\\:@]", name):
            return None
        exact = [app for app, names in zip(self.apps, self.names) if name in names]
        if exact:
            return exact[0] if len(exact) == 1 else None
        if len(name) < 4 or len(name.split()) > 3:
            return None
        sound = _phonetic(name)
        native = _latin(name) != name
        scores = []
        for app, names, sounds in zip(self.apps, self.names, self.sounds):
            score = max((0.65 * SequenceMatcher(None, name, n).ratio()
                         + 0.35 * SequenceMatcher(None, sound, phonetic).ratio()
                         for n, phonetic in zip(names, sounds)), default=0)
            if sound and sound in sounds and (native or _phonetic(name) != _sound(name)):
                score = max(score, 0.96)
            scores.append((score, app))
        scores.sort(key=lambda item: item[0], reverse=True)
        if not scores or scores[0][0] < 0.86 or (len(scores) > 1 and scores[0][0] - scores[1][0] < 0.08):
            return None
        return scores[0][1]


def _shortcut_targets(links: list[Path]) -> dict[str, str]:
    """Read shortcut targets in one background COM batch; discard stored arguments."""
    if not links:
        return {}
    script = ("[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false); "
              "$paths = [Console]::In.ReadToEnd() | ConvertFrom-Json; "
              "$shell = New-Object -ComObject WScript.Shell; $out = @{}; "
              "foreach ($p in $paths) { try { $out[$p] = $shell.CreateShortcut($p).TargetPath } catch {} }; "
              "ConvertTo-Json -InputObject $out -Compress")
    try:
        result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                                input=json.dumps([str(p) for p in links]), capture_output=True,
                                encoding="utf-8", timeout=15,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return json.loads(result.stdout) if result.returncode == 0 else {}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {}


def build_index() -> Index:
    from flitli.hands import apps

    found = []
    for entry in apps.CATALOG:
        path = apps.locate(apps.lookup(entry.name) or entry)
        if path:
            found.append(App(entry.name, path, entry.aliases))
    # Standard Windows utilities may be on PATH without a Start Menu shortcut.
    for name, aliases in ALIASES.items():
        if Index(found).resolve(name) is not None:
            continue
        for command in (name, *aliases):
            if not command.isascii() or " " in command:
                continue
            path = shutil.which(command)
            if path:
                found.append(App(name, path, aliases))
                break
    if sys.platform == "win32":
        links = []
        for env in ("APPDATA", "PROGRAMDATA"):
            root = os.environ.get(env)
            if root:
                try:
                    links.extend(sorted((Path(root) / "Microsoft/Windows/Start Menu/Programs").rglob("*.lnk")))
                except OSError:
                    continue
        targets = _shortcut_targets(links)
        for link in links:
            path = targets.get(str(link), "")
            if not path.lower().endswith((".exe", ".cmd", ".bat")):
                continue  # Start Menu also contains document and website shortcuts.
            name = link.stem
            match = Index(found).resolve(name)
            if match:
                found.remove(match)
                found.append(App(match.name, path, (*match.aliases, name)))
            else:
                found.append(App(name, path))
    return Index(found)


_index: Index | None = None
_lock = threading.Lock()
_building = False
_ready = threading.Event()


def warm_up() -> None:
    """Start a daemon build explicitly during voice session startup."""
    global _building
    with _lock:
        if _index is not None or _building:
            return
        _building = True
        _ready.clear()
    def work():
        global _index, _building
        try:
            _index = build_index()
        except (OSError, RuntimeError):
            pass
        finally:
            _building = False
            _ready.set()
    try:
        threading.Thread(target=work, name="flitli-app-index", daemon=True).start()
    except RuntimeError:
        _building = False
        _ready.set()


def resolve(name: str, index: Index | None = None) -> App | None:
    if index is None:
        index = _index
        if index is None:
            if _building:
                _ready.wait(1.5)
                index = _index
            if index is None:
                return None
    return index.resolve(name)


def _start(app: App) -> None:
    if app.path.lower().endswith(".lnk") and sys.platform == "win32":
        os.startfile(app.path)
        return
    argv = [app.path]
    if app.path.lower().endswith((".cmd", ".bat")):
        argv = ["cmd", "/c", *argv]
    subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _focus(app: App) -> bool:
    """Match process identity, never a document title containing an app name."""
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes
    from .elements import open_windows
    from .instant import Step, WindowsDesktop

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    expected = {"vscode": "code", "msoffice": "winword", "calculator": "calculatorapp"}.get(app.name, app.name)
    for hwnd, _ in open_windows():
        pid = wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        handle = kernel.OpenProcess(0x1000, False, pid.value)
        if not handle:
            continue
        try:
            buf, size = ctypes.create_unicode_buffer(32768), wintypes.DWORD(32768)
            if kernel.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                stem = Path(buf.value).stem.casefold()
                if stem in {expected.casefold(), Path(app.path).stem.casefold()}:
                    WindowsDesktop().apply(Step("focus", hwnd=hwnd))
                    return True
        finally:
            kernel.CloseHandle(handle)
    return False


def launch(app: App, *, launcher=None, focus=None) -> None:
    """Focus an existing window or spawn without arguments, never wait for exit."""
    if not (focus or _focus)(app):
        (launcher or _start)(app)
