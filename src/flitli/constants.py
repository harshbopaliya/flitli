"""Which models Flitli uses. Change them here, or without touching code:

    what                    here                    in .env (wins over this file)
    ----------------------  ----------------------  -----------------------------
    the brain               BRAIN, BRAIN_MODELS     FLITLI_PROVIDER
    the screen reader       SCREEN                  FLITLI_SCREEN
    who hears and speaks    VOICE_LAYER             FLITLI_VOICE_LAYER
    speech to text          SARVAM_STT_MODEL        FLITLI_STT
    speech into English     SARVAM_STT_MODE         FLITLI_SARVAM_MODE
    spoken replies          SARVAM_TTS_MODEL        FLITLI_SARVAM_TTS_MODEL
    translated replies      SARVAM_TRANSLATE_MODEL  FLITLI_TRANSLATE (gemini, openai or sarvam:model; no)
    thinking first          off (in config.py)      FLITLI_REASONING
    fast, balanced, smart   SPEED, SPEED_MODELS     FLITLI_SPEED

A model is written "vendor:model", for example "anthropic:claude-haiku-5-5".
API keys never go in this file: put them in `.env` (copy `.env.example`).
`flitli models` lists the models your keys can use, `flitli doctor` shows
what Flitli picked."""

from __future__ import annotations

# ------------------------------------------------------------------ the brain
# It understands the task and decides every step.
#
#   vendor      key in .env          example
#   anthropic   ANTHROPIC_API_KEY    "anthropic:claude-haiku-5-5"   (CLAUDE_API_KEY works too)
#   gemini      GEMINI_API_KEY       "gemini:gemini-3.5-flash"      (GOOGLE_API_KEY works too)
#   sarvam      SARVAM_API_KEY       "sarvam:sarvam-105b"
#   openai      OPENAI_API_KEY       "openai:<model>"
#   mistral     MISTRAL_API_KEY      "mistral:mistral-large-latest"
#   ollama      no key               "ollama:qwen3"                 (runs on your computer)
#
# All vendors and their key names: VENDORS in config.py.

# One fixed brain for everyone who runs this copy. "" = choose by BRAIN_ORDER.
BRAIN = ""

# With no fixed brain: the first vendor here whose key is set. Sarvam is last on
# purpose: with a Sarvam key Flitli always uses it for the voice, and leaves the
# thinking to Claude or Gemini when one of those keys is there too.
BRAIN_ORDER = ("anthropic", "gemini", "sarvam")

# The model used when only the vendor is known. Claude Haiku is the default
# Claude: it answers several times faster than Sonnet (2.3 s vs 9.2 s to the
# first word in a test from India). Pass --provider anthropic:claude-sonnet-5-5
# for harder tasks.
BRAIN_MODELS = {
    "anthropic": "claude-haiku-5-5",
    "gemini": "gemini-3.5-flash",
    "sarvam": "sarvam-105b",
    "ollama": "qwen3",
}

# ------------------------------------------------------------------ the speed
# One setting for how fast or how careful Flitli is (#130): fast, balanced or
# smart (FLITLI_SPEED, --speed). The table in config.py (SPEED_TABLE) says what
# each one sets; these are the models it picks per vendor. A vendor missing
# here keeps its usual model. Anything you set by hand (--provider, --screen,
# --reasoning, screen_fast) wins over the speed setting.
SPEED = "balanced"
SPEED_MODELS = {  # the brain and the screen reader at each speed
    "fast": {},
    "balanced": {},
    "smart": {"anthropic": "claude-sonnet-5-5"},
}
# The small model routine screen steps go to at speed "fast", by the screen reader's vendor.
SCREEN_FAST_MODELS = {"anthropic": "claude-haiku-5-5", "gemini": "gemini-2.5-flash"}

# ------------------------------------------------------------ the model tiers
# Opt-in (route = "auto", FLITLI_ROUTE, --route): everyday tasks start on the
# small model, clearly multi-step or code-writing ones on the medium, and only
# a model seen to be failing hands the task one tier up, never past route_max.
# Override one tier with route_small, route_medium or route_strong (vendor:model).
TIERS = ("small", "medium", "strong")
ROUTE_MODELS = {  # by the provider's vendor; a vendor missing here has only its own model
    "openai": {"small": "gpt-6-luna", "medium": "gpt-6.1-terra", "strong": "gpt-6.3-astra"},
    "anthropic": {"small": "claude-haiku-5-5", "medium": "claude-sonnet-5-6", "strong": "claude-opus-5-6"},
}

# ----------------------------------------------------------- the screen reader
# Clicks and types in apps that have no command line. It must be a model that
# can see pictures, so Sarvam's chat models can't do it. "" = by SCREEN_ORDER.
SCREEN = ""
SCREEN_ORDER = ("anthropic", "gemini")

