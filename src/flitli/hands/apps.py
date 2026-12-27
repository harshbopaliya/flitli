"""Apps that can be driven entirely from their own command line.

Using an app's CLI (LibreOffice converting a document, Godot exporting a
game, Blender rendering a scene) is faster and surer than clicking through its
window. `installed()` lists the ones on this computer for the planner.

Apps that aren't in CATALOG can be added without touching this file (#103):
put one TOML file per app in ~/.flitli/apps (FLITLI_APPS_DIR changes the
folder). It has the fields of AppCLI, for example:

    name = "audacity"
    what = "Audio editing: record, cut and export audio"
    example = '--help'
    commands = ["audacity"]
    windows = ['%ProgramFiles%\\Audacity\\Audacity.exe']
    mac = ["/Applications/Audacity.app/Contents/MacOS/Audacity"]

A file with a problem is skipped with a message naming it, and the other apps
still load. A plugin can't replace a built-in app or alias."""

from __future__ import annotations

import glob
import os
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .shell import ShellResult, clip


@dataclass
class AppCLI:
    name: str
    what: str  # one line for the planner: what the CLI is good for
    example: str  # one example invocation (arguments after the app name)
    commands: tuple[str, ...]  # names looked up on PATH
    windows: tuple[str, ...] = ()  # glob patterns of usual install paths
    mac: tuple[str, ...] = ()
    linux: tuple[str, ...] = ()
    aliases: tuple[str, ...] = field(default=())


PF = os.environ.get("ProgramFiles", r"C:\Program Files")
PF86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
LOCAL = os.environ.get("LOCALAPPDATA", "")
APPDATA = os.environ.get("APPDATA", "")

