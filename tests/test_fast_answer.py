"""A faster answer from the Sarvam talker: its line's speech is made while the
rest of the answer arrives, and the answer is started on a partial transcript
that stopped changing. Offline: a fake model, transcriber and speech."""

from __future__ import annotations

import asyncio

import pytest

from flitli.llm.base import ModelError, Usage
from flitli.voice import tts, usage
from flitli.voice.stt import Transcript
from flitli.voice.talker import SarvamTalker

SENTENCE = "what is the time now"


class Model:
    name = "fake:small"

    def __init__(self, *replies, delay: float = 0.0) -> None:
        self.replies, self.delay = list(replies), delay
        self.seen, self.usage = [], Usage()

    async def stream(self, messages, max_tokens=0):
        self.seen.append([m.content for m in messages])
        reply = self.replies.pop(0)
        await asyncio.sleep(self.delay)
        if isinstance(reply, Exception):
            raise reply
        for piece in reply.split(" "):
            yield piece + " "
        self.usage = Usage()
        self.usage.input_tokens, self.usage.output_tokens = 10, 5


class STT:
    def __init__(self, partial: str, final: str, pause: float = 0.05) -> None:
        self.partial, self.final, self.pause = partial, final, pause

    async def realtime(self, blocks, on_partial):
        on_partial(self.partial)
        await asyncio.sleep(self.pause)
        return Transcript(self.final, "en")


class Blocks:
    sent = 0


def reply(line: str) -> str:
    return '{"say": "%s", "calls": [], "acts": false}' % line


def hear(model, partial, final, **kw):
    usage.reset()
    talker = SarvamTalker(model, STT(partial, final, **kw), "en")
    talker.guess_after = 0.01

    async def go():
        await talker.open()
        return await talker.hear_stream(Blocks())

    return talker, asyncio.run(go())


def test_a_guess_is_accepted_when_only_case_and_punctuation_differ():
    model = Model(reply("It is noon."))
    talker, heard = hear(model, SENTENCE, "What is the time now?")
    assert heard.reply == "It is noon." and len(model.seen) == 1
    assert [m.content for m in talker.history[1:]][0] == "What is the time now?"
    assert usage.read().talker_calls == [("fake:small", 10, 5, 0)]


def test_a_guess_still_streaming_is_waited_for():
    model = Model(reply("It is noon."), delay=0.1)
    _, heard = hear(model, SENTENCE, SENTENCE)
    assert heard.reply == "It is noon." and len(model.seen) == 1 and heard.first_token_at >= heard.transcript_at


@pytest.mark.parametrize("delay", [0.0, 0.3])  # finished, and cancelled while streaming
def test_a_rejected_guess_leaves_no_trace_but_is_counted(delay):
    model = Model(reply("Wrong."), reply("Right."), delay=delay)
    talker, heard = hear(model, SENTENCE, "what is the time in Paris")
    assert heard.reply == "Right." and len(model.seen) == 2
    said = [m.content for m in talker.history[1:]]
    assert said == ["what is the time in Paris", reply("Right.") + " "]
    assert len(usage.read().talker_calls) == 2 and all(c[1] > 0 for c in usage.read().talker_calls)


def test_a_rejected_guess_in_another_language_leaves_the_language_alone():
    model = Model(reply("Wrong."), reply("Right."))
    talker = SarvamTalker(model, STT("મને સમય કહો ને", "what is the time now"), "")
    talker.guess_after = 0.01

    async def go():
        await talker.open()
        return await talker.hear_stream(Blocks())

    heard = asyncio.run(go())
    assert heard.language == "en" and talker.spoken == "en" and talker._system_language == "en"


@pytest.mark.parametrize("words", ["shu tame mane", "stop stop stop", "please scroll down", "hello there"])
def test_openers_stops_reflexes_and_short_partials_are_not_guessed(words):
    model = Model(reply("Sure."))
    talker = SarvamTalker(model, None, "en")
    asyncio.run(talker.open())
    assert talker._guess(words) is None and model.seen == []


def test_an_error_in_a_guess_falls_back_to_the_normal_request():
    model = Model(ModelError("HTTP 500"), reply("It is noon."))
    _, heard = hear(model, SENTENCE, SENTENCE)
    assert heard.reply == "It is noon." and len(model.seen) == 2
    assert len(usage.read().talker_calls) == 2


