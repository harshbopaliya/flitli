import pytest

KEY_VARS = (
    "SARVAM_API_KEY", "ANTHROPIC_API_KEY", "CLAUDE_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY",
    "AZURE_OPENAI_API_KEY", "AZURE_AI_API_KEY", "AWS_BEARER_TOKEN_BEDROCK", "DEEPSEEK_API_KEY",
    "MISTRAL_API_KEY", "MOONSHOT_API_KEY", "KIMI_API_KEY", "MINIMAX_API_KEY", "XAI_API_KEY",
    "GROK_API_KEY", "GROQ_API_KEY", "TOGETHER_API_KEY", "FIREWORKS_API_KEY", "OPENROUTER_API_KEY",
    "AI_GATEWAY_API_KEY",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    """Tests never see the developer's real keys or config file."""
    for var in KEY_VARS:
        monkeypatch.delenv(var, raising=False)
    for var in ("OPENDIVE_PROVIDER", "OPENDIVE_STT", "OPENDIVE_LANGUAGE", "OPENDIVE_SARVAM_MODE", "OPENDIVE_FAKE_REPLIES"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("OPENDIVE_CONFIG", str(tmp_path / "no-config.toml"))
    # A developer's real .env must never reach a test.
    from opendive import config

    monkeypatch.setattr(config, "ENV_FILES", ())
    monkeypatch.setenv("OPENDIVE_DATA_DIR", str(tmp_path / "data"))
