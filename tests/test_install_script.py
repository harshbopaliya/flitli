"""The Windows one-line installer (#169, part of #5): install.ps1 at the repo
root. Content checks run on every OS; Windows also parses the script with
PowerShell's own parser and runs it in dry-run mode, which changes nothing."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "install.ps1"
ONE_LINE = "irm https://raw.githubusercontent.com/harshbopaliya/flitli/main/install.ps1 | iex"


def script() -> str:
    return SCRIPT.read_text(encoding="utf-8")


def code_lines() -> list[str]:
    """The script without its comment lines."""
    return [line for line in script().splitlines() if not line.lstrip().startswith("#")]


def install_args() -> list[str]:
    line = next(line for line in code_lines() if "$installArgs = @(" in line)
    items = line.split("@(", 1)[1].rsplit(")", 1)[0]
    return [quoted or var for quoted, var in re.findall(r"'([^']*)'|(\$\w+)", items)]


def test_the_script_is_plain_ascii_so_windows_powershell_reads_it_the_same_way():
    script().encode("ascii")


def test_it_installs_flitli_as_a_uv_tool_with_python_3_12_and_upgrades_in_place():
    args = install_args()
    assert args[:2] == ["tool", "install"]
    assert args[args.index("--python") + 1] == "3.12"
    assert "--force" in args  # a second run replaces the first install
    assert args[args.index("--reinstall-package") + 1] == "flitli"  # and fetches the newest Flitli
    assert args[-1] == "$Source"
    assert "& $uv @installArgs" in script()


def test_it_installs_from_the_flitli_repository_on_github():
    source = re.search(r"\$Source = \"(.*)\"", script()).group(1)
    assert source.startswith("flitli[")
    assert source.endswith(" @ $Repo/archive/refs/heads/main.zip")
    assert "$Repo = 'https://github.com/harshbopaliya/flitli'" in script()


def test_it_uses_only_extras_that_exist_and_the_ones_live_needs():
    extras_in_pyproject = set(tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
                              ["project"]["optional-dependencies"])
    used = set()
    for group in re.findall(r"flitli\[([^\]]+)\]", script()):
        used |= {name.strip() for name in group.split(",")}
    assert used, "no extras found"
    assert used <= extras_in_pyproject
    assert {"voice", "screen"} <= used  # microphone and the screen agent for `flitli live`


def test_it_installs_uv_with_astrals_official_installer_only_when_missing():
    text = script()
    assert "$UvInstallCommand = 'irm https://astral.sh/uv/install.ps1 | iex'" in text
    assert "-ExecutionPolicy ByPass -c $UvInstallCommand" in text
    assert "$uv = Find-Uv" in text and "if ($uv) {" in text


def test_it_makes_one_start_menu_shortcut_in_the_users_own_programs_folder_running_flitli_live():
    text = script()
    assert "[Environment]::GetFolderPath('Programs')" in text  # the user's Start Menu\Programs, not all users'
    assert "CommonPrograms" not in text
    assert "Join-Path $programs 'Flitli.lnk'" in text  # same name every run, so no duplicate
    assert "$link.TargetPath = $flitli" in text
    assert "$link.Arguments = 'live'" in text


def test_it_ends_by_running_flitli_doctor_and_saying_what_to_do_next():
    text = script()
    assert "& $flitli doctor" in text
    assert text.index("& $flitli doctor") < text.index("'Next:'")
    assert "SARVAM_API_KEY=" in text and "ANTHROPIC_API_KEY=" in text
    assert "Join-Path $HOME '.config\\flitli'" in text  # where config.py reads .env from


def test_it_has_a_dry_run_mode():
    text = script()
    assert "$DryRun = ($env:FLITLI_INSTALL_DRY_RUN -eq '1')" in text
    for step in ("install uv", "run: uv ", "create or replace", "download .env.example", "doctor"):
        assert re.search(r"Write-DryRun .*" + re.escape(step), text), step


def test_it_has_no_hard_coded_user_paths():
    for line in code_lines():
        assert not re.search(r"[A-Za-z]:\\", line), line
        assert "Users\\" not in line and "/Users/" not in line and "/home/" not in line, line


def test_it_never_asks_for_prints_or_reads_secrets():
    text = script()
    assert "Read-Host" not in text and "Get-Credential" not in text
    assert not re.search(r"\$env:\w*(KEY|TOKEN|SECRET)", text, flags=re.I)
    assert not re.search(r"Get-Content[^\n]*keyFile", text)  # an existing key file is never read
    assert not re.search(r"(sk-[A-Za-z0-9]{8}|AIza[0-9A-Za-z_-]{10}|KEY=[A-Za-z0-9])", text)


def test_it_needs_no_admin_and_never_closes_the_users_window():
    text = script()
    assert "RunAs" not in text and "Administrator" not in text and "HKLM" not in text
    for line in code_lines():
        assert not re.search(r"(^|[;{]\s*)exit\b", line.strip()), line  # `exit` under `irm | iex` would close their PowerShell
    assert text.lstrip().splitlines()[-1] == "}" and "\n& {\n" in text  # everything runs in its own scope
    assert "catch {" in text and "Flitli was not installed:" in text


def test_the_readme_shows_the_one_line():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "## Install on Windows" in readme
    assert ONE_LINE in readme
    assert 'pip install -e ".[voice]"' in readme  # the existing instructions stay
    assert ONE_LINE in script()


def powershell(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", *args],
                          cwd=ROOT, capture_output=True, text=True, timeout=180, env=env)


@pytest.mark.skipif(sys.platform != "win32", reason="needs Windows PowerShell")
def test_powershell_parses_the_script_without_errors():
    result = powershell(
        "$e=$null; [System.Management.Automation.Language.Parser]::ParseFile("
        "(Resolve-Path 'install.ps1'),[ref]$null,[ref]$e) | Out-Null; if ($e) { $e; exit 1 }")
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(sys.platform != "win32", reason="needs Windows PowerShell")
def test_dry_run_through_iex_prints_each_step_and_changes_nothing():
    programs = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    shortcut_before = (programs / "Flitli.lnk").exists()
    env = dict(os.environ, FLITLI_INSTALL_DRY_RUN="1")
    # The same way people run it: the script's text piped into Invoke-Expression.
    result = powershell("Get-Content -Raw 'install.ps1' | Invoke-Expression", env=env)
    out = result.stdout + result.stderr
    assert result.returncode == 0, out
    assert "Flitli was not installed" not in out, out
    assert "Dry run finished: nothing was changed." in out, out
    assert "--python 3.12" in out and "--force" in out and "--reinstall-package flitli" in out, out
    assert '"flitli[voice,screen] @ https://github.com/harshbopaliya/flitli/archive/refs/heads/main.zip"' in out, out
    assert "Start Menu\\Programs\\Flitli.lnk" in out, out
    assert "flitli.exe\" live" in out, out
    assert "flitli.exe\" doctor" in out, out
    assert (programs / "Flitli.lnk").exists() == shortcut_before
