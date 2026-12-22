"""Talking over a spoken reply (#47): the reply stops mid-sentence, flitli's
own voice coming back through the microphone doesn't count, and what the
person said becomes the next task. Offline and deterministic: the sounds
are made from seeded random numbers (see test_vad), and time is counted in
audio samples, never with a clock."""

from __future__ import annotations

import threading

from test_vad import RATE, mix, pcm, room, speech

from flitli.config import load
from flitli.voice import audio, barge, tts, usage
from flitli.voice.vad import noise_floor

CHUNK = RATE * barge.CHUNK_MS // 1000  # samples per playback chunk


def converse(reply: list[float], gain: float, noise: list[float], person: list[float] | None = None,
             at: float = 0.0, after: float = 0.0, lag_ms: int = 60):
    """Play `reply` in chunks while the microphone hears the room, the reply's
    echo (`gain` times what was played, DELAY later) and, from `at` seconds,
    the person. Keeps listening `after` seconds past the end of the reply.
    Returns (BargeIn, samples played, every sample the microphone heard)."""
    now = [0]  # samples of audio time
    DELAY = RATE * lag_ms // 1000  # the echo arrives this long after it is played
    echo = barge.Echo(clock=lambda: now[0] / RATE)
    stop = threading.Event()
    cut = barge.BargeIn(echo=echo, stop=stop, floor_db=noise_floor(pcm(noise[: RATE // 2])))
    total = len(reply) + int(after * RATE)
    sent = [0.0] * (total + DELAY)  # what the speaker played, sample by sample
    heard: list[float] = []
    voice = [0.0] * int(at * RATE) + (person or [])

    def hear(n: int) -> None:
        start = len(heard)
        block = []
        for i in range(start, start + n):
            v = noise[i] if i < len(noise) else 0.0
            v += gain * sent[i - DELAY] if i >= DELAY else 0.0
            v += voice[i] if i < len(voice) else 0.0
            block.append(v)
        heard.extend(block)
        cut.feed(pcm(block))

    def write(chunk: bytes) -> None:  # the speaker plays one chunk while the microphone hears it
        start = now[0]
        for i, v in enumerate(audio_samples(chunk)):
            sent[start + i] = v
        now[0] += len(chunk) // 2
        hear(len(chunk) // 2)

    played = barge.play_chunks(pcm(reply), RATE, write, stop=stop, echo=echo)
    while len(heard) + CHUNK <= total and not cut.finished():  # the reply has ended or was stopped; the microphone goes on
        now[0] += CHUNK
        hear(CHUNK)
    return cut, played, heard


def audio_samples(chunk: bytes) -> list[int]:
    import array

    out = array.array("h")
    out.frombytes(chunk)
    return list(out)


# ------------------------------------------------------------ barge-in
def test_the_reply_stops_within_300_ms_of_the_person_talking():
    # the speakers' sound comes back 10 to 20 dB quieter than it was played; the person is close to the mic
    for seed, gain in ((1, 0.1), (2, 0.3), (3, 0.1), (4, 0.3)):
        reply = speech(3.0, -16, seed=seed)  # flitli's voice, played loud
        person = speech(1.4, -12, seed=seed + 10)
        cut, played, _heard = converse(reply, gain, room(6.0, -66, seed=seed + 20), person, at=1.5, after=1.5)
        assert cut.cut_in, (seed, gain)
        assert played < len(reply)  # stopped mid-reply
        assert played / RATE - 1.5 <= 0.3, (seed, gain, played / RATE)  # within 300 ms of them starting


def test_flitlis_own_voice_never_cuts_in():
    for seed in range(3):
        for gain in (0.1, 0.5, 1.0, 2.0):  # quiet speakers to a speaker louder than the reply itself
            reply = speech(4.0, -14, seed=30 + seed)
            cut, played, _heard = converse(reply, gain, room(5.5, -64, seed=40 + seed), after=1.0)
            assert not cut.cut_in, (seed, gain)
            assert played == len(reply)


def test_a_slow_speaker_and_microphone_do_not_make_the_reply_cut_itself():
    """Laptop buffers bring the echo back 300 to 450 ms late, in the pauses between words too."""
    for lag in (200, 350, 450):
        for seed in range(3):
            reply = speech(1.2, -14, seed=60 + seed) + [0.0] * int(0.25 * RATE) + speech(2.5, -14, seed=70 + seed)
            cut, played, _heard = converse(reply, 0.4, room(6.0, -64, seed=80 + seed), after=1.0, lag_ms=lag)
            assert not cut.cut_in, (lag, seed)
            assert played == len(reply)


def test_an_echo_hidden_at_first_is_still_the_echo():
    """Noise suppression hides the echo of the first second, then lets it through 45 dB below the reply."""
    echo = barge.Echo(clock=lambda: now[0])
    now, cut = [0.0], barge.BargeIn(echo=echo, floor_db=-88.0)
    block = RATE * 40 // 1000
    for i in range(100):
        now[0] = i * 0.04
        echo.played(pcm(speech(0.04, -10, seed=i)), RATE)
        cut.feed(pcm(room(0.04, -88 if i < 30 else -45, seed=200 + i)[:block]))
    assert not cut.cut_in


def test_an_echo_that_slowly_gets_louder_is_still_the_echo():
    parts = [speech(1.0, -26 + 4 * i, seed=90 + i) for i in range(4)]
    cut, _played, _heard = converse([v for p in parts for v in p], 0.5, room(6.0, -64, seed=99), after=1.0, lag_ms=350)
    assert not cut.cut_in


def test_the_person_is_still_heard_over_a_slow_speaker():
    cut, played, _heard = converse(speech(4.0, -16, seed=5), 0.3, room(7.0, -66, seed=7), speech(1.4, -10, seed=6),
                                   at=1.5, after=2.0, lag_ms=350)
    assert cut.cut_in and played / RATE < 2.0


def test_what_they_said_over_the_reply_is_the_next_task():
    reply = speech(4.0, -16, seed=5)
    person = speech(1.4, -12, seed=6)
    cut, played, heard = converse(reply, 0.4, room(6.0, -66, seed=7), person, at=1.0, after=4.0)
    assert cut.cut_in and cut.finished()
    said = cut.audio()
    start = (len(heard) - len(said) // 2) / RATE  # where the recording starts in what the mic heard
    assert 1.0 - 0.1 <= start <= 1.0 + 0.1  # just before they started, nothing of the reply before it
    assert 1.4 + 0.9 <= len(said) / 2 / RATE <= 1.4 + 1.3  # their words and the one-second pause


def test_speech_after_the_reply_has_ended_is_not_held_back_by_the_echo():
    reply = speech(1.0, -16, seed=8)
    person = speech(1.0, -30, seed=9)  # quieter than the reply's echo was
    cut, _played, _heard = converse(reply, 1.0, room(4.0, -66, seed=10), person, at=1.6, after=2.5)
    assert cut.cut_in


def test_no_echo_without_a_reply():
    echo = barge.Echo(clock=lambda: 0.0)
    assert echo.level() is None
    echo.played(pcm(speech(0.3, -60, seed=11)), RATE)  # too quiet to come back
    assert echo.level() is None
    echo.played(pcm(speech(0.3, -20, seed=12)), RATE)
    assert echo.level() is not None and echo.level(now=1.0) is None  # gone 300 ms after it played


# ------------------------------------------------------------ speaking sentence by sentence
def test_sentences_and_what_was_heard():
    assert tts.sentences("Ho gaya. File Desktop par hai!  Aur kuch?") == ["Ho gaya. File Desktop par hai!", "Aur kuch?"]
    assert tts.sentences("मैंने फ़ाइल बना दी। अब उसे खोल रहा हूँ।\nठीक है?") == [
        "मैंने फ़ाइल बना दी।", "अब उसे खोल रहा हूँ।", "ठीक है?"]
    assert tts.sentences("   ") == []
    assert tts.heard_part("one two three four", 1.0) == "one two three four"
    assert tts.heard_part("one two three four", 0.5) == "one two"  # never half a word
    assert tts.heard_part("one two three four", 0.4) == "one two"
    assert tts.heard_part("one two three four", 0.05) == ""


def _layer(monkeypatch, made: list[str]):
    monkeypatch.setenv("SARVAM_API_KEY", "k")
    tone = pcm(speech(1.0, -20, seed=13))

    def synthesize(text, language, key, url):
        made.append(text)
        return audio.to_wav(tone)

    monkeypatch.setattr(tts, "synthesize", synthesize)


def test_each_sentence_is_spoken_in_order(monkeypatch):
    made: list[str] = []
    _layer(monkeypatch, made)
    played = []
    monkeypatch.setattr(tts, "play", lambda wav: played.append(len(made)))
    spoken = tts.say("Pehla vakya hai yeh. Doosra vakya hai yeh. Teesra vakya hai yeh.", "hi", load())
    assert made == ["Pehla vakya hai yeh.", "Doosra vakya hai yeh.", "Teesra vakya hai yeh."]
    assert played[0] <= 2  # the first sentence played before the last one was made
    assert not spoken.cut and spoken.heard == spoken.text


def test_a_stopped_reply_stops_mid_sentence_and_says_what_was_heard(monkeypatch):
    made: list[str] = []
    _layer(monkeypatch, made)
    usage.reset()
    stop = threading.Event()
    chunks = []

    def play_stoppable(wav, stop_, echo=None):  # a speaker that the person talks over in sentence two
        data, rate = audio.read_wav(wav)

        def write(chunk):
            chunks.append(chunk)
            if len(chunks) == 25 + 12:  # 25 chunks make one sentence; stop near the middle of the second
                stop.set()

        return barge.play_chunks(data, rate, write, stop_, echo) / (len(data) // 2)

    monkeypatch.setattr(tts, "play_stoppable", play_stoppable)
    text = "Main file bana raha hoon. Phir usko Desktop par rakhunga. Uske baad mail karunga. Aur phir band."
    spoken = tts.say(text, "hi", load(), stop=stop)
    assert spoken.cut
    assert spoken.heard == "Main file bana raha hoon. Phir usko"  # the whole first sentence, then whole words
    assert len(chunks) == 37  # nothing played after the stop
    assert "Aur phir band." not in made  # and the rest of the reply was never made
    assert usage.read().tts_chars == sum(len(m) for m in made)


# ------------------------------------------------------------ settings
def test_barge_in_setting_and_flag(monkeypatch):
    from flitli.cli import build_parser

    assert load().barge_in is True
    monkeypatch.setenv("FLITLI_BARGE_IN", "off")
    assert load().barge_in is False
    assert load(barge_in=True).barge_in is True
    assert build_parser().parse_args(["live", "--no-barge-in"]).barge_in is False
    assert build_parser().parse_args(["live"]).barge_in is None  # not given: the setting decides


# ------------------------------------------------------------ in flitli live
def test_talking_over_a_reply_stops_the_task_and_starts_the_new_one(tmp_path, monkeypatch):
    from flitli import llm
    from flitli.live import Live
    from flitli.llm.fake import Fake

    first = Fake(replies=['say "Main a.txt bana raha hoon"\nwrite "a.txt" <<EOF\nx\nEOF', 'done "a"'])
    second = Fake(replies=['write "b.txt" <<EOF\ny\nEOF', 'done "b.txt bana di"'])
    models = [first, second]
    monkeypatch.setattr(llm, "get_task_model", lambda *a, **k: models.pop(0))
    monkeypatch.setattr(tts, "can_say", lambda language, cfg: True)

    says = []

    def say(text, language, config, stop=None, echo=None):  # the first reply plays until it is stopped
        says.append(text)
        stopped = stop.wait(10) if len(says) == 1 else False
        return tts.Spoken(text, "Main a.txt" if stopped else text, cut=stopped)

    monkeypatch.setattr(tts, "say", say)
    talk = pcm(mix((0, room(3.0, -66, seed=14)), (0.4, speech(0.8, -24, seed=15))))
    calls = []

    def overhear(cut, until):  # the person talks over the first reply only
        calls.append(cut)
        if len(calls) > 1:
            until.wait(10)
            return
        for i in range(0, len(talk), RATE // 10):
            cut.feed(talk[i : i + RATE // 10])
            if cut.finished():
                return

    cfg = load(None, provider="fake", stt="fake:ab b.txt banao")
    events: list[tuple] = []
    live = Live(cfg, events.append, speak=True, cwd=str(tmp_path), screen=False, overhear=overhear, barge_in=True)
    live.work(text="a.txt banao")
    assert not (tmp_path / "a.txt").exists()  # the step after the reply never ran
    assert (tmp_path / "b.txt").read_text(encoding="utf-8") == "y\n"
    states = [e[1] for e in events if e[0] == "state"]
    assert states[:3] == ["thinking", "speaking", "listening"] and states[-1] == "done"
    assert ("heard", "a.txt banao") in events and ("heard", "ab b.txt banao") in events
    told = second.seen[0][1].content  # the model knows what was cut off
    assert told.startswith("ab b.txt banao") and '"a.txt banao"' in told and '"Main a.txt"' in told
    assert "Stopped" not in [e[2] for e in events if e[0] == "state"]


def test_without_barge_in_nobody_listens_over_the_reply(tmp_path, monkeypatch):
    from flitli.live import Live

    monkeypatch.setenv("FLITLI_FAKE_REPLIES", 'say "Ho gaya"\n---\ndone "ok"')
    monkeypatch.setattr(tts, "can_say", lambda language, cfg: True)
    said = []
    monkeypatch.setattr(tts, "say", lambda text, language, config, stop=None, echo=None: said.append((text, echo)))
    cfg = load(None, provider="fake", stt="fake:x")
    live = Live(cfg, [].append, speak=True, cwd=str(tmp_path), screen=False,
                overhear=lambda cut, until: (_ for _ in ()).throw(AssertionError("listened")), barge_in=False)
    live.work(text="kuch karo")
    assert said and all(echo is None for _text, echo in said)
