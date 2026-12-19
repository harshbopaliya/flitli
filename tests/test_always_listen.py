"""Always listening between tasks (#125, was #8). Offline: the microphone is
made-up sound fed in 50 ms blocks, and time is counted in audio samples."""

from __future__ import annotations

import pytest

from flitli.config import ConfigError, load
from flitli.voice import ear as ear_mod
from flitli.voice.ear import Ear, should_listen
from test_vad import BLOCK, RATE, fan, mix, pcm, room, speech, street


def run(ear: Ear, audio: bytes) -> list[tuple[float, bytes]]:
    """Feed `audio` as the microphone does; (time heard, task) for each task."""
    out = []
    for i in range(0, len(audio), BLOCK * 2):
        task = ear.feed(audio[i : i + BLOCK * 2])
        if task:
            out.append((min(len(audio), i + BLOCK * 2) / 2 / RATE, task))
    return out


def seconds(task: bytes) -> float:
    return len(task) / 2 / RATE


def test_a_spoken_task_is_heard_once_the_person_pauses():
    calls = []
    ear = Ear(silence_s=1.0, on_speech=lambda: calls.append(1))
    audio = pcm(mix((0, room(6, -62, 1)), (2.0, speech(1.5, -20, 2))))
    heard = run(ear, audio)
    assert len(heard) == 1
    at, task = heard[0]
    # the speech ends at about 3.42 s; the task is heard after the 1 s pause
    assert 4.3 <= at <= 4.7
    # it starts just before the speech (the first word kept) and holds all of it
    assert 1.4 <= seconds(task) <= 2.7
    assert calls == [1]  # the model is warmed once, while the person talks
    assert ear.heard == 1 and not ear.hearing


def test_coughs_knocks_and_hm_are_not_tasks():
    calls = []
    ear = Ear(on_speech=lambda: calls.append(1))
    audio = pcm(mix((0, room(8, -62, 3)), (1.0, speech(0.3, -18, 4)), (4.0, speech(0.3, -18, 5))))
    assert run(ear, audio) == []
    assert ear.dropped == 2 and calls == []  # no paid session is opened for a cough


@pytest.mark.parametrize("noise", ["fan", "street"])
def test_room_noise_alone_never_starts_a_task(noise):
    sound = fan(20, -40, 6) if noise == "fan" else street(20, -45, 7, honks=(3.0, 9.0, 15.0))
    ear = Ear()
    assert run(ear, pcm(mix((0, room(20, -62, 8)), (0.5, sound)))) == []
    assert ear.heard == 0


def test_two_tasks_in_a_row_with_a_fan_on():
    ear = Ear()
    audio = pcm(mix((0, fan(12, -42, 9)), (2.0, speech(1.4, -18, 10)), (7.0, speech(1.2, -18, 11))))
    heard = run(ear, audio)
    assert len(heard) == 2
    assert heard[0][0] < 7.0 < heard[1][0]


def test_hours_of_listening_keep_only_a_moment_of_audio():
    ear = Ear()
    quiet = pcm(room(10, -62, 12))
    for _ in range(6):  # a minute of a quiet room
        run(ear, quiet)
    assert len(ear._audio) // 2 <= RATE * (ear_mod.RESET_S + 0.2)
    heard = run(ear, pcm(mix((0, room(4, -62, 13)), (1.0, speech(1.2, -20, 14)))))
    assert len(heard) == 1 and seconds(heard[0][1]) < 3.0  # nothing older than the task is sent


def test_a_long_task_is_cut_at_the_limit():
    ear = Ear(max_s=3.0)
    heard = run(ear, pcm(mix((0, room(6, -62, 15)), (0.5, speech(5.0, -18, 16)))))
    assert heard and seconds(heard[0][1]) <= 3.1


def test_reset_forgets_a_half_heard_task():
    ear = Ear()
    audio = pcm(mix((0, room(3, -62, 17)), (1.0, speech(1.0, -18, 18))))
    run(ear, audio[: int(RATE * 1.6) * 2])  # flitli starts speaking mid-word
    assert ear.hearing
    ear.reset()
    assert not ear.hearing
    assert run(ear, pcm(room(3, -62, 19))) == []


def test_the_microphone_opens_only_while_nothing_runs():
    ok = dict(on=True, busy=False, recording=False, answering=False, typing=False, kind="idle", since_work_s=5.0)
    assert should_listen(**ok)
    assert not should_listen(**{**ok, "on": False})
    assert not should_listen(**{**ok, "busy": True})
    assert not should_listen(**{**ok, "recording": True})  # a click recording owns the microphone
    assert not should_listen(**{**ok, "answering": True})  # a spoken yes/no
    assert not should_listen(**{**ok, "typing": True})
    for kind in ("hearing", "thinking", "acting", "speaking", "asking"):
        assert not should_listen(**{**ok, "kind": kind})
    assert not should_listen(**{**ok, "since_work_s": 0.5})  # flitli's own last words still in the room
    assert should_listen(**{**ok, "kind": "done"})


def test_the_setting_is_off_by_default_and_set_by_file_env_or_flag(monkeypatch, tmp_path):
    assert load().always_listen is False
    assert load(always_listen=True).always_listen is True
    monkeypatch.setenv("FLITLI_ALWAYS_LISTEN", "yes")
    assert load().always_listen is True
    monkeypatch.setenv("FLITLI_ALWAYS_LISTEN", "sometimes")
    with pytest.raises(ConfigError, match="always_listen must be true or false"):
        load()
    monkeypatch.delenv("FLITLI_ALWAYS_LISTEN")
    cfg = tmp_path / "c.toml"
    cfg.write_text("always_listen = true\n", encoding="utf-8")
    assert load(cfg).always_listen is True


def test_live_has_the_always_listen_flag():
    from flitli.cli import build_parser

    args = build_parser().parse_args(["live", "--always-listen"])
    assert args.always_listen is True
    assert build_parser().parse_args(["live"]).always_listen is None
