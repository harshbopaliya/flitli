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
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import urlsplit

from . import constants
from .constants import BRAIN_MODELS, BRAIN_ORDER, SCREEN_ORDER, VOICE_LAYERS


@dataclass(frozen=True)
class Vendor:
    """How to reach one model provider."""

    kind: str  # adapter in flitli.llm: openai, anthropic, gemini, sarvam, azure, bedrock, vertex, fake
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
    # Converse API (#9): a Bedrock API key, else AWS credentials; region from AWS_REGION or ~/.aws/config
    "bedrock": Vendor("bedrock", "", ("AWS_BEARER_TOKEN_BEDROCK",)),
    # Vertex AI (#4): a service account, gcloud sign-in or VERTEX_ACCESS_TOKEN; GOOGLE_CLOUD_PROJECT, GOOGLE_CLOUD_LOCATION
    "vertex": Vendor("vertex", ""),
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
    "compatible": Vendor("openai", "", ("COMPATIBLE_API_KEY",)),
    "fake": Vendor("fake", ""),
}
ALIASES = {"claude": "anthropic", "google": "gemini", "kimi": "moonshot", "grok": "xai", "aws": "bedrock"}

SCREENSHOT_FORMATS = ("jpeg", "png")  # screen.capture.FORMATS
SEEING_KINDS = ("anthropic", "gemini", "openai", "azure", "bedrock", "vertex", "fake")  # adapters that send images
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
_SEQUENCE_HINTS = ("और फिर", "उसके बाद", "ફરી પછી", "અને પછી", "তারপর", "பிறகு", "తర్వాత", "ನಂತರ", "പിന്നെ", "پھر", " phir ")


