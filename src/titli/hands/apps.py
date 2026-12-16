"""Apps that can be driven entirely from their own command line.

Using an app's CLI (LibreOffice converting a document, Godot exporting a
game, Blender rendering a scene) is faster and surer than clicking through its
window. `installed()` lists the ones on this computer for the planner."""

from __future__ import annotations

import glob
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field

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

CATALOG: tuple[AppCLI, ...] = (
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
        "vscode", "VS Code: open a folder or file, diff two files, install extensions",
        '"C:/Users/me/projects/app"',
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
)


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
    for app in CATALOG:
        if key == app.name or key in app.aliases:
            return app
    return None


def installed() -> dict[str, str]:
    """name -> path of every catalog app found on this computer."""
    out: dict[str, str] = {}
    for app in CATALOG:
        path = locate(app)
        if path:
            out[app.name] = path
    return out


def describe(found: dict[str, str]) -> str:
    lines = []
    for app in CATALOG:
        if app.name in found:
            lines.append(f"- {app.name}: {app.what}. Example: app {app.name} {app.example}")
    return "\n".join(lines) or "- (none found)"


def run(name: str, args: list[str], cwd: str | None = None, timeout_s: float = 300.0) -> ShellResult:
    line = f"app {name} " + " ".join(args)
    app = lookup(name)
    if app is None:
        return ShellResult(line, 2, f"no app CLI named {name!r}; known: {', '.join(a.name for a in CATALOG)}")
    path = locate(app)
    if path is None:
        return ShellResult(line, 127, f"{app.name} is not installed on this computer")
    argv = [path, *args]
    if path.lower().endswith((".cmd", ".bat")):
        argv = ["cmd", "/c", *argv]
    try:
        proc = subprocess.run(
            argv, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout_s, stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return ShellResult(line, 124, f"[{app.name} stopped after {timeout_s:.0f} s]")
    except OSError as exc:
        return ShellResult(line, 127, f"could not start {app.name}: {exc}")
    out = proc.stdout + (("\n" + proc.stderr) if proc.stderr.strip() else "")
    return ShellResult(line, proc.returncode, clip(out.strip() or "(no output)"))