CATALOG: tuple[AppCLI, ...] = (
    AppCLI(
        "notepad", "Windows Notepad: launch without arguments or open a text file",
        '"notes.txt"', ("notepad.exe",),
        windows=(str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "notepad.exe"),),
        aliases=("notepad.exe", "notpad"),
    ),
    AppCLI(
        "libreoffice", "Writer/Calc/Impress documents: convert (docx, xlsx, pptx, odt, pdf, csv, html), print, headless edits with macros",
        '--headless --convert-to pdf --outdir "C:/Users/me/Documents" "report.docx"',
        ("soffice", "libreoffice"),
        windows=(rf"{PF}\LibreOffice\program\soffice.exe", rf"{PF86}\LibreOffice\program\soffice.exe"),
        mac=("/Applications/LibreOffice.app/Contents/MacOS/soffice",),
        aliases=("soffice", "office", "writer", "calc", "impress"),
    ),
    AppCLI(
        "godot", "Godot game engine: create and run projects, run GDScript headless, export builds",
        '--headless --path "C:/games/mygame" --export-release "Windows Desktop" build/game.exe',
        ("godot", "godot4"),
        windows=(rf"{PF}\Godot*\Godot*.exe", rf"{LOCAL}\Programs\Godot*\Godot*.exe"),
        mac=("/Applications/Godot.app/Contents/MacOS/Godot",),
    ),
    AppCLI(
        "blender", "3D: render scenes and animations, run Python scripts in the background, convert models",
        '-b scene.blend -o //render_ -F PNG -f 1',
        ("blender",),
        windows=(rf"{PF}\Blender Foundation\Blender*\blender.exe",),
        mac=("/Applications/Blender.app/Contents/MacOS/Blender",),
    ),
    AppCLI(
        "vscode", "VS Code: open a file or folder the user named (no argument just opens VS Code), diff two files, install extensions",
        '"C:/Users/me/projects/app/main.py"',
        ("code",),
        windows=(rf"{LOCAL}\Programs\Microsoft VS Code\bin\code.cmd", rf"{PF}\Microsoft VS Code\bin\code.cmd"),
        mac=("/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code",),
        aliases=("code",),
    ),
    AppCLI(
        "inkscape", "Vector graphics: convert SVG to PNG/PDF, resize, export",
        'drawing.svg --export-type=png --export-width=1024',
        ("inkscape",),
        windows=(rf"{PF}\Inkscape\bin\inkscape.exe",),
        mac=("/Applications/Inkscape.app/Contents/MacOS/inkscape",),
    ),
    AppCLI(
        "gimp", "Image editing in batch mode with Script-Fu or Python",
        '-i -b "(gimp-quit 0)"',
        ("gimp-console", "gimp"),
        windows=(rf"{PF}\GIMP*\bin\gimp-console-*.exe",),
        mac=("/Applications/GIMP.app/Contents/MacOS/gimp-console",),
    ),
    AppCLI("ffmpeg", "Audio and video: convert, cut, join, compress, extract audio, make GIFs",
           '-i input.mp4 -vn -c:a libmp3lame output.mp3', ("ffmpeg",)),
    AppCLI("imagemagick", "Images: resize, convert formats, crop, combine, compress in bulk",
           'input.png -resize 50% output.jpg', ("magick",), aliases=("magick",)),
    AppCLI("pandoc", "Documents: Markdown, Word, HTML, PDF and EPUB to each other",
           'notes.md -o notes.docx', ("pandoc",)),
    AppCLI("7zip", "Archives: zip, unzip, 7z, rar extraction",
           'x archive.zip -o"C:/Users/me/Downloads/archive"', ("7z", "7za"),
           windows=(rf"{PF}\7-Zip\7z.exe",), aliases=("7z",)),
    AppCLI("git", "Version control: clone, status, commit, branches", 'clone https://github.com/user/repo', ("git",)),
    AppCLI("python", "Run Python scripts and one-liners", 'script.py', ("python", "python3")),
    AppCLI("node", "Run JavaScript, npm packages", 'script.js', ("node",)),
    AppCLI("winget", "Windows: search and install apps (asks the user first)", 'search vlc', ("winget",)),
    AppCLI("brew", "macOS: search and install apps (asks the user first)", 'search vlc', ("brew",)),
    AppCLI("vlc", "Play media, convert and stream audio/video", '--play-and-exit song.mp3', ("vlc",),
           windows=(rf"{PF}\VideoLAN\VLC\vlc.exe",), mac=("/Applications/VLC.app/Contents/MacOS/VLC",)),
    AppCLI("obs", "Screen recording and streaming: start recording from the CLI", '--startrecording --minimize-to-tray', ("obs", "obs64"),
           windows=(rf"{PF}\obs-studio\bin\64bit\obs64.exe",), mac=("/Applications/OBS.app/Contents/MacOS/OBS",)),
    AppCLI(
        "obs-websocket", "OBS WebSocket: switch scenes, start/stop streaming or recording, mute sources over WebSocket",
        'scene switch "Main"', ("obs-cmd", "obs-cli"),
        windows=(rf"{LOCAL}\Programs\obs-cmd\obs-cmd.exe",),
        aliases=("obs-cmd", "obs-cli", "obsws"),
    ),
    AppCLI(
        "msoffice", "Microsoft Word: open documents or automate with the Word.Application COM object",
        '"C:/Users/me/Documents/report.docx"', ("winword",),
        windows=(
            rf"{PF}\Microsoft Office\root\Office*\WINWORD.EXE",
            rf"{PF86}\Microsoft Office\root\Office*\WINWORD.EXE",
            rf"{PF}\Microsoft Office\Office*\WINWORD.EXE",
        ),
        mac=("/Applications/Microsoft Word.app/Contents/MacOS/Microsoft Word",),
        aliases=("microsoft-office", "word", "winword"),
    ),
    AppCLI(
        "excel", "Microsoft Excel: open spreadsheets or launch Excel; automate with the Excel.Application COM object",
        '"C:/Users/me/Documents/report.xlsx"', ("excel",),
        windows=(
            rf"{PF}\Microsoft Office\root\Office*\EXCEL.EXE",
            rf"{PF86}\Microsoft Office\root\Office*\EXCEL.EXE",
            rf"{PF}\Microsoft Office\Office*\EXCEL.EXE",
            rf"{PF86}\Microsoft Office\Office*\EXCEL.EXE",
        ),
        mac=("/Applications/Microsoft Excel.app/Contents/MacOS/Microsoft Excel",),
        aliases=("microsoft-excel",),
    ),
    AppCLI(
        "powerpoint", "Microsoft PowerPoint: open presentations",
        '"C:/Users/me/Documents/slides.pptx"', ("powerpnt",),
        windows=(
            rf"{PF}\Microsoft Office\root\Office*\POWERPNT.EXE",
            rf"{PF86}\Microsoft Office\root\Office*\POWERPNT.EXE",
            rf"{PF}\Microsoft Office\Office*\POWERPNT.EXE",
            rf"{PF86}\Microsoft Office\Office*\POWERPNT.EXE",
        ),
        mac=("/Applications/Microsoft PowerPoint.app/Contents/MacOS/Microsoft PowerPoint",),
        aliases=("powerpnt",),
    ),
    AppCLI(
        "tally", "TallyPrime accounting: launch company data or integrate XML/HTTP vouchers on port 9000",
        '/NOINIT /DATA:"C:/TallyPrime/Data"', ("tally", "tallyprime"),
        windows=(
            rf"{PF}\TallyPrime\tally.exe",
            rf"{PF86}\TallyPrime\tally.exe",
            rf"{PF}\Tally.ERP9\tally.exe",
            r"C:\TallyPrime\tally.exe",
            r"C:\Tally.ERP9\tally.exe",
        ),
        aliases=("tallyprime", "tally-erp9"),
    ),
    AppCLI(
        "photoshop", "Adobe Photoshop: run ExtendScript (.jsx) automation scripts to batch-edit, resize and export",
        '"C:/Users/me/scripts/export.jsx"', ("photoshop",),
        windows=(rf"{PF}\Adobe\Adobe Photoshop *\Photoshop.exe",),
        mac=("/Applications/Adobe Photoshop */Adobe Photoshop *.app/Contents/MacOS/Adobe Photoshop *",),
        aliases=("ps", "adobe-photoshop"),
    ),
    AppCLI(
        "zoom", "Zoom meetings: launch or join a meeting directly with a zoommtg:// URL",
        '--url="zoommtg://zoom.us/join?confno=1234567890"', ("zoom",),
        windows=(rf"{APPDATA}\Zoom\bin\Zoom.exe", rf"{PF}\Zoom\bin\Zoom.exe", rf"{PF86}\Zoom\bin\Zoom.exe"),
        mac=("/Applications/zoom.us.app/Contents/MacOS/zoom.us",),
        linux=("/usr/bin/zoom", "/opt/zoom/zoom"),
        aliases=("zoom.us",),
    ),
    AppCLI(
        "whatsapp", "WhatsApp Desktop: open a chat or prefill a message using a whatsapp:// deep link",
        '"whatsapp://send?phone=919876543210&text=Namaste"', ("whatsapp",),
        windows=(rf"{LOCAL}\WhatsApp\WhatsApp.exe", rf"{PF}\WindowsApps\*WhatsAppDesktop*\WhatsApp.exe"),
        mac=("/Applications/WhatsApp.app/Contents/MacOS/WhatsApp",),
    ),
    AppCLI("curl", "HTTP client: fetch URLs, download files, call REST APIs", '-fsSL https://example.com -o page.html', ("curl",)),
    AppCLI("yt-dlp", "Download video or extract audio from web links", '-x --audio-format mp3 "https://example.com/watch?v=1"', ("yt-dlp",), aliases=("ytdlp",)),
    AppCLI("tesseract", "OCR: extract printed text from images in Hindi, Tamil, English and more", 'scan.png out -l hin+eng', ("tesseract",),
           windows=(rf"{PF}\Tesseract-OCR\tesseract.exe",)),
    AppCLI("calibre", "Ebooks: convert EPUB, MOBI, AZW3, HTML and PDF with ebook-convert", 'book.epub book.pdf', ("ebook-convert",),
           windows=(rf"{PF}\Calibre2\ebook-convert.exe",), mac=("/Applications/calibre.app/Contents/MacOS/ebook-convert",),
           aliases=("ebook-convert",)),
    AppCLI("handbrake", "Video transcoding: compress and convert videos to MP4/MKV", '-i input.mov -o output.mp4 --preset="Fast 1080p30"', ("HandBrakeCLI", "handbrake-cli"),
           windows=(rf"{PF}\HandBrake\HandBrakeCLI.exe",), aliases=("handbrakecli",)),
)


