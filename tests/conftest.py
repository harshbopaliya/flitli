import pytest

KEY_VARS = (
    "SARVAM_API_KEY", "ANTHROPIC_API_KEY", "CLAUDE_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY",
    "AZURE_OPENAI_API_KEY", "AZURE_AI_API_KEY", "AWS_BEARER_TOKEN_BEDROCK", "DEEPSEEK_API_KEY",
    "MISTRAL_API_KEY", "MOONSHOT_API_KEY", "KIMI_API_KEY", "MINIMAX_API_KEY", "XAI_API_KEY",
    "GROK_API_KEY", "GROQ_API_KEY", "TOGETHER_API_KEY", "FIREWORKS_API_KEY", "OPENROUTER_API_KEY",
    "AI_GATEWAY_API_KEY", "COMPATIBLE_API_KEY",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    """Tests never see the developer's real keys or config file."""
    for var in KEY_VARS:
        monkeypatch.delenv(var, raising=False)
    for var in (
        "FLITLI_INDIC_PORT", "FLITLI_INDIC_ALL", "FLITLI_COMPATIBLE_BASE_URL",
        "FLITLI_PROVIDER", "FLITLI_TASK_FAST", "FLITLI_STT", "FLITLI_LANGUAGE", "FLITLI_SARVAM_MODE",
        "FLITLI_FAKE_REPLIES", "FLITLI_BROWSER_PROFILE", "FLITLI_BROWSER_CDP",
        "FLITLI_SCREEN_GUARD", "FLITLI_SCREEN_GUARD_MODEL", "FLITLI_INR_PER_USD",
        "FLITLI_PRIVATE_APPS", "FLITLI_SCREEN_DEBUG", "FLITLI_REASONING", "FLITLI_TRANSLATE",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("FLITLI_CONFIG", str(tmp_path / "no-config.toml"))
    # A developer's real .env must never reach a test.
    from flitli import config

    monkeypatch.setattr(config, "ENV_FILES", ())
    # nor their standing instructions file (#132)
    from flitli import instructions

    monkeypatch.setattr(instructions, "DEFAULT_FILE", tmp_path / "no-instructions.md")
    monkeypatch.setenv("FLITLI_DATA_DIR", str(tmp_path / "data"))
    # nor their AWS keys, profile or region (bedrock, #9)
    for var in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE",
                "AWS_DEFAULT_PROFILE", "AWS_REGION", "AWS_DEFAULT_REGION", "FLITLI_BEDROCK_BASE_URL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "no-aws-credentials"))
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "no-aws-config"))
    # nor the folder open in their front window (#160)
    from flitli.screen import front

    monkeypatch.setattr(front, "front_folder", lambda: "")
    # nor their own app plugins (#103), or an always-on microphone setting (#125)
    monkeypatch.setenv("FLITLI_APPS_DIR", str(tmp_path / "no-app-plugins"))
    monkeypatch.delenv("FLITLI_ALWAYS_LISTEN", raising=False)
    # Which thinking step each model accepted is remembered per process; tests start fresh.
    from flitli.llm.base import reset_reasoning_cache
    from flitli.llm.openai_chat import reset_learned

    reset_reasoning_cache()
    reset_learned()  # and which request fields a server refused (#80)
    from flitli.hands.apps import forget_installed

    forget_installed()  # and the apps found on this computer (#170)
    from flitli.voice.gemini_live import forget_handles

    forget_handles()  # and Gemini Live's resumption handles (#180)
    monkeypatch.delenv("FLITLI_KEEP_WARM", raising=False)
    yield
    from flitli.llm import warm

    warm.stop()  # a test's kept-open connection never reaches the next test


def last_state(events):
    """The last state the app showed; the request's report comes after it."""
    return [e for e in events if e[0] == "state"][-1]
