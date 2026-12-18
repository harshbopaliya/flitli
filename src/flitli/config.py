"""Settings: one TOML file, environment variables, then command-line flags.
The default models are in constants.py.

    ~/.config/flitli/config.toml     (FLITLI_CONFIG points elsewhere)

    provider = "gemini:gemini-3.5-flash"
    stt = "sarvam:saaras:v4"
    language = "hi"
    data_dir = "~/.flitli"

    [base_urls]
    ollama = "http://192.168.1.20:11434/v1"

API keys come from environment variables (each vendor names the variables
its key may be in, VENDORS below). For convenience they can also sit in a
`.env` file, read from the current folder and from ~/.config/flitli/.env:

    SARVAM_API_KEY=...
    CLAUDE_API_KEY=...

Variables already set in the environment win over the file. Flitli never
writes keys anywhere."""

from __future__ import annotations

import ipaddress
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from . import constants
from .constants import BRAIN_MODELS, BRAIN_ORDER, SCREEN_ORDER, VOICE_LAYERS


@dataclass(frozen=True)
class Vendor:
    """How to reach one model provider."""

    kind: str  # adapter in flitli.llm: openai, anthropic, gemini, sarvam, azure, fake
    base_url: str
    key_envs: tuple[str, ...] = ()
    default_model: str = ""
    fast_model: str = ""

    @property
    def needs_key(self) -> bool:
        return bool(self.key_envs)


VENDORS: dict[str, Vendor] = {
    "sarvam": Vendor("sarvam", "https://api.sarvam.ai", ("SARVAM_API_KEY",), BRAIN_MODELS["sarvam"]),
    "anthropic": Vendor("anthropic", "https://api.anthropic.com/v1", ("ANTHROPIC_API_KEY", "CLAUDE_API_KEY"), BRAIN_MODELS["anthropic"], "claude-haiku-5-5"),
    "gemini": Vendor("gemini", "https://generativelanguage.googleapis.com/v1beta", ("GEMINI_API_KEY", "GOOGLE_API_KEY"), BRAIN_MODELS["gemini"]),
    "openai": Vendor("openai", "https://api.openai.com/v1", ("OPENAI_API_KEY",)),
    "azure": Vendor("azure", "", ("AZURE_OPENAI_API_KEY", "AZURE_AI_API_KEY")),
    "bedrock": Vendor("openai", "https://bedrock-runtime.us-east-1.amazonaws.com/openai/v1", ("AWS_BEARER_TOKEN_BEDROCK",)),
    "deepseek": Vendor("openai", "https://api.deepseek.com/v1", ("DEEPSEEK_API_KEY",)),
    "mistral": Vendor("openai", "https://api.mistral.ai/v1", ("MISTRAL_API_KEY",)),
    "moonshot": Vendor("openai", "https://api.moonshot.ai/v1", ("MOONSHOT_API_KEY", "KIMI_API_KEY")),
    "minimax": Vendor("openai", "https://api.minimax.io/v1", ("MINIMAX_API_KEY",)),
    "xai": Vendor("openai", "https://api.x.ai/v1", ("XAI_API_KEY", "GROK_API_KEY")),
    "groq": Vendor("openai", "https://api.groq.com/openai/v1", ("GROQ_API_KEY",)),
    "together": Vendor("openai", "https://api.together.xyz/v1", ("TOGETHER_API_KEY",)),
    "fireworks": Vendor("openai", "https://api.fireworks.ai/inference/v1", ("FIREWORKS_API_KEY",)),
    "openrouter": Vendor("openai", "https://openrouter.ai/api/v1", ("OPENROUTER_API_KEY",)),
    "vercel": Vendor("openai", "https://ai-gateway.vercel.sh/v1", ("AI_GATEWAY_API_KEY",)),
    "ollama": Vendor("openai", "http://127.0.0.1:11434/v1", (), BRAIN_MODELS["ollama"]),
    "lmstudio": Vendor("openai", "http://127.0.0.1:1234/v1"),
    "vllm": Vendor("openai", "http://127.0.0.1:8000/v1"),
    "local": Vendor("openai", "http://127.0.0.1:8000/v1"),
    "fake": Vendor("fake", ""),
}
ALIASES = {"claude": "anthropic", "google": "gemini", "kimi": "moonshot", "grok": "xai", "aws": "bedrock"}