# ------------------------------------------------------------------- the voice
# Who hears you and speaks the replies: one of VOICE_LAYERS.
# "" = sarvam if SARVAM_API_KEY is set, else Gemini Live, else OpenAI live.
VOICE_LAYER = ""
VOICE_LAYERS = ("sarvam", "gemini-live", "openai-live")

# Sarvam, speech to text. The mode decides what the brain receives:
#   translate   English text, whatever language you speak (the default)
#   transcribe  your own words in your own script
#   codemix     mixed speech such as Hinglish, English words in English letters
#   translit    your own words in English letters
#   verbatim    every word exactly, with "um" and repeats
# In every mode the reply comes back in the language you spoke.
SARVAM_STT_MODEL = "saaras:v4"
SARVAM_STT_MODES = ("transcribe", "codemix", "translit", "verbatim", "translate")
SARVAM_STT_MODE = "translate"

# Sarvam, text to speech.
SARVAM_TTS_MODEL = "bulbul:v3"

# Gemini Live and OpenAI live, when one of them is the voice.
GEMINI_LIVE_STT_MODEL = "gemini-transcribe-live-1"
GEMINI_LIVE_TTS_MODEL = "gemini-4-live"
OPENAI_LIVE_STT_MODEL = "gpt-4o-transcribe"
OPENAI_LIVE_TTS_MODEL = "gpt-realtime"
OPENAI_STT_MODEL = "gpt-4o-mini-transcribe"  # used without a voice layer key

# ------------------------------------------------------------------ the talker
# Who talks with you in flitli live (lanes, #125), per language (#126):
#   gemini-live   Gemini Live hears and answers directly (fastest)
#   openai-live   OpenAI Realtime, the same way
#   sarvam        Sarvam's streaming speech-to-text, a small fast model as the
#                 talker, and Sarvam Bulbul speaking: all 22 languages
# Checked on 19 December 2026 against each provider's documented languages:
#   Gemini Live (firebase.google.com/docs/ai-logic/live-api/limits-and-specs):
#     every audio model: Hindi, Bengali, Marathi, Tamil, Telugu, English (India);
#     3.x audio models also: Gujarati, Kannada, Malayalam, Punjabi, Urdu, Odia,
#     Nepali, Konkani, Maithili, Sindhi. Assamese is not listed.
#   OpenAI Realtime (developers.openai.com speech-to-text guide): names no
#     Indian language, so none goes to it first; it is a fallback.
#   Sarvam saaras:v4 (docs.sarvam.ai streaming speech-to-text): all 22.
# Tamil and Urdu go to Sarvam although Gemini lists them: #50 found Gemini
# Live's transcription of both weak. --talker (or talker = "...") overrides it.
TALKERS = ("gemini-live", "openai-live", "sarvam")
TALKER_BY_LANGUAGE = {
    "en": "gemini-live", "hi": "gemini-live", "bn": "gemini-live", "mr": "gemini-live", "te": "gemini-live",
    "gu": "gemini-live", "kn": "gemini-live", "ml": "gemini-live", "pa": "gemini-live", "or": "gemini-live",
    "ne": "gemini-live", "kok": "gemini-live", "mai": "gemini-live", "sd": "gemini-live",
    "ta": "sarvam", "ur": "sarvam", "as": "sarvam", "brx": "sarvam", "doi": "sarvam", "ks": "sarvam",
    "mni": "sarvam", "sa": "sarvam", "sat": "sarvam",
}
SARVAM_STREAM_URL = "wss://api.sarvam.ai/speech-to-text/ws"  # Sarvam streaming speech-to-text

# The session that stays open for a whole task (stay_connected): it hears
# each thing you say mid-task and answers "what are you doing now?".
GEMINI_LIVE_SESSION_MODEL = "gemini-4-live"
OPENAI_REALTIME_SESSION_MODEL = "gpt-realtime"

# ---------------------------------------------------------- translated replies
# The brain writes most languages itself. For the languages it writes poorly it
# replies in English and a translator turns that into the person's language
# (voice/translate.py): Sarvam by default, or any model with --translate.
SARVAM_TRANSLATE_MODEL = "sarvam-translate:v1"
# The model a bare vendor name means in --translate (gemini, openai or sarvam).
TRANSLATE_MODELS = {
    "gemini": "gemini-3.5-flash",
    "openai": "gpt-6-luna",
    "sarvam": SARVAM_TRANSLATE_MODEL,
}
# Bodo, Dogri, Konkani, Kashmiri, Maithili, Manipuri, Sanskrit, Santali, Sindhi.
# Add a code from languages.py (for example "or" for Odia) to translate it too.
TRANSLATE_REPLIES = frozenset({"brx", "doi", "kok", "ks", "mai", "mni", "sa", "sat", "sd"})