PLUGIN_DIR = Path.home() / ".flitli" / "apps"
FIELDS = ("name", "what", "example", "commands", "windows", "mac", "linux", "aliases")
LISTS = ("commands", "windows", "mac", "linux", "aliases")
_told: set[str] = set()  # plugin problems already printed, so each is shown once


def plugin_dir() -> Path:
    return Path(os.environ.get("FLITLI_APPS_DIR") or PLUGIN_DIR).expanduser()


def _plugin(data: dict) -> AppCLI:
    """An AppCLI from one plugin file's fields; ValueError says what is wrong."""
    unknown = sorted(set(data) - set(FIELDS))
    if unknown:
        raise ValueError(f"unknown field(s) {', '.join(unknown)} (allowed: {', '.join(FIELDS)})")
    for key in ("name", "what", "example"):
        if not isinstance(data.get(key), str) or not data[key].strip():
            raise ValueError(f"{key} must be a non-empty text")
    name = data["name"].strip().lower()
    if any(c.isspace() for c in name):
        raise ValueError(f"name {data['name']!r} must be one word (it is typed as: app {name.split()[0]} ...)")
    lists: dict[str, tuple[str, ...]] = {}
    for key in LISTS:
        value = data.get(key, [])
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
            raise ValueError(f"{key} must be a list of texts")
        lists[key] = tuple(v.strip() for v in value)
    if not (lists["commands"] or lists["windows"] or lists["mac"] or lists["linux"]):
        raise ValueError("give commands (names on PATH) or install paths (windows, mac, linux)")
    for key in ("windows", "mac", "linux"):  # %LOCALAPPDATA%, $HOME and ~ in install paths
        lists[key] = tuple(os.path.expanduser(os.path.expandvars(v)) for v in lists[key])
    return AppCLI(name, data["what"].strip(), data["example"].strip(), lists["commands"],
                  lists["windows"], lists["mac"], lists["linux"],
                  tuple(a.lower() for a in lists["aliases"]))


