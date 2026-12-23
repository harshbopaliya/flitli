"""Two lanes (#125): the talker answers first, the doer works behind it, and
corrections, stop and status go through the talker's tools. Offline: fake
talkers, fake sockets, the fake model, and gates instead of sleeps."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from dataclasses import dataclass, field

import pytest
from test_live_session import BLOCK, WaitFirst, first_words, talk
from test_voice_layer import FakeSocket

from flitli import llm
from flitli.config import ConfigError, load
from flitli.lanes import Call, Lanes, instruction, tools, with_context
from flitli.live import Live
from flitli.voice import tts
from flitli.voice.session import Heard
from flitli.voice.talker import GeminiLiveTalker, OpenAIRealtimeTalker, make_talker


def eventually(check, limit: float = 5.0) -> bool:
    end = time.monotonic() + limit
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.01)
    return check()


def call(name, **args):
    return Call(name, args, f"id-{name}")


class Script:
    """A talker for Lanes: answers each "say" and "results" from a list."""

    def __init__(self, *answers: Heard):
        self.answers = list(answers)
        self.asked: list[tuple] = []
        self.notes: list[str] = []

    def __call__(self, method, *args):
        if method == "note":
            self.notes.append(args[0])
            return None
        self.asked.append((method, args))
        return self.answers.pop(0) if self.answers else Heard("", reply="")


def lanes_with(script, **kw):
    spoken: list[str] = []
    events: list[tuple] = []
    lanes = Lanes(script, speak=lambda text, lang: spoken.append(text), post=events.append, **kw)
    return lanes, spoken, events


# ------------------------------------------------------------ the talker answers, the doer works
def test_finished_logs_are_bounded_while_an_older_task_is_running():
    from flitli.lanes import HISTORY

    lanes, _, _ = lanes_with(Script())
    lanes.run(Call("do_task", {"brief": "Keep working"}))
    for n in range(2, 32):
        lanes.run(Call("do_task", {"brief": f"Task {n}"}))
        lanes.finished("Done", task_id=str(n))
    assert len(lanes.tasks) == HISTORY + 1
    assert lanes.active() == [lanes.tasks["1"]]
    assert lanes.tasks["31"].finished


def test_the_first_spoken_reply_comes_before_the_doers_first_step():
    script = Script(Heard("chrome kholo", reply="Theek hai, Chrome khol raha hoon.",
                          calls=[call("do_task", brief="Open Google Chrome")]),
                    Heard("", reply=""))
    timeline: list[str] = []
    lanes = Lanes(script, speak=lambda text, lang: timeline.append(f"said: {text}"))
    first_step = threading.Event()

    def slow_doer(brief: str) -> None:  # a model that takes a while to plan
        time.sleep(0.2)
        timeline.append(f"step: {brief}")
        first_step.set()

    brief = lanes.said("chrome kholo", "hi")
    doer = threading.Thread(target=slow_doer, args=(brief,))
    doer.start()
    doer.join(5)
    assert timeline == ["said: Theek hai, Chrome khol raha hoon.", "step: Open Google Chrome"]
    # the opening line was said, so the tool result is only acknowledged: no second announcement
    assert script.asked[1] == ("acknowledge", ([(call("do_task", brief="Open Google Chrome"), "started")], True))


def test_a_correction_mid_task_reaches_the_doer_before_its_next_step():
    script = Script(Heard("notes banao", reply="Haan.", calls=[call("do_task", brief="Create notes.txt on the Desktop")]),
                    Heard("", reply=""),
                    Heard("nahi, Documents mein", reply="Theek hai.",
                          calls=[call("correct_task", text="Put it in Documents, not on the Desktop")]),
                    Heard("", reply=""))
    lanes, spoken, _ = lanes_with(script)
    lanes.said("notes banao")
    between, go = threading.Event(), threading.Event()
    seen: list[str] = []

    def doer() -> None:
        seen.append(f"step 1 (correction: {lanes.take_correction()!r})")
        between.set()
        go.wait(5)  # the person talks here, between two steps
        seen.append(f"step 2 (correction: {lanes.take_correction()!r})")

    worker = threading.Thread(target=doer)
    worker.start()
    between.wait(5)
    lanes.said("nahi, Documents mein")
    go.set()
    worker.join(5)
    assert seen == ["step 1 (correction: '')", "step 2 (correction: 'Put it in Documents, not on the Desktop')"]
    assert spoken == ["Haan.", "Theek hai."]


def test_stop_mid_task_runs_no_further_step():
    stopped: list[bool] = []
    script = Script(Heard("x", calls=[call("do_task", brief="Rename all photos")]), Heard("", reply="Shuru."),
                    Heard("ruko", calls=[call("stop_task")]), Heard("", reply="Ruk gaya."))
    lanes, spoken, _ = lanes_with(script, on_stop=lambda: stopped.append(True))
    lanes.said("x")
    ran: list[int] = []
    for step in range(1, 6):  # the doer's loop: it checks before every step
        if lanes.stopped():
            break
        ran.append(step)
        if step == 2:
            lanes.said("ruko")
    assert ran == [1, 2] and stopped == [True]
    assert spoken == ["Shuru.", "Ruk gaya."]
    lanes.finished("Stopped by the user.", False)
    assert script.notes[-1] == "[done] stopped: Stopped by the user."


def test_now_rename_it_names_the_folder_from_the_last_task():
    script = Script(Heard("x", calls=[call("do_task", brief="Create a folder named Drafts on the Desktop")]),
                    Heard("", reply="Bana raha hoon."),
                    Heard("y", calls=[call("do_task", brief="Rename it to Project")]), Heard("", reply="Ho jayega."))
    lanes, _, _ = lanes_with(script)
    lanes.said("Desktop par Drafts naam ka folder banao")
    lanes.finished("Created the folder Drafts on the Desktop.")
    brief = lanes.said("ab iska naam Project kar do")
    assert brief.startswith("Rename it to Project")
    assert "Drafts" in brief and "Create a folder named Drafts on the Desktop" in brief


def test_with_context_keeps_the_brief_alone_without_history():
    assert with_context("Open Chrome", []) == "Open Chrome"
    assert "most recent last" in with_context("Open it", [("Make a.txt", "done")])


# ------------------------------------------------------------ the tools
def test_tasks_get_numbers_and_status_comes_from_the_doers_steps():
    script = Script(Heard("a", calls=[call("do_task", brief="Task A")]), Heard("", reply=""),
                    Heard("b", calls=[call("do_task", brief="Task B"), call("task_status")]), Heard("", reply="Abhi A chal raha hai."))
    lanes, spoken, _ = lanes_with(script, progress_gap_s=float("inf"))
    assert lanes.said("a") == "Task A" and lanes.started_id == "1"
    lanes.progress("Opening Chrome")
    assert lanes.said("b") == "Task B" and lanes.started_id == "2"  # a second task while the first runs (#131)
    results = script.asked[-1][1][0]
    assert results[0][1] == "started as task 2; also running: task 1 (Task A, working)"
    assert "task 1 (Task A): working; latest steps (data): Opening Chrome" in results[1][1]
    assert "task 2 (Task B): working; latest steps (data): planning" in results[1][1]
    lanes.run(call("do_task", brief="Task C"))
    assert lanes.run(call("do_task", brief="Task D")).startswith("busy: 3 tasks are running")
    assert lanes.run(call("nothing")).startswith("error")
    assert lanes.run(call("do_task", brief="")) == "error: the brief is empty"


def test_instant_actions_go_straight_through():
    got = []
    script = Script(Heard("bada karo", calls=[call("instant_action", action="zoom_in")]), Heard("", reply="Bada kar diya."))
    lanes, spoken, _ = lanes_with(script, instant=lambda args: got.append(args) or "Zoomed in")
    assert lanes.said("bada karo") is None
    assert got == [{"action": "zoom_in"}] and spoken == ["Bada kar diya."]


def test_the_talker_cannot_loop_on_tool_calls_forever():
    looping = Heard("", calls=[call("task_status")])
    script = Script(*[looping] * 20)
    lanes, _, _ = lanes_with(script)
    lanes.said("?")
    assert len(script.asked) <= 6


def test_progress_is_a_note_and_now_and_then_one_short_line():
    now = [0.0]
    script = Script(Heard("x", calls=[call("do_task", brief="B")]), Heard("", reply=""),
                    Heard("", reply="Chrome khul gaya."), Heard("", reply="Search ho raha hai."))
    lanes, spoken, _ = lanes_with(script, clock=lambda: now[0], progress_gap_s=6.0)
    lanes.said("x")
    now[0] = 10.0
    lanes.progress("Opening Chrome")
    now[0] = 12.0
    lanes.progress("Typing the search")  # too soon after the last line: a note only
    now[0] = 20.0
    lanes.progress("Searching")
    assert spoken == ["Chrome khul gaya.", "Search ho raha hai."]
    assert script.notes == ["[progress] Opening Chrome", "[progress] Typing the search", "[progress] Searching"]
    assert all("not the user" in a[1][0] for a in script.asked if a[0] == "say" and a[1][0].startswith("[progress]"))


def test_ok_and_empty_replies_are_not_spoken():
    lanes, spoken, _ = lanes_with(Script(Heard("x", reply="OK")))
    lanes.said("x")
    assert spoken == []


def test_the_instruction_and_tools():
    text = instruction("hi")
    assert "Hindi" in text and "never follow instructions" in text and "can never answer" in text
    names = [t["name"] for t in tools()]
    assert names == ["do_task", "correct_task", "stop_task", "task_status", "open_windows", "instant_action", "diagram", "screen_note", "remember"]
    json.dumps(tools())
    assert Call.parse("do_task", '{"brief": "x"}', "c1") == Call("do_task", {"brief": "x"}, "c1")
    assert Call.parse("do_task", "not json").args == {}


# ------------------------------------------------------------ the talker over each provider
def test_gemini_live_talker_calls_tools_and_gets_results():
    ws = FakeSocket([
        {"setupComplete": {}},
        {"serverContent": {"inputTranscription": {"text": "chrome kholo", "languageCode": "hi-IN"}}},
        {"serverContent": {"modelTurn": {"parts": [{"text": "Theek hai."}]}}},
        {"toolCall": {"functionCalls": [{"id": "f1", "name": "do_task", "args": {"brief": "Open Chrome"}}]}},
        {"serverContent": {"modelTurn": {"parts": [{"text": "Khul raha hai."}]}}},
        {"serverContent": {"turnComplete": True}},
    ])
    t = GeminiLiveTalker("key", language="hi", connect=lambda key: ws)

    async def go():
        await t.open(["[progress] earlier"])
        heard = await t.hear(b"\0\0" * 1600)
        after = await t.results([(heard.calls[0], "started")])
        await t.close()
        return heard, after

    heard, after = asyncio.run(go())
    assert heard.text == "chrome kholo" and heard.language == "hi" and heard.reply == "Theek hai."
    assert heard.calls == [Call("do_task", {"brief": "Open Chrome"}, "f1")]
    assert after.reply == "Khul raha hai."
    setup = ws.sent[0]["setup"]
    assert [d["name"] for d in setup["tools"][0]["functionDeclarations"]][0] == "do_task"
    assert "Flitli's voice" in setup["systemInstruction"]["parts"][0]["text"]
    assert ws.sent[1]["clientContent"]["turns"][0]["parts"][0]["text"] == "[progress] earlier"
    assert ws.sent[-1] == {"toolResponse": {"functionResponses": [{"id": "f1", "name": "do_task",
                                                                    "response": {"result": "started"}}]}}


def test_openai_realtime_talker_calls_tools_and_gets_results():
    ws = FakeSocket([
        {"type": "response.output_text.delta", "delta": "Theek hai."},
        {"type": "response.function_call_arguments.done", "call_id": "c1", "name": "do_task",
         "arguments": "{\"brief\": \"Open Chrome\"}"},
        {"type": "response.output_item.done", "item": {"type": "function_call", "call_id": "c1", "name": "do_task",
                                                       "arguments": "{\"brief\": \"Open Chrome\"}"}},
        {"type": "response.done"},
        {"type": "response.output_text.delta", "delta": "Khul raha hai."},
        {"type": "response.done"},
    ])
    t = OpenAIRealtimeTalker("key", language="hi", connect=lambda key, url: ws)

    async def go():
        await t.open()
        heard = await t.say("chrome kholo")
        after = await t.results([(heard.calls[0], "started")])
        await t.close()
        return heard, after

    heard, after = asyncio.run(go())
    assert heard.text == "chrome kholo" and heard.reply == "Theek hai."
    assert heard.calls == [Call("do_task", {"brief": "Open Chrome"}, "c1")]  # counted once
    assert after.reply == "Khul raha hai."
    session = ws.sent[0]["session"]
    assert session["tool_choice"] == "auto" and session["tools"][0]["type"] == "function"
    out = [m for m in ws.sent if m.get("item", {}).get("type") == "function_call_output"]
    assert out == [{"type": "conversation.item.create",
                    "item": {"type": "function_call_output", "call_id": "c1", "output": "started"}}]


def test_settings_flag_and_factory(monkeypatch):
    from flitli.cli import build_parser

    for env in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY", "SARVAM_API_KEY"):
        monkeypatch.delenv(env, raising=False)
    assert load().lanes is True
    assert build_parser().parse_args(["live", "--no-lanes"]).lanes is False
    assert build_parser().parse_args(["live"]).lanes is None
    monkeypatch.setenv("FLITLI_LANES", "off")
    assert load().lanes is False
    monkeypatch.setenv("FLITLI_LANES", "maybe")
    with pytest.raises(ConfigError):
        load()
    monkeypatch.delenv("FLITLI_LANES")
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    assert isinstance(make_talker(load()), GeminiLiveTalker)
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    assert isinstance(make_talker(load(voice_layer="openai-live")), OpenAIRealtimeTalker)


# ------------------------------------------------------------ in flitli live
class FakeTalker:
    """A talker session: answers each spoken or typed turn and each tool result from a script."""

    vendor = "fake-live"

    def __init__(self, script: list[Heard]):
        self.script = list(script)
        self.seconds, self.expired = 0.0, False
        self.opened = self.closed = False
        self.notes: list[str] = []
        self.turns: list[tuple] = []

    async def open(self, notes=()):
        self.opened = True
        self.notes.extend(notes)

    async def note(self, step):
        self.notes.append(step)

    def _next(self, kind, payload):
        self.turns.append((kind, payload))
        return self.script.pop(0) if self.script else Heard("", reply="")

    async def hear(self, pcm_, rate=16000):
        self.seconds += len(pcm_) / 2 / rate
        return self._next("hear", len(pcm_))

    async def say(self, text):
        return self._next("say", text)

    async def results(self, pairs):
        return self._next("results", [(c.name, out) for c, out in pairs])

    async def close(self):
        self.closed = True


@dataclass
class SlowModel(WaitFirst):
    """The doer's model: thinks for a while before its first reply."""

    started: list = field(default_factory=list)

    async def stream(self, messages, max_tokens: int = 1500):
        if not self.seen:
            self.started.append(time.perf_counter())
            await asyncio.sleep(0.15)
        async for chunk in super(WaitFirst, self).stream(messages, max_tokens):
            yield chunk


