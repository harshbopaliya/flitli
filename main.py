"""Start Flitli Live from this checkout with python main.py."""

import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parent


def live_args(args):
    """Apply launcher defaults while leaving the normal Flitli CLI unchanged."""
    flags = {arg.partition("=")[0] for arg in args}
    defaults = ["live", "--provider", "openai:gpt-6-luna", "--speed", "fast"]
    # Model tiers, held at the small model while testing: `--route-max strong` (or medium)
    # raises the ceiling. A model you chose with --provider is used as it is.
    defaults.extend(["--route-max", "small"])
    if "--provider" not in flags:
        defaults.extend(["--route", "auto"])
    if not flags.intersection({"--talker", "--voice-layer", "--stt"}):
        defaults.extend(["--voice-layer", "sarvam", "--talker", "sarvam"])
    if not flags.intersection({"--stt", "--no-lanes"}):
        defaults.append("--stream-input")
    return [*defaults, *args]


def main():
    env = ROOT / ".venv"
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if python.is_file() and Path(sys.prefix).resolve() != env.resolve():
        return subprocess.call([str(python), str(ROOT / "main.py"), *sys.argv[1:]], cwd=ROOT)

    os.chdir(ROOT)
    try:
        from flitli.cli import main as cli
    except ModuleNotFoundError as exc:
        print(f'Missing {exc.name}. Run uv venv and uv pip install -e ".[voice,screen]" in {ROOT}.',
              file=sys.stderr)
        return 1
    return cli(live_args(sys.argv[1:]))


if __name__ == "__main__":
    raise SystemExit(main())
