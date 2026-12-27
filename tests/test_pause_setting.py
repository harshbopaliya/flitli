"""The pause that ends what you said (issue #197): 750 ms by default, 700 ms
with speed fast, the same with or without --stream-input, and easy to change
back with pause_ms, --pause-ms or FLITLI_PAUSE_MS. FLITLI_SILENCE_MS still
wins. Offline."""

from __future__ import annotations

import pytest

from flitli import config
from flitli.config import Config, ConfigError
from flitli.voice import mic


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    for name in ("FLITLI_SILENCE_MS", "FLITLI_PAUSE_MS", "FLITLI_SPEED"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("FLITLI_CONFIG", str(tmp_path / "none.toml"))


def test_default_is_750_ms_and_700_when_fast():
    assert mic.silence_s() == 0.75
    assert mic.turn_silence(Config()) == 0.75
    assert mic.turn_silence(Config(stream_input=True)) == 0.75
    assert mic.turn_silence(Config(speed="fast")) == 0.7
    assert mic.turn_silence(None) == 0.75


def test_pause_ms_setting_changes_it_back():
    assert mic.turn_silence(Config(pause_ms=1000)) == 1.0
    assert mic.silence_s(Config(pause_ms=1000, speed="fast")) == 1.0  # set by hand: wins over speed
    assert mic.turn_silence(Config(pause_ms="1200")) == 1.2  # from an environment variable
    assert mic.turn_silence(Config(pause_ms=0)) == 0.75  # 0 means the default


def test_flitli_silence_ms_still_wins(monkeypatch):
    monkeypatch.setenv("FLITLI_SILENCE_MS", "900")
    assert mic.turn_silence(Config(pause_ms=1200)) == 0.9
    monkeypatch.setenv("FLITLI_SILENCE_MS", "50")
    assert mic.silence_s() == 0.3  # too short cuts people off
    monkeypatch.setenv("FLITLI_SILENCE_MS", "soon")
    assert mic.silence_s() == 0.75


def test_config_file_env_and_flag(monkeypatch, tmp_path):
    file = tmp_path / "config.toml"
    file.write_text("pause_ms = 1000\n", encoding="utf-8")
    assert config.load(file).pause_ms == 1000
    assert config.load(file, pause_ms=600).pause_ms == 600  # the flag wins over the file
    monkeypatch.setenv("FLITLI_PAUSE_MS", "1100")
    assert config.load(tmp_path / "none.toml").pause_ms == 1100
    monkeypatch.delenv("FLITLI_PAUSE_MS")
    assert config.load(tmp_path / "none.toml").pause_ms == 0


@pytest.mark.parametrize("bad", ["soon", "100", "9000"])
def test_bad_values_are_refused(tmp_path, bad):
    file = tmp_path / "config.toml"
    file.write_text(f'pause_ms = "{bad}"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="pause_ms"):
        config.load(file)


def test_barge_in_uses_the_same_setting():
    from pathlib import Path
    live = (Path(mic.__file__).parents[1] / "live.py").read_text(encoding="utf-8")
    assert "silence_s=mic.silence_s())" not in live  # each barge-in passes the live config
    assert live.count("silence_s=mic.silence_s(self.cfg))") == 2


def test_flitli_live_takes_pause_ms():
    from flitli.cli import build_parser
    args = build_parser().parse_args(["live", "--pause-ms", "1000"])
    assert args.pause_ms == 1000
