"""Small helpers for 16-bit mono PCM audio: WAV in and out, resampling."""

from __future__ import annotations

import array
import io
import wave

RATE = 16000  # what speech-to-text services expect


def to_wav(pcm: bytes, rate: int = RATE) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return out.getvalue()


def read_wav(path: str | bytes) -> tuple[bytes, int]:
    """(mono 16-bit PCM, sample rate) of a WAV file, or of WAV bytes; stereo is mixed down."""
    with wave.open(io.BytesIO(path) if isinstance(path, bytes) else path, "rb") as w:
        if w.getsampwidth() != 2:
            raise ValueError("only 16-bit WAV files are supported")
        channels, rate = w.getnchannels(), w.getframerate()
        frames = w.readframes(w.getnframes())
    if channels == 1:
        return frames, rate
    samples = array.array("h", frames)
    mono = array.array("h", (sum(samples[i : i + channels]) // channels for i in range(0, len(samples), channels)))
    return mono.tobytes(), rate


def resample(pcm: bytes, src: int, dst: int = RATE) -> bytes:
    """Linear-interpolation resampling; good enough for speech."""
    if src == dst or not pcm:
        return pcm
    s = array.array("h", pcm)
    n = max(1, int(len(s) * dst / src))
    out = array.array("h", [0] * n)
    step = (len(s) - 1) / max(1, n - 1)
    for i in range(n):
        pos = i * step
        j = int(pos)
        frac = pos - j
        nxt = s[j + 1] if j + 1 < len(s) else s[j]
        out[i] = int(s[j] + (nxt - s[j]) * frac)
    return out.tobytes()


def seconds(pcm: bytes, rate: int = RATE) -> float:
    return len(pcm) / (2 * rate) if rate else 0.0