def load_plugins(folder: str | Path | None = None) -> tuple[list[AppCLI], list[str]]:
    """The plugin apps in `folder` (default plugin_dir()), and one message per
    file that was skipped or app that was left out, each naming its file."""
    root = Path(folder) if folder is not None else plugin_dir()
    try:
        files = sorted(root.glob("*.toml")) if root.is_dir() else []
    except OSError:
        files = []
    taken = {key for app in CATALOG for key in (app.name, *app.aliases)}
    found: list[AppCLI] = []
    problems: list[str] = []
    for path in files:
        try:
            app = _plugin(tomllib.loads(path.read_text(encoding="utf-8")))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, ValueError) as exc:
            problems.append(f"{path}: skipped, {exc}")
            continue
        clash = sorted({app.name, *app.aliases} & taken)
        if clash:
            builtin = {k for a in CATALOG for k in (a.name, *a.aliases)}
            whose = "a built-in app" if set(clash) & builtin else "another plugin"
            problems.append(f"{path}: skipped, {', '.join(clash)} is already {whose}")
            continue
        taken.update({app.name, *app.aliases})
        found.append(app)
    return found, problems


def catalog(warn: bool = True) -> tuple[AppCLI, ...]:
    """CATALOG and the plugin apps; each plugin problem is printed once."""
    found, problems = load_plugins()
    for problem in problems:
        if warn and problem not in _told:
            _told.add(problem)
            print(f"flitli: app plugin {problem}", file=sys.stderr)
    return CATALOG + tuple(found)


