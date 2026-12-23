"""The doer starts while the talker is still answering its tool call (#125):
the talker's follow-up round trip no longer delays the first step."""

from __future__ import annotations

import threading

from test_lanes import FakeTalker, eventually
from test_live_session import first_words

from flitli import llm
from flitli.config import load
from flitli.lanes import Call, Lanes
from flitli.live import Live
from flitli.llm.fake import Fake
from flitli.voice import tts
from flitli.voice.session import Heard


class SlowTalker:
    """Answers the person at once; its answer to the tool results waits for a gate."""

    def __init__(self, *answers, gate=None):
        self.answers, self.gate = list(answers), gate or threading.Event()
        self.asked: list[tuple] = []

    def __call__(self, method, *args):
        if method == "note":
            return None
        self.asked.append((method, args))
        if method in ("results", "acknowledge"):
            self.gate.wait(10)
        return self.answers.pop(0) if self.answers else Heard("", reply="")


def test_turn_returns_the_brief_before_the_talkers_follow_up():
    talker = SlowTalker(Heard("chrome kholo", reply="Theek hai.", calls=[Call("do_task", {"brief": "Open Chrome"}, "c1")]),
                        Heard("", reply="Khul raha hai."))
    spoken = []
    lanes = Lanes(talker, speak=lambda text, lang: spoken.append(text), parallel=True)
    assert lanes.said("chrome kholo") == "Open Chrome"  # returned while the follow-up still waits
    assert spoken == ["Theek hai."] and lanes.follow_up.is_alive()
    talker.gate.set()
    lanes.follow_up.join(5)
    assert spoken == ["Theek hai."]  # "started" holds nothing new: no second announcement
    assert talker.asked[1][0] == "acknowledge"


def test_a_task_the_follow_up_starts_is_handed_on():
    talker = SlowTalker(Heard("a", calls=[Call("do_task", {"brief": "Task A"}, "c1")]),
                        Heard("", calls=[Call("do_task", {"brief": "Task B"}, "c2")]), Heard("", reply=""))
    talker.gate.set()
    handed = []
    lanes = Lanes(talker, speak=lambda t, lang: None, parallel=True, on_started=lambda b, tid: handed.append((b, tid)))
    assert lanes.said("a") == "Task A"
    lanes.follow_up.join(5)
    assert handed == [("Task B", "2")]


def test_without_parallel_the_turn_waits_for_the_follow_up_as_before():
    talker = SlowTalker(Heard("a", calls=[Call("do_task", {"brief": "Task A"}, "c1")]), Heard("", reply="Ho gaya."))
    talker.gate.set()
    spoken = []
    lanes = Lanes(talker, speak=lambda t, lang: spoken.append(t))
    assert lanes.said("a") == "Task A" and spoken == ["Ho gaya."] and lanes.follow_up is None


def test_live_starts_the_doer_before_the_talker_answers_the_tool_call(tmp_path, monkeypatch):
    started = threading.Event()

    class Model(Fake):
        async def stream(self, messages, max_tokens=1500):
            started.set()
            async for chunk in super().stream(messages, max_tokens):
                yield chunk

    model = Model(replies=['write "a.txt" <<EOF\nx\nEOF', 'done "a.txt bana di"'])
    monkeypatch.setattr(llm, "get_task_model", lambda *a, **k: model)
    monkeypatch.setattr(tts, "can_say", lambda language, cfg: True)
    monkeypatch.setattr(tts, "say", lambda text, language, config, stop=None, echo=None: None)
    order = []

    class Talker(FakeTalker):
        async def results(self, pairs):
            import asyncio

            await asyncio.to_thread(started.wait, 10)  # the doer has already asked its model
            order.append("talker answered")
            return await super().results(pairs)

    made = []

    def make(lane=None):
        made.append(Talker([Heard("a.txt banao", "hi", reply="Haan.",
                                  calls=[Call("do_task", {"brief": "Create a.txt containing x"}, "c1")]),
                            Heard("", reply="Bana raha hoon.")]))
        return made[-1]

    cfg = load(None, provider="fake", stt="fake:never used")
    live = Live(cfg, lambda e: None, speak=True, cwd=str(tmp_path), screen=False, barge_in=False,
                follow=lambda feed, until: until.wait(10), lanes=True, talker=make)
    live.work(pcm=first_words())
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "x\n"
    assert eventually(lambda: order == ["talker answered"])
    live.stop()
