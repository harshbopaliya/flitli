import re
from pathlib import Path

import pytest

from flitli import constants, languages
from flitli.config import FIELDS, VENDORS, Config, load, read_env_file

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / ".env.example"
NAMES = set(re.findall(r"^(?:# )?([A-Z][A-Z0-9_]+)=", EXAMPLE.read_text(encoding="utf-8"), re.M))


def test_env_example_holds_no_values():
    """A fresh copy changes nothing, and nobody's key ends up in git."""
    assert read_env_file(EXAMPLE) == {"SARVAM_API_KEY": "", "ANTHROPIC_API_KEY": ""}
    assert not re.search(r"(?:_KEY|BEDROCK)=\S", EXAMPLE.read_text(encoding="utf-8"))


def test_env_example_names_are_read_by_the_code():
    code = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "src" / "flitli").rglob("*.py") if p.name != "constants.py")
    known = {f"FLITLI_{f.upper()}" for f in FIELDS} | {f"FLITLI_{v.upper()}_BASE_URL" for v in VENDORS}
    assert [n for n in sorted(NAMES) if n not in known and f'"{n}"' not in code] == []


def test_env_example_lists_a_key_for_every_vendor():
    assert [name for name, v in VENDORS.items() if v.key_envs and not NAMES & set(v.key_envs)] == []


def test_constants_pick_the_models(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    assert load().model_spec() == f"anthropic:{constants.BRAIN_MODELS['anthropic']}"
    monkeypatch.setattr(constants, "BRAIN", "ollama:qwen3")
    monkeypatch.setattr(constants, "SCREEN", "gemini:gemini-3.5-flash")
    assert load().model_spec() == "ollama:qwen3" and load().screen_spec() == "gemini:gemini-3.5-flash"
    monkeypatch.setenv("FLITLI_PROVIDER", "sarvam:sarvam-105b")  # .env wins over constants.py
    assert load().model_spec() == "sarvam:sarvam-105b"


@pytest.mark.parametrize("vendor", [*constants.BRAIN_ORDER, *constants.SCREEN_ORDER])
def test_every_automatic_vendor_has_a_model(vendor):
    assert constants.BRAIN_MODELS[vendor] and Config().vendor(vendor).default_model


def test_constants_are_valid_choices():
    assert constants.SARVAM_STT_MODE in constants.SARVAM_STT_MODES
    assert constants.VOICE_LAYER in ("", *constants.VOICE_LAYERS)
    assert constants.TRANSLATE_REPLIES <= set(languages.INDIAN)