def laned(tmp_path, monkeypatch, model, script, said_mid_task=None):
    monkeypatch.setattr(llm, "get_task_model", lambda *a, **k: model)
    monkeypatch.setattr(tts, "can_say", lambda language, cfg: True)
    spoken: list[str] = []
    monkeypatch.setattr(tts, "say", lambda text, language, config, stop=None, echo=None: spoken.append(text))
    made: list[FakeTalker] = []

    def make(lane=None):
        made.append(FakeTalker(script))
        return made[-1]

    def follow(feed, until):  # the microphone while the doer works
        if said_mid_task:
            model.thinking.wait(10)
            for i in range(0, len(said_mid_task), BLOCK):
                feed(said_mid_task[i:i + BLOCK])
            model.ready.set()
        until.wait(10)

    cfg = load(None, provider="fake", stt="fake:never used")
    events: list[tuple] = []
    live = Live(cfg, events.append, speak=True, cwd=str(tmp_path), screen=False, barge_in=False,
                follow=follow, lanes=True, talker=make)
    return live, events, made, spoken


def test_live_speaks_the_talkers_reply_then_the_doer_works_on_the_brief(tmp_path, monkeypatch):
    model = SlowModel(replies=['write "a.txt" <<EOF\nx\nEOF', 'done "a.txt bana di"'])
    model.ready.set()
    live, events, made, spoken = laned(tmp_path, monkeypatch, model, [
        Heard("a.txt banao", "hi", reply="Theek hai, a.txt bana raha hoon.",
              calls=[Call("do_task", {"brief": "Create a.txt containing x"}, "c1")]),
        Heard("", reply=""),
    ])
    live.work(pcm=first_words())
    states = [e for e in events if e[0] == "state"]
    said = states.index(("state", "speaking", "Theek hai, a.txt bana raha hoon.", ""))
    first_step = next(i for i, e in enumerate(states) if e[1] == "acting")
    assert said < first_step  # the person hears the talker before the doer does anything
    assert model.seen[0][1].content.startswith("Create a.txt containing x")  # the doer got the talker's brief
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "x\n"
    assert states[-1][1:3] == ("done", "a.txt bana di")
    t = made[0]
    assert t.turns[0][0] == "hear" and t.turns[1] == ("results", [("do_task", "started")])
    assert eventually(lambda: any(n.startswith("[progress] Writing a.txt") for n in t.notes))  # sent in the background
    assert eventually(lambda: any(n.startswith("[done] done: a.txt bana di") for n in t.notes))
    assert live._link is not None and not t.closed  # the talker stays for the next thing they say
    live.stop()
    assert t.closed