SEEING_KINDS = ("anthropic", "gemini", "openai", "azure", "fake")  # adapters that send images
DEFAULT_PRIVATE_APPS: tuple[str, ...] = (
    "1password",
    "bitwarden",
    "keepass",
    "keepassxc",
    "lastpass",
    "dashlane",
    "proton pass",
    "netbanking",
    "hdfc",
    "icici",
    "sbi",
    "axis bank",
    "kotak",
    "paypal",
    "paytm",
    "phonepe",
    "gpay",
    "google pay",
    "zerodha",
    "kite",
    "metamask",
    "phantom",
    "exodus",
    "electrum",
    "ledger live",
    "trezor",
    "signal",
    "whatsapp",
    "telegram",
)

DEFAULT_PATH = Path.home() / ".config" / "flitli" / "config.toml"


class ConfigError(ValueError):
    pass


def split_spec(spec: str) -> tuple[str, str]:
    """"openrouter:google/gemini-3.5-flash" -> ("openrouter", "google/gemini-3.5-flash")."""
    vendor, _, model = spec.strip().partition(":")
    vendor = vendor.strip().lower()
    return ALIASES.get(vendor, vendor), model.strip()


def is_loopback(host: str | None) -> bool:
    if not host:
        return False
    host = host.strip("[]").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_url(vendor: str, url: str) -> str:
    """The URL, if it is safe to send keys and data to; else ConfigError.
    https anywhere, http only to this computer, never credentials in the URL."""
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018 - raises on a bad port
    except ValueError:
        raise ConfigError(f"the URL for {vendor} is not valid") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ConfigError(f"the URL for {vendor} must start with https://")
    if parts.username or parts.password:
        raise ConfigError(f"the URL for {vendor} must not contain a user name or password")
    if parts.scheme == "http" and not is_loopback(parts.hostname) and os.environ.get("FLITLI_ALLOW_HTTP") != "1":
        raise ConfigError(
            f"the URL for {vendor} uses http:// to another computer, which would send your key unencrypted; "
            "use https:// (or set FLITLI_ALLOW_HTTP=1 on a network you trust)"
        )
    return url.rstrip("/")


SHORT_TASK_CHARS = 60
_LONG_TASK_HINTS = (" and then ", " then ", " convert ", " script ", " build ", " create ", " write ", " game ", " website ")


def is_short_task(task: str) -> bool:
    """Heuristic for routing simple, single-step prompts to a smaller fast model."""
    text = " ".join(task.strip().split())
    if not text or len(text) > SHORT_TASK_CHARS or "\n" in task:
        return False
    low = f" {text.lower()} "
    if any(hint in low for hint in _LONG_TASK_HINTS):
        return False
    return len(text.split()) <= 10


