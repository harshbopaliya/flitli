"""Exercise desktop release tooling without touching a real user's configuration."""
import os
from pathlib import Path
import zipfile

import pytest

from tools import check_release, install_desktop


def test_dry_run_cannot_install(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(install_desktop.subprocess, "run", lambda *a, **kw: pytest.fail("started a process"))
    install_desktop.install(tmp_path, dry_run=True, wheelhouse=tmp_path)
    assert not list(tmp_path.iterdir())
    plan = capsys.readouterr().out
    assert "--no-index" in plan and "live --setup" in plan


def test_install_preserves_existing_keys(tmp_path):
    target = tmp_path / "config" / ".env"
    assert install_desktop.initialize_keys(target)
    assert target.read_bytes() == (install_desktop.ROOT / ".env.example").read_bytes()
    if os.name != "nt":
        assert target.stat().st_mode & 0o077 == 0
    target.write_text("test=keep", encoding="utf-8")
    assert not install_desktop.initialize_keys(target)
    assert target.read_text(encoding="utf-8") == "test=keep"


def test_install_checks_dependencies_before_creating_key_file(monkeypatch, tmp_path):
    calls = []
    def run(command, **kwargs):
        assert kwargs["check"]
        assert not (tmp_path / ".config").exists()
        calls.append(command)
    monkeypatch.setattr(install_desktop.subprocess, "run", run)
    install_desktop.install(tmp_path)
    assert "venv" in calls[0] and ".[voice,screen]" in calls[1]
    assert "flitli.overlay" in calls[2][-1] and calls[3][-1] == "--version"
    assert (tmp_path / ".config/flitli/.env").is_file()


def test_release_rejects_missing_stale_and_private_files(tmp_path, monkeypatch):
    monkeypatch.setattr(check_release, "ROOT", tmp_path)
    source = tmp_path / "src/flitli"
    source.mkdir(parents=True)
    (source / "live.py").write_bytes(b"pass")
    wheel = tmp_path / "fake.whl"
    for entries, reason in [({}, "Missing"), ({"flitli/live.py": b"old"}, "Stale"),
                            ({"flitli/live.py": b"pass", ".env": b""}, "Unexpected"),
                            ({"flitli/live.py": b"pass"}, "22 scheduled")]:
        with zipfile.ZipFile(wheel, "w") as archive:
            for name, data in entries.items():
                archive.writestr(name, data)
        with pytest.raises(ValueError, match=reason):
            check_release.verify(wheel)
