"""The Desktop the person sees, also when OneDrive moved it."""

from __future__ import annotations

from pathlib import Path

from flitli.hands import filetree
from flitli.hands.agent import system_prompt


def _home(monkeypatch, tmp_path, moved):
    for name in ("Desktop", "Documents"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(filetree, "_registry_folders", lambda: moved)


def test_moved_desktop_wins_and_the_old_one_is_still_searched(tmp_path, monkeypatch):
    real = tmp_path / "OneDrive - Work" / "Desktop"
    real.mkdir(parents=True)
    _home(monkeypatch, tmp_path, {"Desktop": str(real)})
    assert filetree.user_folders() == {"Desktop": real, "Documents": tmp_path / "Documents"}
    assert filetree.default_roots() == [real, tmp_path / "Documents", tmp_path / "Desktop"]
    prompt = system_prompt("en", {}, False, "", ".")
    assert f"Desktop: {real}\n" in prompt and f"Desktop: {tmp_path / 'Desktop'}\n" not in prompt


def test_usual_places_without_a_registry(tmp_path, monkeypatch):
    _home(monkeypatch, tmp_path, {})
    assert filetree.user_folders()["Desktop"] == tmp_path / "Desktop"


def test_a_moved_folder_that_is_gone_is_not_offered(tmp_path, monkeypatch):
    _home(monkeypatch, tmp_path, {"Desktop": str(tmp_path / "unplugged" / "Desktop")})
    assert "Desktop" not in filetree.user_folders()