def test_speculation_can_be_switched_off():
    model = Model(reply("It is noon."))
    talker = SarvamTalker(model, STT(SENTENCE, "something else entirely"), "en")
    talker.speculate, talker.guess_after = False, 0.01

    async def go():
        await talker.open()
        return await talker.hear_stream(Blocks())

    asyncio.run(go())
    assert len(model.seen) == 1


class Voice:
    def voice(self):
        return "sarvam"


@pytest.fixture
def speech(monkeypatch):
    made = []

    def voice(language, config):
        def one(text):
            made.append(text)
            usage.add_tts_chars(len(text), "sarvam")
            return b"wav"

        return one

    monkeypatch.setattr(tts, "_voice", voice)
    monkeypatch.setattr(tts, "can_say", lambda language, config: True)
    monkeypatch.setattr(tts, "play", lambda wav: None)
    monkeypatch.setattr(tts, "warm", lambda config: None)
    tts._prepared.clear()
    return made


def answer(*replies, voice=True, said="open the notes please"):
    usage.reset()
    talker = SarvamTalker(Model(*replies), None, "en")
    talker.voice_config = Voice() if voice else None

    async def go():
        await talker.open()
        return await talker.say(said)

    return asyncio.run(go())


def test_the_same_line_is_spoken_from_the_audio_made_ahead(speech):
    heard = answer(reply("It is twelve noon."))
    assert len(tts._prepared) == 1
    tts.say(heard.reply, heard.language, Voice())
    assert speech == ["It is twelve noon."] and usage.read().tts_chars == len("It is twelve noon.")
    assert tts._prepared == {}


def test_a_different_line_drops_the_audio_made_ahead(speech):
    heard = answer('{"say": "I will open it.", "calls": []}',
                   '{"say": "Opening the notes.", "calls": [{"name": "do_task", "args": {}}]}')
    assert heard.reply == "Opening the notes." and tts._prepared == {}


def test_nothing_is_made_when_speech_is_off(speech):
    answer(reply("It is twelve noon."), voice=False)
    assert speech == [] and tts._prepared == {}


def test_audio_that_failed_ahead_is_made_again(speech, monkeypatch):
    tries = []

    def voice(language, config):
        def one(text):
            tries.append(text)
            if len(tries) == 1:
                raise tts.TTSError("busy")
            return b"wav"

        return one

    monkeypatch.setattr(tts, "_voice", voice)
    tts.prepare("It is twelve noon.", "en", Voice())
    assert tts.say("It is twelve noon.", "en", Voice()).heard == "It is twelve noon." and len(tries) == 2


def test_warming_never_raises_and_skips_a_connection_just_used(monkeypatch):
    class Broken:
        def voice(self):
            raise RuntimeError("no")

    tts.warm(Broken())
    monkeypatch.setattr(tts, "_used_at", tts.time.monotonic())
    monkeypatch.setattr(tts, "_speech_client", lambda: pytest.fail("not idle"))
    tts.warm(Voice())


def test_no_guess_while_the_person_still_speaks():
    import array

    class Mic:
        sent = 0

        async def __aiter__(self):
            for level in (9000, 9000, 9000, 9000):
                yield array.array("h", [level, -level] * 800).tobytes()
                await asyncio.sleep(0.02)

    class Live(STT):
        async def realtime(self, blocks, on_partial):
            async for _ in blocks:
                on_partial(self.partial)
            return Transcript(self.final, "en")

    model = Model(reply("It is noon."))
    talker = SarvamTalker(model, Live("what is the time", "What is the time now?"), "en")

    async def go():
        await talker.open()
        return await talker.hear_stream(Mic())

    assert asyncio.run(go()).reply == "It is noon." and len(model.seen) == 1


def test_a_live_text_from_before_the_silence_is_not_guessed():
    import array

    class Mic:
        sent = 0

        async def __aiter__(self):
            for level in (9000, 9000, 0, 0, 0, 0, 0, 0):
                yield array.array("h", [level, -level] * 800).tobytes()
                await asyncio.sleep(0.02)

    class Live(STT):
        async def realtime(self, blocks, on_partial):
            n = 0
            async for _ in blocks:
                n += 1
                if n == 2:
                    on_partial("how many folders are")  # half the sentence, still speaking
                if n == 6:
                    on_partial(self.partial)
            await asyncio.sleep(0.05)
            return Transcript(self.final, "en")

    model = Model(reply("Three."))
    talker = SarvamTalker(model, Live("how many folders are there", "How many folders are there?"), "en")

    async def go():
        await talker.open()
        return await talker.hear_stream(Mic())

    assert asyncio.run(go()).reply == "Three." and len(model.seen) == 1  # the one guess was the whole sentence
