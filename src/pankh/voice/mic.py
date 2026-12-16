"""Record one spoken task from the microphone (needs the `voice` extra)."""

from __future__ import annotations

import sys
import threading

from .audio import RATE

MAX_SECONDS = 29.5  # Sarvam's limit per request is 30 s


def record_until_enter(max_seconds: float = MAX_SECONDS) -> bytes:  # pragma: no cover - needs a microphone
    try:
        import sounddevice
    except ImportError:
        raise SystemExit('the microphone needs the voice extra: pip install -e ".[voice]"') from None
    chunks: list[bytes] = []
    finished = threading.Event()

    def on_audio(data, frames, when, status) -> None:
        chunks.append(bytes(data))

    def wait_for_enter() -> None:
        sys.stdin.readline()
        finished.set()

    print(f"Listening... speak, then press Enter (up to {int(max_seconds)} seconds).", flush=True)
    with sounddevice.RawInputStream(samplerate=RATE, channels=1, dtype="int16", callback=on_audio):
        threading.Thread(target=wait_for_enter, daemon=True).start()
        finished.wait(max_seconds)
    return b"".join(chunks)