def is_short_task(task: str) -> bool:
    """Heuristic for routing simple, single-step prompts to a smaller fast model."""
    text = " ".join(task.strip().split())
    if not text or len(text) > SHORT_TASK_CHARS or "\n" in task:
        return False
    low = f" {text.lower()} "
    if any(hint in low for hint in _LONG_TASK_HINTS):
        return False
    if any(hint in low for hint in _SEQUENCE_HINTS):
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
    private_apps: tuple[str, ...] = ()  # empty = use screen.redact.DEFAULT_PRIVATE_APPS
    screen_debug: bool = False  # never save screenshots to disk unless explicitly enabled
    screenshot_format: str = "jpeg"  # how screenshots go to the model: jpeg (smaller, faster) or png
    barge_in: bool = True  # in flitli live, talking over a spoken reply stops it and starts a new task
    stay_connected: bool = False  # in flitli live, one voice session stays open for the whole task (#48)
    session_idle_s: float = 120.0  # with stay_connected: close the session after this long with nobody speaking
    lanes: bool = True  # in flitli live, a live talker answers at once and the agent works behind it (#125); needs a live voice layer
    show_in_recordings: bool = False  # let the live overlay appear in screen recordings; off by default
    always_listen: bool = False  # flitli live: the microphone stays open between tasks, so you just speak (#125)
    camera: bool = False  # one webcam frame when the person asks (#129); off by default, never saved
    drag_pause_ms: int = 20  # between a screen drag's small moves (#94): raise it for apps that miss fast drags
    instructions: str = ""  # your standing instructions for every task (#132): the text, or a path to a file
    status_pill: bool = True  # flitli live: a small pill with the step count, Pause and Stop while a task runs (#42)
    audit_log: bool = True  # one local line per screen step (no screenshots, no typed text), for flitli audit (#56)
    instructions_file: str = ""  # --instructions-file; else ~/.config/flitli/instructions.md when it exists
    reasoning: str = "off"  # how much every model thinks before answering: off, low, medium, high or default
    # who translates: "" (Sarvam, as always), gemini, openai or sarvam (vendor or vendor:model),
    # or "no" (--no-translate: you speak English, nothing is translated either way)
    translate: str = ""
    english_brain: bool = False  # live session option for monolingual task models
    action_speed: str = "auto"
    stream_input: bool = False
    pause_ms: int = 0  # how long a pause ends what you said, in ms; 0 = 750 (700 with speed fast), 1000 was the old wait
    controls_only: bool = False  # use accessibility labels without screen images in live sessions
    talker_voice: bool = True  # flitli live: Gemini Live / OpenAI Realtime talkers speak in their own voice, no second text-to-speech call (#168)
    talker: str = ""  # flitli live's talker: gemini-live, openai-live or sarvam; "" = by language (#126)
    speed: str = field(default_factory=lambda: constants.SPEED)  # fast, balanced or smart (#130): see SPEED_TABLE
    prompt_cache: bool = True  # ask providers to reuse the repeated start of each prompt; off to measure the gain
    keep_warm: bool = True  # flitli live: keep the model's connection open between tasks (llm/warm.py)
    early_open: bool = False  # flitli live: "open <app> and ..." opens the app while the rest is still said
    fast_mode: bool = False  # OpenAI's Fast mode for OpenAI models: quicker answers at about twice the price
    hand_set: frozenset = field(default_factory=frozenset, repr=False, compare=False)  # set by hand: wins over speed
    task_fast: str = ""  # optional same-provider model for the first turn of a short task
    route: str = ""  # "auto": small, medium and strong tiers (constants.ROUTE_MODELS); "" = off
    route_max: str = "strong"  # the highest tier routing may use
    route_small: str = ""  # vendor:model that replaces a tier's default
    route_medium: str = ""
    route_strong: str = ""

    def standing(self):
        """Your standing instructions (instructions.Standing), read now."""
        from . import instructions

        return instructions.load(str(self.instructions or ""), self.instructions_file or None)

    def speed_settings(self) -> "Speed":
        """What the speed setting sets (balanced for an unknown value)."""
        return SPEED_TABLE.get(str(self.speed or "").strip().lower(), SPEED_TABLE["balanced"])

    def speed_model(self, vendor: str) -> str:
        """The brain (and screen reader) for `vendor` at this speed."""
        return self.speed_settings().models.get(vendor) or VENDORS[vendor].default_model

    def screen_fast_spec(self) -> str:
        """The small model for routine screen steps: set by hand, else the
        speed's (fast only, and only when it is smaller than the screen model)."""
        if self.screen_fast or "screen_fast" in self.hand_set:
            return self.screen_fast
        if not self.speed_settings().screen_fast:
            return ""
        try:
            vendor, model = split_spec(self.screen_spec())
        except ConfigError:
            return ""
        fast = constants.SCREEN_FAST_MODELS.get(vendor, "")
        return f"{vendor}:{fast}" if fast and fast != model else ""

    def with_speed(self, speed: str) -> "Config":
        """A copy at another speed; what was set by hand stays."""
        if speed not in SPEED_TABLE:
            raise ConfigError(f"speed must be one of {', '.join(SPEEDS)}")
        out = replace(self, speed=speed)
        if "reasoning" not in self.hand_set:
            out.reasoning = SPEED_TABLE[speed].reasoning
        return out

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
        if vendor == "compatible" and not url:
            raise ConfigError("Set FLITLI_COMPATIBLE_BASE_URL to your chat API root (including /v1 if needed).")
        return check_url(vendor, url) if url else ""

    def model_spec(self) -> str:
        """The configured provider, or the first vendor with a key."""
        if self.provider:
            return self.provider
        for name in BRAIN_ORDER:
            if self.api_key(name):
                return f"{name}:{self.speed_model(name)}"
        raise ConfigError(
            "no model chosen: pass --provider (for example gemini:gemini-3.5-flash or ollama:qwen3), "
            "or set a key such as SARVAM_API_KEY, ANTHROPIC_API_KEY or GEMINI_API_KEY"
        )

    def model_candidates(self, task: str = "") -> list[str]:
        """Ordered `vendor:model` candidates from BRAIN_ORDER when no provider was set.

        When the user explicitly chose `--provider` / `FLITLI_PROVIDER` / config
        `provider` / `constants.BRAIN`, never silently fall back to a different vendor."""
        if self.task_fast:
            fast = self.task_fast_spec()
            if is_short_task(task) and self.reasoning in ("off", "low"):
                return list(dict.fromkeys([fast, self.model_spec()]))
        if self.provider:
            return [self.provider]
        specs: list[str] = []
        short = bool(task and is_short_task(task))
        for name in BRAIN_ORDER:
            if not self.api_key(name):
                continue
            v = VENDORS[name]
            model = self.speed_model(name)
            if short and v.fast_model and v.fast_model != model:
                specs.append(f"{name}:{v.fast_model}")
            if model:
                specs.append(f"{name}:{model}")
        if not specs:
            return [self.model_spec()]
        return specs

    def task_fast_spec(self) -> str:
        """Validate the optional task model against the explicitly chosen provider."""
        if not self.task_fast:
            return ""
        if not self.provider:
            raise ConfigError("task_fast requires an explicit provider")
        vendor, model = split_spec(self.task_fast)
        main_vendor, main_model = split_spec(self.provider)
        if not model or vendor != main_vendor:
            raise ConfigError("task_fast must be vendor:model using the same provider as provider")
        default_model = self.vendor(main_vendor).default_model
        if model == (main_model or default_model):
            return self.provider
        return f"{vendor}:{model}"

    def route_plan(self) -> list[tuple[str, str, str]]:
        """(tier, vendor:model, why it is not used or "") for the three tiers.
        Defaults come from the vendor of the chosen model; another vendor is
        used only when its key is set."""
        try:
            anchor = self.model_spec()
        except ConfigError:
            if not self.route_small:
                raise
            anchor = self.route_small
        home, model = split_spec(anchor)
        anchor = f"{home}:{model or self.vendor(home).default_model}"
        plan = []
        for rank, tier in enumerate(constants.TIERS):
            default = constants.ROUTE_MODELS.get(home, {}).get(tier)
            spec = getattr(self, f"route_{tier}") or (f"{home}:{default}" if default else anchor)
            vendor, model = split_spec(spec)
            spec = f"{vendor}:{model or self.vendor(vendor).default_model}"
            why = ""
            if rank > constants.TIERS.index(self.route_max):
                why = f"above route_max = {self.route_max}"
            elif vendor != home and not self._has_key(vendor):
                why = f"no key for {vendor}"
            plan.append((tier, spec, why))
        return plan

    def route_specs(self) -> list[tuple[str, str]]:
        """The (tier, vendor:model) steps routing may use, smallest first."""
        steps: dict[str, str] = {}  # spec -> the lowest tier that names it
        for tier, spec, why in self.route_plan():
            if not why:
                steps.setdefault(spec, tier)
        if not steps:  # no usable small model: the chosen one alone
            steps[self.model_spec()] = "small"
        return [(tier, spec) for spec, tier in steps.items()]

    def _has_key(self, vendor: str) -> bool:
        if not self.vendor(vendor).needs_key or self.api_key(vendor):
            return True
        if vendor == "bedrock":
            from .llm import aws

            return aws.find_credentials() is not None
        return False

    def screen_spec(self) -> str:
        """The model that looks at the screen: configured, else Claude or
        Gemini when its key is set, else the main model if its API can take
        images. Sarvam's chat models read text only."""
        if self.screen:
            return self.screen
        for name in SCREEN_ORDER:
            if self.api_key(name):
                return f"{name}:{self.speed_model(name)}"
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

    def session_layer(self) -> str:
        """The voice layer that keeps a session open for stay_connected:
        gemini-live or openai-live (Sarvam has no live session)."""
        layer = self.voice()
        if layer == "sarvam":
            if self.voice_layer or not (self.api_key("gemini") or self.api_key("openai")):
                raise ConfigError("stay_connected needs the gemini-live or openai-live voice layer "
                                  "(set GEMINI_API_KEY or OPENAI_API_KEY, or pass --voice-layer)")
            layer = "gemini-live" if self.api_key("gemini") else "openai-live"
        if not self.api_key("gemini" if layer == "gemini-live" else "openai"):
            raise ConfigError(f"stay_connected with {layer} needs " + ("GEMINI_API_KEY" if layer == "gemini-live" else "OPENAI_API_KEY"))
        return layer


