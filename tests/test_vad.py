"""Speech found against the room's own noise (#116). Offline: every clip is
made here from seeded random numbers, and time is counted in audio samples,
so the results are the same on every computer."""

from __future__ import annotations

import array
import math
import random

from flitli.voice import mic, vad

RATE = 16000
BLOCK = RATE // 20  # the microphone delivers 50 ms blocks


# ------------------------------------------------------------ synthetic sounds
def amp(db: float) -> float:
    """Sample RMS for a loudness in dB below full scale."""
    return 32768 * 10 ** (db / 20)


def silence(seconds: float) -> list[float]:
    return [0.0] * int(RATE * seconds)


def room(seconds: float, db: float, seed: int) -> list[float]:
    """A quiet room: soft broadband hiss."""
    rng, a = random.Random(seed), amp(db)
    return [rng.gauss(0, a) for _ in range(int(RATE * seconds))]


def fan(seconds: float, db: float, seed: int) -> list[float]:
    """A ceiling fan: mains hum with harmonics, a soft blade beat and broadband air noise."""
    rng, a = random.Random(seed), amp(db)
    out = []
    for i in range(int(RATE * seconds)):
        t = i / RATE
        hum = math.sin(2 * math.pi * 50 * t) + 0.5 * math.sin(2 * math.pi * 100 * t) + 0.3 * math.sin(2 * math.pi * 150 * t)
        beat = 1 + 0.03 * math.sin(2 * math.pi * 12 * t)
        out.append(a * beat * (0.6 * hum + 0.8 * rng.gauss(0, 1)))
    return out


def street(seconds: float, db: float, seed: int, honks: tuple[float, ...] = ()) -> list[float]:
    """Traffic: low rumble that swells and fades, with short horn blasts (40 ms) at `honks`."""
    rng, a = random.Random(seed), amp(db)
    out, low = [], 0.0
    for i in range(int(RATE * seconds)):
        t = i / RATE
        low = 0.97 * low + 0.03 * rng.gauss(0, 1)  # rumble: mostly low frequencies
        swell = 10 ** (3 * math.sin(2 * math.pi * 0.25 * t + seed) / 20)  # +-3 dB over seconds
        x = a * swell * (4 * low + 0.3 * rng.gauss(0, 1))
        if any(h <= t < h + 0.04 for h in honks):
            x += amp(db + 18) * math.copysign(1, math.sin(2 * math.pi * 420 * t))
        out.append(x)
    return out


def speech(seconds: float, db: float, seed: int) -> list[float]:
    """Speech-like sound: voiced syllables (a pitch with harmonics, 200 ms on,
    80 ms off) that rise and fall in loudness. `db` is the loudest part. The
    last syllable ends 80 ms before `seconds` (see said)."""
    rng, a = random.Random(seed), amp(db) * math.sqrt(2) / 1.4
    out, phase = [], 0.0
    for i in range(int(RATE * seconds)):
        t = i / RATE
        pos = t % 0.28  # 200 ms syllable, 80 ms gap between syllables
        n = int(t / 0.28)
        if pos < 0.2:
            env = min(1.0, pos / 0.025, (0.2 - pos) / 0.04) * (0.5 + 0.5 * random.Random(seed * 1000 + n).random())
        else:
            env = 0.0
        phase += 2 * math.pi * (130 + 25 * math.sin(2 * math.pi * 3 * t)) / RATE
        voiced = math.sin(phase) + 0.6 * math.sin(2 * phase) + 0.4 * math.sin(3 * phase) + 0.2 * math.sin(5 * phase)
        out.append(a * env * (voiced / 1.3 + 0.05 * rng.gauss(0, 1)))
    return out


def said(at: float, seconds: float) -> tuple[float, float]:
    """When speech(seconds) placed at `at` starts and when its last syllable ends."""
    return at, at + seconds - 0.08


def mix(*parts: tuple[float, list[float]]) -> list[float]:
    """Place each sound at its start time (seconds) and add them up."""
    end = max(int(RATE * at) + len(x) for at, x in parts)
    out = [0.0] * end
    for at, x in parts:
        start = int(RATE * at)
        for i, v in enumerate(x):
            out[start + i] += v
    return out


def pcm(samples: list[float]) -> bytes:
    return array.array("h", (max(-32768, min(32767, round(v))) for v in samples)).tobytes()


# ------------------------------------------------------------ one recording, like mic.Recorder
def record(audio: bytes, silence_s: float = 1.0, wait_s: float = 8.0, max_s: float = 29.5):
    """Feed `audio` in 50 ms blocks, as the microphone does, and stop the way
    Recorder.finished does, but on audio time. Returns (why, recording start
    in seconds, stop time in seconds, events with their times)."""
    rec = mic.Vad(early_s=0.35)
    events = []
    for i in range(0, len(audio), BLOCK * 2):
        event = rec.feed(audio[i : i + BLOCK * 2])
        t = min(len(audio), i + BLOCK * 2) / 2 / RATE
        if event:
            events.append((event, t))
        if t > max_s:
            return "long", rec.gate.start_byte / 2 / RATE, t, events
        if rec.started and rec.quiet_s > silence_s:
            return "pause", rec.gate.start_byte / 2 / RATE, t, events
        if not rec.started and t > wait_s:
            return "silent", None, t, events
    return "", rec.gate.start_byte / 2 / RATE if rec.started else None, len(audio) / 2 / RATE, events


