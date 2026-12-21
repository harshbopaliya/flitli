from main import live_args
from flitli.cli import build_parser


def parse(*args):
    return build_parser().parse_args(live_args(args))


def test_default_live_profile():
    args = parse()
    assert args.provider == "openai:gpt-6-luna"
    assert args.voice_layer == args.talker == "sarvam"
    assert args.speed == "fast" and args.stream_input and not args.controls_only
    assert not args.always_listen and not args.setup


def test_launcher_overrides_and_local_input():
    args = parse("--provider=ollama:qwen3", "--speed", "balanced", "--screen=gemini:vision")
    assert args.provider == "ollama:qwen3" and args.speed == "balanced"
    assert not args.controls_only and args.screen == "gemini:vision"
    assert not parse("--stt", "local:tiny").stream_input
    assert not parse("--no-lanes").stream_input
    assert parse("--language", "gu", "--english-brain").english_brain