def _platform_globs(app: AppCLI) -> tuple[str, ...]:
    if sys.platform == "win32":
        return app.windows
    if sys.platform == "darwin":
        return app.mac
    return app.linux


def locate(app: AppCLI) -> str | None:
    for name in app.commands:
        found = shutil.which(name)
        if found:
            return found
    for pattern in _platform_globs(app):
        hits = sorted(glob.glob(pattern))
        if hits:
            return hits[-1]  # newest version sorts last
    return None


def lookup(name: str) -> AppCLI | None:
    key = name.strip().lower()
    for app in catalog():
        if key == app.name or key in app.aliases:
            return app
    return None


# installed() looks for every catalog app on PATH and in the usual install folders:
# on Windows that is thousands of file checks, a second or more, and it ran at the
# start of every task (#170). The answer is kept a while; a new PATH, a new list of
# apps or a new FLITLI_APPS_DIR looks again.
INSTALLED_TTL_S = 300.0
_installed: dict = {}


def installed(fresh: bool = False) -> dict[str, str]:
    """name -> path of every catalog app found on this computer."""
    import time

    apps = catalog()
    key = (tuple(a.name for a in apps), os.environ.get("PATH", ""), os.environ.get("FLITLI_APPS_DIR", ""),
           locate, shutil.which)
    hit = _installed.get("value")
    if not fresh and hit is not None and hit[0] == key and time.monotonic() - hit[1] < INSTALLED_TTL_S:
        return dict(hit[2])
    out: dict[str, str] = {}
    for app in apps:
        path = locate(app)
        if path:
            out[app.name] = path
    _installed["value"] = (key, time.monotonic(), dict(out))
    return out


def forget_installed() -> None:
    """Look again next time (tests, or after installing an app)."""
    _installed.clear()


def describe(found: dict[str, str]) -> str:
    lines = []
    for app in catalog():
        if app.name in found:
            lines.append(f"- {app.name}: {app.what}. Example: app {app.name} {app.example}")
    return "\n".join(lines) or "- (none found)"


def run(name: str, args: list[str], cwd: str | None = None, timeout_s: float = 300.0, stopped=None) -> ShellResult:
    line = f"app {name} " + " ".join(args)
    app = lookup(name)
    if app is None:
        return ShellResult(line, 2, f"no app CLI named {name!r}; known: {', '.join(a.name for a in catalog())}")
    path = locate(app)
    if path is None:
        return ShellResult(line, 127, f"{app.name} is not installed on this computer")
    argv: list[str] | str = [path, *args]
    if path.lower().endswith((".cmd", ".bat")):
        if any('"' in a or "\n" in a for a in args):
            return ShellResult(line, 2, 'could not start it: a quote mark or a line break can\'t be passed to this app')
        # Every part in quotes, and one pair around them all that /s takes off: without it cmd drops the
        # quotes and "C:\\My Folder\\x.py" falls apart at the space.
        argv = 'cmd /d /s /c "' + " ".join(f'"{a}"' for a in argv) + '"'
    try:
        if app.name in {"notepad", "msoffice", "excel", "powerpoint"}:
            # Desktop apps remain open after launching. Waiting for
            # their exit would block the task and could time out on success.
            subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return ShellResult(line, 0, f"Started {app.name}")
        from .shell import run_argv

        code, stdout, stderr, why = run_argv(argv, cwd, timeout_s, stopped)  # a stop ends it at once (#190)
    except OSError as exc:
        return ShellResult(line, 127, f"could not start {app.name}: {exc}")
    if why == "timeout":
        return ShellResult(line, 124, f"[{app.name} stopped after {timeout_s:.0f} s]")
    out = stdout + (("\n" + stderr) if stderr.strip() else "")
    if why == "stopped":
        from .shell import STOPPED

        return ShellResult(line, 130, clip((out.strip() + "\n" + STOPPED).strip()))
    return ShellResult(line, code, clip(out.strip() or "(no output)"))