@dataclass
class Config:
    provider: str = field(default_factory=lambda: constants.BRAIN)
    stt: str = ""
    screen: str = field(default_factory=lambda: constants.SCREEN)  # vendor:model that looks at the screen (gui steps)
    voice_layer: str = field(default_factory=lambda: constants.VOICE_LAYER)  # sarvam, gemini-live or openai-live: hears you and speaks replies
    language: str = ""
    data_dir: str = str(Path.home() / ".flitli")
    max_turns: int = 15
    base_urls: dict[str, str] = field(default_factory=dict)
    screen_fast: str = ""  # optional small fast vendor:model for routine screen steps; "" = off
    screen_guard: bool = True  # second risk check for screen steps (rules-first, offline)
    screen_guard_model: str = ""  # optional small local vendor:model for guard second opinion
    private_apps: tuple[str, ...] = ()  # empty = use DEFAULT_PRIVATE_APPS
    screen_debug: bool = False  # never save screenshots to disk unless explicitly enabled
    sensitive_apps: tuple[str, ...] = DEFAULT_PRIVATE_APPS

    def vendor(self, name: str) -> Vendor:
        name = ALIASES.get(name, name)
        if name not in VENDORS:
            raise ConfigError(f"unknown provider {name!r}; known: {', '.join(sorted(VENDORS))}")
        return VENDORS[name]

    def api_key(self, vendor: str) -> str | None:
        for env in self.vendor(vendor).key_envs:
            if os.environ.get(env):
                return os.environ[env]
        return None

    def key_env(self, vendor: str) -> str | None:
        """Name of the variable the key was found in (for messages)."""
        for env in self.vendor(vendor).key_envs:
            if os.environ.get(env):
                return env
        return None

    def base_url(self, vendor: str) -> str:
        vendor = ALIASES.get(vendor, vendor)
        env = os.environ.get(f"FLITLI_{vendor.upper()}_BASE_URL")
        url = env or self.base_urls.get(vendor) or self.vendor(vendor).base_url
        return check_url(vendor, url) if url else ""

    def model_spec(self) -> str:
        """The configured provider, or the first vendor with a key."""
        if self.provider:
            return self.provider
        for name in BRAIN_ORDER:
            if self.api_key(name):
                return f"{name}:{VENDORS[name].default_model}"
        raise ConfigError(
            "no model chosen: pass --provider (for example gemini:gemini-3.5-flash or ollama:qwen3), "
            "or set a key such as SARVAM_API_KEY, ANTHROPIC_API_KEY or GEMINI_API_KEY"
        )

    def model_candidates(self, task: str = "") -> list[str]:
        """Ordered `vendor:model` candidates from BRAIN_ORDER when no provider was set.

        When the user explicitly chose `--provider` / `FLITLI_PROVIDER` / config
        `provider` / `constants.BRAIN`, never silently fall back to a different vendor."""
        if self.provider:
            return [self.provider]
        specs: list[str] = []
        short = bool(task and is_short_task(task))
        for name in BRAIN_ORDER:
            if not self.api_key(name):
                continue
            v = VENDORS[name]
            if short and v.fast_model and v.fast_model != v.default_model:
                specs.append(f"{name}:{v.fast_model}")
            if v.default_model:
                specs.append(f"{name}:{v.default_model}")
        if not specs:
            return [self.model_spec()]
        return specs

    def screen_spec(self) -> str:
        """The model that looks at the screen: configured, else Claude or
        Gemini when its key is set, else the main model if its API can take
        images. Sarvam's chat models read text only."""
        if self.screen:
            return self.screen
        for name in SCREEN_ORDER:
            if self.api_key(name):
                return f"{name}:{VENDORS[name].default_model}"
        main = self.model_spec()
        vendor, _ = split_spec(main)
        if self.vendor(vendor).kind in SEEING_KINDS:
            return main
        raise ConfigError(
            "the screen agent needs a model that can see: set ANTHROPIC_API_KEY or GEMINI_API_KEY, "
            "or pass --screen vendor:model (for example openai:gpt-5.1 or ollama:qwen3-vl)"
        )

    def voice(self) -> str:
        """The layer that turns your speech into text and replies into speech.
        It only translates between you and the brain; it never does the task.
        Configured, else Sarvam when its key is set, else Gemini Live, else
        OpenAI live."""
        if self.voice_layer:
            if self.voice_layer not in VOICE_LAYERS:
                raise ConfigError(f"unknown voice layer {self.voice_layer!r}; use {', '.join(VOICE_LAYERS)}")
            return self.voice_layer
        if self.api_key("sarvam"):
            return "sarvam"
        if self.api_key("gemini"):
            return "gemini-live"
        if self.api_key("openai"):
            return "openai-live"
        return "sarvam"

    def stt_spec(self) -> str:
        """The configured speech-to-text, else the voice layer's."""
        if self.stt:
            return self.stt
        if self.voice() == "gemini-live" and self.api_key("gemini"):
            return f"gemini-live:{constants.GEMINI_LIVE_STT_MODEL}"
        if self.voice() == "openai-live" and self.api_key("openai"):
            return f"openai-live:{constants.OPENAI_LIVE_STT_MODEL}"
        if self.api_key("sarvam"):
            return f"sarvam:{constants.SARVAM_STT_MODEL}"
        if self.api_key("openai"):
            return f"openai:{constants.OPENAI_STT_MODEL}"
        raise ConfigError("no speech-to-text: set SARVAM_API_KEY (22 Indian languages), GEMINI_API_KEY (Gemini Live) or OPENAI_API_KEY (OpenAI live), or pass --stt")


FIELDS = (
    "provider", "stt", "screen", "screen_fast", "screen_guard", "screen_guard_model",
    "private_apps", "screen_debug", "sensitive_apps", "voice_layer", "language", "data_dir", "max_turns",
)