def assert_recorded(audio: bytes, when: tuple[float, float]) -> None:
    said_at, said_until = when
    why, start, stop, events = record(audio)
    assert why == "pause"
    assert events[0][0] == "start"
    # it starts within about 90 ms of speech, and keeps the audio from just before it
    assert said_at <= events[0][1] <= said_at + 0.2
    assert said_at - 0.1 <= start <= said_at + 0.005
    # it ends one second (the silence wait) after the last word, not earlier, not much later
    assert said_until + 0.95 <= stop <= said_until + 1.15


# ------------------------------------------------------------ the tests
def test_the_fixed_loudness_level_is_gone():
    assert not hasattr(mic, "LOUD")


def test_quiet_speech_in_a_quiet_room():
    voice = speech(1.4, -46, seed=1)
    assert mic.level(pcm(voice)) < 0.12  # the old fixed level never heard this
    audio = pcm(mix((0, room(4.5, -72, seed=2)), (1.0, voice)))
    assert_recorded(audio, said(1.0, 1.4))


def test_speech_over_a_ceiling_fan():
    audio = pcm(mix((0, fan(6.0, -42, seed=3)), (2.0, speech(1.4, -26, seed=4))))
    assert_recorded(audio, said(2.0, 1.4))


def test_speech_in_street_noise_with_horns():
    noise = street(6.0, -44, seed=5, honks=(0.6, 1.3, 4.6))
    audio = pcm(mix((0, noise), (2.0, speech(1.4, -24, seed=6))))
    assert_recorded(audio, said(2.0, 1.4))


def test_noise_alone_never_starts_a_recording():
    for noise in (fan(9.0, -30, seed=7), street(9.0, -38, seed=8, honks=(1.0, 2.5, 4.0, 7.2)),
                  room(9.0, -70, seed=9)):
        why, start, _stop, events = record(pcm(noise))
        assert (why, start, events) == ("silent", None, [])


def test_a_fan_that_switches_on_does_not_keep_the_recording_open():
    # the fan starts as the person stops talking, much louder than the room was
    audio = pcm(mix((0, room(14.0, -72, seed=10)), (1.0, speech(1.4, -30, seed=11)), (2.32, fan(11.68, -38, seed=12))))
    why, _start, stop, _events = record(audio)
    assert why == "pause"
    assert stop < 2.32 + 2.5  # learned as background in about a second, then the usual one-second wait
    gate = vad.SpeechGate(RATE)
    gate.feed(audio)
    assert gate.floor_db > -45  # the fan is now the room's noise


def test_early_looks_still_come_at_short_pauses_in_noise():
    audio = pcm(mix((0, fan(4.0, -42, seed=13)), (0.5, speech(0.8, -26, seed=14)), (1.8, speech(0.8, -26, seed=15))))
    _why, _start, _stop, events = record(audio)
    names = [e for e, _ in events]
    assert names == ["start", "pause", "pause"]
    assert 1.3 + 0.3 <= events[1][1] <= 1.3 + 0.5  # once the person paused for about 0.35 s


def test_feeding_in_odd_sized_pieces_gives_the_same_answer():
    audio = pcm(mix((0, street(3.0, -44, seed=16, honks=(0.4,))), (1.0, speech(1.0, -26, seed=17))))
    whole = vad.SpeechGate(RATE)
    whole.feed(audio)
    pieces, i, rng = vad.SpeechGate(RATE), 0, random.Random(18)
    while i < len(audio):
        n = rng.randrange(1, 2001)
        pieces.feed(audio[i : i + n])
        i += n
    assert (pieces.started, pieces.start_byte, pieces.quiet_s, pieces.floor_db) == \
        (whole.started, whole.start_byte, whole.quiet_s, whole.floor_db)
    assert whole.start_byte % 2 == 0


def test_whole_clip_checks_measure_the_noise_from_the_clip():
    noisy = pcm(mix((0, fan(2.0, -40, seed=19)), (0.3, speech(1.0, -25, seed=20))))
    assert mic.has_speech(noisy)
    assert 0.6 <= mic.trailing_silence(noisy) <= 0.8
    only_fan = pcm(fan(2.0, -30, seed=21))
    assert not mic.has_speech(only_fan)
    assert mic.trailing_silence(only_fan) == 2.0
    horn = pcm(street(2.0, -44, seed=22, honks=(0.5, 1.2)))  # 40 ms blasts are not speech
    assert not mic.has_speech(horn)
    # a short tail of fan noise, checked against the noise level of the whole recording
    assert not mic.has_speech(pcm(fan(0.5, -40, seed=23)), floor_db=vad.noise_floor(noisy))


def test_noise_floor_of_a_clip():
    assert vad.noise_floor(b"") == vad.QUIET_DB
    assert vad.noise_floor(pcm(silence(0.5))) == vad.QUIET_DB
    assert -44 < vad.noise_floor(pcm(room(1.0, -40, seed=24))) < -39