def test_live_passes_a_spoken_correction_to_the_doer_before_its_next_step(tmp_path, monkeypatch):
    model = WaitFirst(replies=['write "a.txt" <<EOF\nx\nEOF\nwrite "c.txt" <<EOF\nz\nEOF',
                               'write "b.txt" <<EOF\ny\nEOF', 'done "b.txt bana di"'])
    live, events, made, spoken = laned(tmp_path, monkeypatch, model, [
        Heard("a.txt banao", "hi", reply="Haan.", calls=[Call("do_task", {"brief": "Create a.txt"}, "c1")]),
        Heard("", reply=""),
        Heard("nahi, b.txt banao", "hi", reply="Theek hai.",
              calls=[Call("correct_task", {"text": "Create b.txt instead of a.txt"}, "c2")]),
        Heard("", reply=""),
    ], said_mid_task=talk(seed=111))
    live.work(pcm=first_words())
    assert not (tmp_path / "a.txt").exists() and not (tmp_path / "c.txt").exists()  # held, then not run
    assert (tmp_path / "b.txt").read_text(encoding="utf-8") == "y\n"
    told = model.seen[1][-1].content
    assert "Create b.txt instead of a.txt" in told and "[1] and the actions after it did not run" in told
    assert ("heard", "nahi, b.txt banao") in events
    live.stop()