ENV_FILES = (Path(".env"), Path.home() / ".config" / "flitli" / ".env")


def read_env_file(path: Path) -> dict[str, str]:
    """NAME=value lines of a .env file. Blank lines and # comments are
    skipped; `export ` and matching quotes around the value are removed."""
    out: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.removeprefix("export ").partition("=")
        name, value = name.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if name.isidentifier():
            out[name] = value
    return out


def load_env_files(paths=None) -> list[Path]:
    """Put .env values into the environment where not already set. Returns
    the files read."""
    used = []
    for path in ENV_FILES if paths is None else paths:
        path = Path(path).expanduser()
        if not path.is_file():
            continue
        try:
            values = read_env_file(path)
        except (OSError, UnicodeDecodeError):
            continue
        for name, value in values.items():
            if value and not os.environ.get(name):
                os.environ[name] = value
        used.append(path)
    return used


def load(path: str | Path | None = None, **overrides) -> Config:
    """Defaults, then the config file, then FLITLI_<FIELD> variables, then
    `overrides` (command-line flags; None means not given)."""
    cfg = Config()
    file = Path(path or os.environ.get("FLITLI_CONFIG") or DEFAULT_PATH).expanduser()
    if file.is_file():
        try:
            data = tomllib.loads(file.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError) as exc:
            raise ConfigError(f"cannot read {file}: {exc}") from None
        for key in FIELDS:
            if key in data:
                setattr(cfg, key, data[key])
        urls = data.get("base_urls", {})
        if not isinstance(urls, dict):
            raise ConfigError(f"{file}: base_urls must be a table")
        cfg.base_urls = {ALIASES.get(k, k): str(v) for k, v in urls.items()}
        unknown = set(data) - set(FIELDS) - {"base_urls"}
        if unknown:
            raise ConfigError(f"{file}: unknown setting(s) {', '.join(sorted(unknown))}")
    for key in FIELDS:
        env = os.environ.get(f"FLITLI_{key.upper()}")
        if env:
            setattr(cfg, key, env)
    for key, value in overrides.items():
        if value is not None:
            setattr(cfg, key, value)
    if isinstance(cfg.screen_guard, str):
        low = cfg.screen_guard.strip().lower()
        if low in {"1", "true", "yes", "on"}:
            cfg.screen_guard = True
        elif low in {"0", "false", "no", "off"}:
            cfg.screen_guard = False
        else:
            raise ConfigError("screen_guard must be true or false")
    else:
        cfg.screen_guard = bool(cfg.screen_guard)
    if isinstance(cfg.private_apps, str):
        cfg.private_apps = tuple(p.strip() for p in cfg.private_apps.split(",") if p.strip())
    else:
        cfg.private_apps = tuple(str(p).strip() for p in cfg.private_apps if str(p).strip())
    if isinstance(cfg.screen_debug, str):
        cfg.screen_debug = cfg.screen_debug.strip().lower() in {"1", "true", "yes", "on"}
    else:
        cfg.screen_debug = bool(cfg.screen_debug)
    if isinstance(cfg.sensitive_apps, str):
        cfg.sensitive_apps = tuple(p.strip() for p in cfg.sensitive_apps.split(",") if p.strip())
    else:
        cfg.sensitive_apps = tuple(str(p).strip() for p in cfg.sensitive_apps if str(p).strip())
    try:
        cfg.max_turns = int(cfg.max_turns)
    except (TypeError, ValueError):
        raise ConfigError("max_turns must be a whole number") from None
    if cfg.max_turns < 1:
        raise ConfigError("max_turns must be at least 1")
    return cfg


def apply_sensitive_app_overrides(apps: tuple[str, ...], overrides: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    """Apply `--sensitive-app` additions (`foo` / `+foo`) or removals (`-foo`) for one run."""
    current = list(apps)
    for raw in overrides:
        item = raw.strip()
        if not item:
            continue
        if item.startswith("-"):
            target = item[1:].strip().lower()
            current = [a for a in current if a.lower() != target]
        else:
            name = item.lstrip("+").strip()
            if name and all(a.lower() != name.lower() for a in current):
                current.append(name)
    return tuple(current)
