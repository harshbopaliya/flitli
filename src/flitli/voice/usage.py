"""A per-task tally of speech usage, so a task's cost can include listening,
speaking and translating, not only the main model.

One task runs at a time (one microphone, one person), so a module-level tally
is enough. reset() clears it at the start of each task, before the first
speech-to-text call; read() returns it after the task, to fold into the cost.
Early speech-to-text calls (voice.live.early_hear) add to the same tally, so
they count too."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class VoiceUsage:
    stt_seconds: float = 0.0
    tts_chars: int = 0
    translate_chars: int = 0
    stt_vendor: str = ""  # the vendor of the last speech-to-text call, for pricing
    tts_vendor: str = ""
    translate_vendor: str = ""
    # replies translated by a chat model (translate = vendor:model), priced by its tokens
    translate_model: str = ""
    translate_model_chars: int = 0
    translate_input_tokens: int = 0
    translate_output_tokens: int = 0
    # audio sent to each voice session that stayed open (stay_connected), by session
    sessions: dict[int, float] = field(default_factory=dict)
    session_vendor: str = ""
    # Model calls that decide what to say or delegate, separate from the task model.
    talker_calls: list[tuple[str, int, int, int]] = field(default_factory=list)


_usage = VoiceUsage()


def reset() -> None:
    """Clear the tally. Call once at the start of a task, before listening."""
    global _usage
    _usage = VoiceUsage()


def read() -> VoiceUsage:
    """The tally so far."""
    return _usage


def add_talker_call(model) -> None:
    tokens = getattr(model, "usage", None)
    _usage.talker_calls.append((getattr(model, "name", ""), getattr(tokens, "input_tokens", 0),
                                getattr(tokens, "output_tokens", 0), getattr(tokens, "cached_tokens", 0)))


def add_stt_seconds(seconds: float, vendor: str) -> None:
    _usage.stt_seconds += max(0.0, seconds)
    if vendor:
        _usage.stt_vendor = vendor


def add_tts_chars(chars: int, vendor: str) -> None:
    _usage.tts_chars += max(0, chars)
    if vendor:
        _usage.tts_vendor = vendor


def add_translate_chars(chars: int, vendor: str) -> None:
    _usage.translate_chars += max(0, chars)
    if vendor:
        _usage.translate_vendor = vendor


def add_translate_tokens(chars: int, model: str, input_tokens: int, output_tokens: int) -> None:
    """A reply translated by a chat model: counted as translating, priced by the model's tokens."""
    _usage.translate_chars += max(0, chars)
    _usage.translate_model_chars += max(0, chars)
    _usage.translate_input_tokens += max(0, input_tokens)
    _usage.translate_output_tokens += max(0, output_tokens)
    if model:
        _usage.translate_model = model


def add_session_seconds(session: int, seconds: float, vendor: str) -> None:
    """Audio sent to one live voice session (voice/session.py), counted per session."""
    _usage.sessions[session] = _usage.sessions.get(session, 0.0) + max(0.0, seconds)
    if vendor:
        _usage.session_vendor = vendor