FIELDS = (
    "provider", "task_fast", "route", "route_max", "route_small", "route_medium", "route_strong", "stt", "screen", "screen_fast", "screen_guard", "screen_guard_model",
    "private_apps", "screen_debug", "screenshot_format", "barge_in", "stay_connected", "session_idle_s", "lanes", "talker", "talker_voice", "speed", "prompt_cache", "keep_warm", "early_open", "fast_mode",
    "show_in_recordings", "always_listen", "camera", "drag_pause_ms", "pause_ms", "instructions", "instructions_file", "status_pill", "audit_log", "voice_layer", "language", "data_dir", "max_turns", "reasoning", "translate",
)

REASONING_LEVELS = ("off", "low", "medium", "high", "default")


@dataclass(frozen=True)
class Speed:
    """What one speed setting sets (#130). Settings given by hand win."""

    name: str
    models: dict  # vendor -> brain and screen model (constants.SPEED_MODELS); others keep their default
    reasoning: str  # how much every model thinks first
    screen_fast: bool  # routine screen steps go to a small model (constants.SCREEN_FAST_MODELS)
    settle_s: float  # wait after a screen step before the next look
    quiet_s: float  # the screen counts as settled after this long without change
    flight: float  # the pointer's flight time, times the usual


SPEEDS = ("fast", "balanced", "smart")
SPEED_TABLE = {
    "fast": Speed("fast", constants.SPEED_MODELS.get("fast", {}), "off", True, 0.4, 0.2, 0.6),
    "balanced": Speed("balanced", constants.SPEED_MODELS.get("balanced", {}), "off", False, 0.7, 0.35, 1.0),
    "smart": Speed("smart", constants.SPEED_MODELS.get("smart", {}), "medium", False, 0.9, 0.5, 1.0),
}  # how much a model thinks: llm/base.py
_REASONING_ALIASES = {"none": "off", "no": "off", "false": "off", "0": "off", "disabled": "off",
                      "on": "default", "auto": "default", "provider": "default"}