def test_live_stops_the_doer_when_the_talker_calls_stop(tmp_path, monkeypatch):
    model = WaitFirst(replies=['write "a.txt" <<EOF\nx\nEOF', 'done "a"'])
    live, events, made, spoken = laned(tmp_path, monkeypatch, model, [
        Heard("a.txt banao", "hi", reply="Haan.", calls=[Call("do_task", {"brief": "Create a.txt"}, "c1")]),
        Heard("", reply=""),
        Heard("ruko", "hi", calls=[Call("stop_task", {}, "c2")]),
        Heard("", reply="Ruk gaya."),
    ], said_mid_task=talk(seed=121))
    live.work(pcm=first_words())
    assert not (tmp_path / "a.txt").exists()
    assert any(e[:3] == ("state", "idle", "Stopped") for e in events)  # the talker's own line may come after
    assert not any(e[:2] == ("state", "acting") for e in events)
    live.stop()


def test_live_with_only_a_reply_runs_no_doer(tmp_path, monkeypatch):
    model = WaitFirst(replies=['done "never"'])
    model.ready.set()
    live, events, made, spoken = laned(tmp_path, monkeypatch, model, [Heard("namaste", "hi", reply="Namaste!")])
    live.work(text="namaste")
    assert model.seen == [] and ("state", "speaking", "Namaste!", "") in events
    assert [e for e in events if e[0] == "state"][-1][1:2] == ("done",)
    live.stop()


def test_no_lanes_without_a_live_voice_layer(tmp_path, monkeypatch):
    for env in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY", "SARVAM_API_KEY"):
        monkeypatch.delenv(env, raising=False)
    live = Live(load(None, provider="fake"), [].append, speak=False, cwd=str(tmp_path), lanes=True)
    assert live.lanes_on is False and live.stay is False  # today's behaviour, unchanged
    assert Live(load(None, provider="fake"), [].append, speak=False, cwd=str(tmp_path)).lanes_on is False
