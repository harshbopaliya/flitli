"""Install this checkout for one user. Run with Python 3.11+ on any desktop."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def initialize_keys(target: Path) -> bool:
    """Never overwrite an existing key file or copy a developer's local .env."""
    template = (ROOT / ".env.example").read_bytes()
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return False
    with os.fdopen(fd, "wb") as stream:
        stream.write(template)
    return True


def install(home: Path, dry_run=False, wheelhouse: Path | None = None):
    linux = sys.platform.startswith("linux")
    base = home / ".local" / "share" / "flitli" / "desktop"
    windows = sys.platform == "win32"
    tools = base / ("Scripts" if windows else "bin")
    python = tools / ("python.exe" if windows else "python")
    app = tools / ("flitli.exe" if windows else "flitli")
    keys = home / ".config" / "flitli" / ".env"
    if base.exists() and not (base / "pyvenv.cfg").is_file():
        raise SystemExit(f"Expected a virtual environment at {base}. No changes made.")
    if wheelhouse and not wheelhouse.is_dir():
        raise SystemExit("Specify a directory of pre-downloaded dependencies.")
    commands = []
    if not python.is_file():
        # The AT-SPI bindings on Linux are supplied by the distribution.
        flags = ["--system-site-packages"] if linux else []
        commands.append([sys.executable, "-m", "venv", *flags, str(base)])
    offline = ["--no-index", "--find-links", str(wheelhouse.resolve())] if wheelhouse else []
    commands.extend([
        [str(python), "-m", "pip", "install", *offline, ".[voice,screen]"],
        [str(python), "-c", "import tkinter, sounddevice, websockets, flitli.overlay"],
        [str(app), "--version"],
    ])
    for command in commands:
        if dry_run:
            print("Would run", command)
        else:
            subprocess.run(command, cwd=ROOT, check=True)
    if dry_run:
        print("Would create only if missing", keys)
    else:
        print("Created" if initialize_keys(keys) else "Kept existing", keys)
    print("Start live setup with", ('& ' if windows else '') + f'"{app}" live --setup')


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--wheelhouse", type=Path, help="Install dependencies offline from this directory")
    args = parser.parse_args()
    if sys.version_info < (3, 11):
        parser.error("Python 3.11 or later is required")
    install(Path.home(), args.dry_run, args.wheelhouse)