_NO_TRANSLATION = ("no", "none", "off", "false", "0", "english")
TRANSLATE_VENDORS = ("gemini", "openai", "sarvam")  # who may translate replies (--translate vendor:model)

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


def _check_route(cfg: Config) -> None:
    cfg.route = str(cfg.route or "").strip().lower()
    if cfg.route in ("off", "no", "none", "false", "0"):
        cfg.route = ""
    if cfg.route not in ("", "auto"):
        raise ConfigError("route must be auto or off")
    cfg.route_max = str(cfg.route_max or "strong").strip().lower()
    if cfg.route_max not in constants.TIERS:
        raise ConfigError(f"route_max must be one of {', '.join(constants.TIERS)}")
    for tier in constants.TIERS:
        spec = str(getattr(cfg, f"route_{tier}") or "").strip()
        setattr(cfg, f"route_{tier}", spec)
        if spec:
            vendor, model = split_spec(spec)
            if not (model or cfg.vendor(vendor).default_model):
                raise ConfigError(f"route_{tier} must be vendor:model")


def load(path: str | Path | None = None, **overrides) -> Config:
    """Defaults, then the config file, then FLITLI_<FIELD> variables, then
    `overrides` (command-line flags; None means not given)."""
    cfg = Config()
    hand: set[str] = set()  # settings given by hand win over the speed setting
    file = Path(path or os.environ.get("FLITLI_CONFIG") or DEFAULT_PATH).expanduser()
    if file.is_file():
        try:
            data = tomllib.loads(file.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError) as exc:
            raise ConfigError(f"cannot read {file}: {exc}") from None
        for key in FIELDS:
            if key in data:
                setattr(cfg, key, data[key])
                hand.add(key)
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
            hand.add(key)
    for key, value in overrides.items():
        if value is not None:
            setattr(cfg, key, value)
            hand.add(key)
    cfg.hand_set = frozenset(hand)
    cfg.task_fast = str(cfg.task_fast or "").strip()
    cfg.task_fast_spec()
    _check_route(cfg)
    cfg.talker = str(cfg.talker or "").strip().lower()
    if cfg.talker in ("auto", "default"):
        cfg.talker = ""
    if cfg.talker and cfg.talker not in constants.TALKERS:
        raise ConfigError(f"talker must be one of {', '.join(constants.TALKERS)} (or empty to pick by language)")
    cfg.speed = str(cfg.speed or "balanced").strip().lower()
    if cfg.speed not in SPEED_TABLE:
        raise ConfigError(f"speed must be one of {', '.join(SPEEDS)}")
    if "reasoning" not in hand:
        cfg.reasoning = SPEED_TABLE[cfg.speed].reasoning
    if isinstance(cfg.prompt_cache, str):
        low = cfg.prompt_cache.strip().lower()
        if low not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
            raise ConfigError("prompt_cache must be true or false")
        cfg.prompt_cache = low in {"1", "true", "yes", "on"}
    else:
        cfg.prompt_cache = bool(cfg.prompt_cache)
    if isinstance(cfg.fast_mode, str):
        low = cfg.fast_mode.strip().lower()
        if low not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
            raise ConfigError("fast_mode must be true or false")
        cfg.fast_mode = low in {"1", "true", "yes", "on"}
    else:
        cfg.fast_mode = bool(cfg.fast_mode)
    if isinstance(cfg.early_open, str):
        low = cfg.early_open.strip().lower()
        if low not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
            raise ConfigError("early_open must be true or false")
        cfg.early_open = low in {"1", "true", "yes", "on"}
    else:
        cfg.early_open = bool(cfg.early_open)
    if isinstance(cfg.keep_warm, str):
        low = cfg.keep_warm.strip().lower()
        if low not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
            raise ConfigError("keep_warm must be true or false")
        cfg.keep_warm = low in {"1", "true", "yes", "on"}
    else:
        cfg.keep_warm = bool(cfg.keep_warm)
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
    if isinstance(cfg.barge_in, str):
        low = cfg.barge_in.strip().lower()
        if low not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
            raise ConfigError("barge_in must be true or false")
        cfg.barge_in = low in {"1", "true", "yes", "on"}
    else:
        cfg.barge_in = bool(cfg.barge_in)
    if isinstance(cfg.stay_connected, str):
        low = cfg.stay_connected.strip().lower()
        if low not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
            raise ConfigError("stay_connected must be true or false")
        cfg.stay_connected = low in {"1", "true", "yes", "on"}
    else:
        cfg.stay_connected = bool(cfg.stay_connected)
    if isinstance(cfg.lanes, str):
        low = cfg.lanes.strip().lower()
        if low not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
            raise ConfigError("lanes must be true or false")
        cfg.lanes = low in {"1", "true", "yes", "on"}
    else:
        cfg.lanes = bool(cfg.lanes)
    try:
        cfg.session_idle_s = float(cfg.session_idle_s)
    except (TypeError, ValueError):
        raise ConfigError("session_idle_s must be a number of seconds") from None
    if not 5 <= cfg.session_idle_s <= 3600:
        raise ConfigError("session_idle_s must be between 5 and 3600 seconds")
    level = str(cfg.reasoning or "off").strip().lower()
    cfg.reasoning = _REASONING_ALIASES.get(level, level)
    if cfg.reasoning not in REASONING_LEVELS:
        raise ConfigError(f"reasoning must be one of {', '.join(REASONING_LEVELS)}")
    cfg.translate = str(cfg.translate or "").strip()
    if cfg.translate.lower() in _NO_TRANSLATION:
        cfg.translate = "no"
        cfg.language = "en"  # no translation: you speak English, the model answers in English
    elif cfg.translate.lower() in ("default", "auto"):
        cfg.translate = ""
    elif cfg.translate:
        vendor, model = split_spec(cfg.translate)
        if vendor not in TRANSLATE_VENDORS:  # reported now, not mid-task
            raise ConfigError(f"translate can use {', '.join(TRANSLATE_VENDORS)} (vendor:model, "
                              "e.g. gemini:gemini-3.5-flash), or no for English only")
        cfg.translate = f"{vendor}:{model}" if model else vendor
    fmt = str(cfg.screenshot_format or "jpeg").strip().lower()
    fmt = "jpeg" if fmt == "jpg" else fmt
    if fmt not in SCREENSHOT_FORMATS:
        raise ConfigError("screenshot_format must be jpeg or png")
    cfg.screenshot_format = fmt
    if isinstance(cfg.audit_log, str):
        low = cfg.audit_log.strip().lower()
        if low not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
            raise ConfigError("audit_log must be true or false")
        cfg.audit_log = low in {"1", "true", "yes", "on"}
    else:
        cfg.audit_log = bool(cfg.audit_log)
    if isinstance(cfg.status_pill, str):
        low = cfg.status_pill.strip().lower()
        if low not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
            raise ConfigError("status_pill must be true or false")
        cfg.status_pill = low in {"1", "true", "yes", "on"}
    else:
        cfg.status_pill = bool(cfg.status_pill)
    if isinstance(cfg.talker_voice, str):
        low = cfg.talker_voice.strip().lower()
        if low not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
            raise ConfigError("talker_voice must be true or false")
        cfg.talker_voice = low in {"1", "true", "yes", "on"}
    else:
        cfg.talker_voice = bool(cfg.talker_voice)
    if isinstance(cfg.always_listen, str):
        low = cfg.always_listen.strip().lower()
        if low not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
            raise ConfigError("always_listen must be true or false")
        cfg.always_listen = low in {"1", "true", "yes", "on"}
    else:
        cfg.always_listen = bool(cfg.always_listen)
    if isinstance(cfg.camera, str):
        low = cfg.camera.strip().lower()
        if low not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
            raise ConfigError("camera must be true or false")
        cfg.camera = low in {"1", "true", "yes", "on"}
    else:
        cfg.camera = bool(cfg.camera)
    if isinstance(cfg.show_in_recordings, str):
        cfg.show_in_recordings = cfg.show_in_recordings.strip().lower() in {"1", "true", "yes", "on"}
    else:
        cfg.show_in_recordings = bool(cfg.show_in_recordings)
    try:
        cfg.drag_pause_ms = int(cfg.drag_pause_ms)
    except (TypeError, ValueError):
        raise ConfigError("drag_pause_ms must be a whole number of milliseconds") from None
    if not 0 <= cfg.drag_pause_ms <= 500:
        raise ConfigError("drag_pause_ms must be between 0 and 500")
    try:
        cfg.pause_ms = int(cfg.pause_ms or 0)
    except (TypeError, ValueError):
        raise ConfigError("pause_ms must be a whole number of milliseconds (0 for the default)") from None
    if cfg.pause_ms and not 300 <= cfg.pause_ms <= 5000:
        raise ConfigError("pause_ms must be 0 (the default) or between 300 and 5000")
    try:
        cfg.max_turns = int(cfg.max_turns)
    except (TypeError, ValueError):
        raise ConfigError("max_turns must be a whole number") from None
    if cfg.max_turns < 1:
        raise ConfigError("max_turns must be at least 1")
    return cfg
