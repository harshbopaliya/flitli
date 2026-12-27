"""A plain, harmless command runs on the live text, before the final one, and only once."""

from __future__ import annotations

import array
import asyncio
import time

import pytest

from flitli.config import load
from flitli.live import Live
from flitli.screen import reflex
from flitli.voice.stt import Transcript
from flitli.voice.talker import SarvamTalker


@pytest.mark.parametrize("text", ["scroll down", "neeche scroll karo", "volume up", "zoom in", "page down press"])
def test_harmless_commands_may_run_early(text):
    if reflex.match(text) is None:
        pytest.skip("not a reflex in this language file")
    assert reflex.early(text) == reflex.match(text)


@pytest.mark.parametrize("text", ["open paint", "press enter", "press ctrl+s", "press backspace", "search google for cats",
                                  "dark mode on", "what is the time", ""])
def test_the_others_wait_for_the_final_text(text):
    assert reflex.early(text) is None


@pytest.fixture
def live(tmp_path, monkeypatch):
    events, done = [], []
    live = Live(load(None, provider="fake", stt="fake:"), events.append, speak=False, cwd=str(tmp_path), screen=True)

    def run(r, quiet=False):
        done.append((r.why or r.action, quiet))
        return live.works

    live.works = True
    monkeypatch.setattr(live, "_run_reflex", run)
    return live, events, done


def wait_for(done, n):
    end = time.monotonic() + 3
    while len(done) < n and time.monotonic() < end:
        time.sleep(0.01)


def test_the_final_text_does_not_do_it_again(live):
    live, events, done = live
    live._early_reflex("scroll down")
    wait_for(done, 1)
    live._early_reflex("Scroll down.")  # the live text comes several times
    assert live._reflex("Scroll down.") and done == [("scroll down", True)]
    assert events[-1][:2] == ("state", "done")
    assert live._reflex("Scroll down.") and len(done) == 2  # said once more: done once more


def test_another_final_text_is_done_as_usual(live):
    live, _, done = live
    live._early_reflex("scroll down")
    wait_for(done, 1)
    assert not live._reflex("scroll down and tell me the price of the second one") and len(done) == 1
    live._early_reflex("scroll down")
    wait_for(done, 2)
    assert live._reflex("scroll up") and done[-1] == ("scroll up", False)


def test_one_that_failed_early_is_tried_again(live):
    live, _, done = live
    live.works = False
    live._early_reflex("scroll down")
    wait_for(done, 1)
    time.sleep(0.05)
    live._reflex("scroll down")
    assert [quiet for _, quiet in done] == [True, False]


def test_nothing_early_during_a_task_or_a_dry_run(live):
    live, _, done = live
    live._task = object()
    live._early_reflex("scroll down")
    live._task, live.dry_run = None, True
    live._early_reflex("scroll down")
    time.sleep(0.05)
    assert done == []


def test_the_talker_tells_only_once_the_person_is_quiet():
    class Mic:
        sent = 0

        async def __aiter__(self):
            for level in (9000, 9000, 9000, 0, 0, 0, 0, 0, 0):
                yield array.array("h", [level, -level] * 800).tobytes()

    class STT:
        async def realtime(self, blocks, on_partial):
            n = 0
            async for _ in blocks:
                n += 1
                if n in (2, 8):
                    on_partial(f"scroll down {n}")
            return Transcript("", "en")

    told = []
    talker = SarvamTalker(None, STT(), "en")
    talker.speculate, talker.on_command = False, told.append
    asyncio.run(talker.hear_stream(Mic()))
    assert told == ["scroll down 8"]


def test_a_new_recording_forgets_the_last_early_command(live, monkeypatch):
    live, _, _ = live
    live._early_done = (reflex.match("scroll down"), live.clock())
    live.cfg.stream_input, live.lanes_on = True, True
    monkeypatch.setattr("flitli.voice.uplink.Uplink", lambda receive: None)
    live.new_stream()
    assert live._early_done is None
