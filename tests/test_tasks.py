"""Several tasks at once (#131): a second task works while the first waits,
one task's screen steps at a time, stop one or stop everything, and a short
line when a background task finishes. Offline: fake doers (the real agent
loop with scripted models), fake talkers, and events instead of sleeps."""

from __future__ import annotations

import asyncio
import threading
import time

from test_lanes import FakeTalker, eventually
from test_live_session import BLOCK, first_words, talk

from flitli import llm
from flitli.config import load
from flitli.hands.agent import DoAgent, Hooks
from flitli.hands.filetree import FileTree
from flitli.lanes import Call, Lanes, label, task_number
from flitli.live import Live, pretty_step
from flitli.llm.fake import Fake
from flitli.screen.lock import ScreenLock, Stopped
from flitli.screen.watch import wait_for_change
from flitli.voice import tts
from flitli.voice.session import Heard


def call(name, **args):
    return Call(name, args, f"id-{name}")


class Talker:
    """A talker for Lanes: answers turns from a list, every other "say" with an empty line."""

    def __init__(self, *answers: Heard, line: str = ""):
        self.answers = list(answers)
        self.line = line
        self.asked: list[tuple] = []
        self.notes: list[str] = []
        self.lock = threading.Lock()

    def __call__(self, method, *args):
        with self.lock:
            if method == "note":
                self.notes.append(args[0])
                return None
            self.asked.append((method, args))
            if method == "say" and str(args[0]).startswith("[done]"):
                return Heard("", reply=self.line)
            if method == "say" and str(args[0]).startswith("[progress]"):
                return Heard("", reply="")
            return self.answers.pop(0) if self.answers else Heard("", reply="")


class Script:
    """A doer's model: one reply per turn."""

    def __init__(self, *replies: str):
        self.replies = list(replies)

    async def stream(self, messages, max_tokens=1500):
        yield self.replies.pop(0)


def doer(tmp_path, name, replies, lanes, lock, task_id, gui=None, until_changed=None, timeline=None):
    """The real agent loop for one task, wired to Lanes and the screen lock the way live.py does."""
    stopped = lambda: lanes.stopped(task_id)  # noqa: E731

    def log(step):
        if timeline is not None:
            timeline.append((name, step))
        lanes.progress(step, task_id)

    hooks = Hooks(confirm=lambda q: True, say=lambda s: None, log=log, stopped=stopped,
                  interject=lambda: lanes.take_correction(task_id))
    if gui is not None:
        hooks.gui = lock.wrap(task_id, gui, stopped)
    if until_changed is not None:
        hooks.wait = lambda what: lanes.wait(what, until_changed, task_id)
    tree = FileTree(tmp_path / f"data-{name}", roots=[tmp_path])
    agent = DoAgent(Script(*replies), hooks, str(tmp_path / f"data-{name}"), cwd=str(tmp_path), tree=tree)

    def run():
        out = asyncio.run(agent.run(lanes.tasks[task_id].brief))
        lanes.finished(out.summary, out.done, task_id)

    return threading.Thread(target=run, daemon=True)


def two_tasks(talker=None, **kw):
    talker = talker or Talker(Heard("poster banao", calls=[call("do_task", brief="Generate poster assets in the ChatGPT app")]),
                              Heard("", reply="Bana raha hoon."),
                              Heard("background hatao", calls=[call("do_task", brief="Remove the background in Photoshop")]),
                              Heard("", reply="Theek hai."))
    lanes = Lanes(talker, speak=lambda text, lang: spoken.append(text), **kw)
    spoken: list[str] = []
    assert lanes.said("poster banao") is not None and lanes.started_id == "1"
    assert lanes.said("background hatao") is not None and lanes.started_id == "2"
    return lanes, talker, spoken


# ------------------------------------------------------------ the second task works while the first waits
def test_the_second_task_starts_and_finishes_steps_while_the_first_waits(tmp_path):
    lanes, talker, spoken = two_tasks()
    lock = ScreenLock()
    timeline: list[tuple[str, str]] = []
    released = threading.Event()
    seen_waiting = []

    def until_changed(limit_s, stopped):  # the poster window changes once task 2 is done
        timeline.append(("poster", "waiting"))
        seen_waiting.append(lanes.tasks["1"].state)
        released.wait(10)
        timeline.append(("poster", "window changed"))
        return True

    def screen(goal):
        timeline.append(("screen", goal))
        return "done"

    first = doer(tmp_path, "d1", ['gui "Ask ChatGPT for the poster"', 'wait "the poster to be generated"',
                                      'gui "Download the poster"', 'done "Poster ready"'],
                 lanes, lock, "1", gui=screen, until_changed=until_changed, timeline=timeline)
    second = doer(tmp_path, "d2", ['gui "Remove the background"', 'write "notes.txt" <<EOF\nok\nEOF',
                                          'done "Background removed"'],
                  lanes, lock, "2", gui=screen, timeline=timeline)
    first.start()
    assert eventually(lambda: ("poster", "waiting") in timeline)
    second.start()
    second.join(10)
    assert not second.is_alive()  # task 2 finished every step while task 1 waited
    assert first.is_alive() and seen_waiting == ["waiting"]
    released.set()
    first.join(10)
    order = [t for t in timeline if t[0] in ("screen", "poster")]
    assert order == [("screen", "Ask ChatGPT for the poster"), ("poster", "waiting"),
                     ("screen", "Remove the background"), ("poster", "window changed"),
                     ("screen", "Download the poster")]
    assert (tmp_path / "notes.txt").read_text(encoding="utf-8") == "ok\n"
    assert [h[1] for h in lanes.history] == ["Background removed", "Poster ready"]
    assert lanes.tasks["1"].state == "done" and lanes.tasks["2"].state == "done"


def test_a_waiting_task_asks_no_model_while_it_waits(tmp_path):
    lanes, talker, _ = two_tasks()
    asked: list[int] = []

    class Counting(Script):
        async def stream(self, messages, max_tokens=1500):
            asked.append(len(messages))
            async for chunk in super().stream(messages, max_tokens):
                yield chunk

    looks = []

    def until_changed(limit_s, stopped):
        looks.append(len(asked))
        return False

    hooks = Hooks(confirm=lambda q: True, say=lambda s: None,
                  wait=lambda what: lanes.wait(what, until_changed, "1"))
    agent = DoAgent(Counting('wait "the download"', 'done "ok"'), hooks, str(tmp_path / "d"), cwd=str(tmp_path),
                    tree=FileTree(tmp_path / "d", roots=[tmp_path]))
    asyncio.run(agent.run("x"))
    assert looks == [1] and len(asked) == 2  # one wait between two model calls, no polling of the model
    assert lanes.tasks["1"].steps[-1] == "waiting for the download" and lanes.tasks["1"].state == "working"


# ------------------------------------------------------------ one mouse, one keyboard
def test_screen_steps_from_two_tasks_never_run_at_the_same_time(tmp_path):
    lanes, _, _ = two_tasks()
    lock = ScreenLock()
    inside: list[str] = []
    overlaps: list[tuple] = []
    spans: list[tuple[str, float, float]] = []
    guard = threading.Lock()

    def screen(goal):
        with guard:
            if inside:
                overlaps.append((inside[0], goal))
            inside.append(goal)
        start = time.perf_counter()
        time.sleep(0.02)
        with guard:
            inside.remove(goal)
        spans.append((goal, start, time.perf_counter()))
        return "done"

    a = doer(tmp_path, "a", [f'gui "a{i}"\ngui "a{i}b"' for i in range(4)] + ['done "a"'], lanes, lock, "1", gui=screen)
    b = doer(tmp_path, "b", [f'gui "b{i}"\ngui "b{i}b"' for i in range(4)] + ['done "b"'], lanes, lock, "2", gui=screen)
    a.start()
    b.start()
    a.join(10)
    b.join(10)
    assert len(spans) == 16 and overlaps == []
    spans.sort(key=lambda s: s[1])
    assert all(prev[2] <= nxt[1] for prev, nxt in zip(spans, spans[1:]))
    takes = [who for what, who in lock.log if what == "take"]
    assert set(takes) == {"1", "2"} and lock.owner is None


def test_a_task_stopped_while_it_waits_for_the_screen_does_not_act():
    lock = ScreenLock()
    stop = threading.Event()
    ran = []
    step = lock.wrap("2", lambda goal: ran.append(goal) or "done", stop.is_set)
    with lock.hold("1"):
        threading.Timer(0.05, stop.set).start()
        assert step("click Save") == "stopped before this screen step"
    assert ran == [] and lock.owner is None
    try:
        with lock.hold("3", lambda: True):
            raise AssertionError("should not get the screen")
    except Stopped:
        pass


def test_the_held_step_keeps_the_screen_agents_token_counts():
    class ScreenAgent:
        screen_input_tokens = 5

        def run(self, goal):
            return "done"

    agent = ScreenAgent()
    held = ScreenLock().wrap("1", agent.run)
    assert held.__self__ is agent and held("x") == "done"


# ------------------------------------------------------------ stop one, or stop everything
def test_stop_with_a_number_stops_only_that_task():
    stopped_ids = []
    lanes, talker, _ = two_tasks(on_stop_task=stopped_ids.append)
    assert lanes.run(call("stop_task", task="task 2")) == "stopped"
    assert lanes.stopped("2") and not lanes.stopped("1") and stopped_ids == ["2"]
    assert lanes.run(call("stop_task", task="7")).startswith("no running task 7")


def test_stop_everything_stops_both_before_their_next_step(tmp_path):
    stopped_ids = []
    lanes, talker, _ = two_tasks(on_stop_task=stopped_ids.append)
    lock = ScreenLock()
    gates = {"1": threading.Event(), "2": threading.Event()}
    at_gate = {"1": threading.Event(), "2": threading.Event()}
    ran: list[str] = []

    def screen_for(tid):
        def screen(goal):
            ran.append(goal)
            at_gate[tid].set()
            gates[tid].wait(10)
            return "done"
        return screen

    # each task's first step waits at a gate; task 1 holds the screen, task 2 waits for it
    a = doer(tmp_path, "a", ['gui "a1"\ngui "a2"', 'done "a"'], lanes, lock, "1", gui=screen_for("1"))
    b = doer(tmp_path, "b", ['run "echo b1"\ngui "b2"', 'done "b"'], lanes, lock, "2", gui=screen_for("2"))
    a.start()
    assert at_gate["1"].wait(5)
    b.start()
    assert eventually(lambda: any("echo b1" in s for s in lanes.tasks["2"].steps))
    assert lanes.run(call("stop_task")) == "stopped 2 tasks"
    assert sorted(stopped_ids) == ["1", "2"]
    gates["1"].set()
    gates["2"].set()
    a.join(10)
    b.join(10)
    assert ran == ["a1"]  # a2 and b2 never ran
    assert [h[1] for h in lanes.history] and all("Stopped" in h[1] for h in lanes.history)


def test_correct_task_asks_which_one_when_several_run():
    lanes, _, _ = two_tasks()
    lanes.foreground("2")  # two in the foreground: no one task to take it by default
    assert lanes.run(call("correct_task", text="Use the blue one")).startswith("which task?")
    assert lanes.run(call("correct_task", text="Use the blue one", task="1")) == "passed to the task"
    assert lanes.take_correction("1") == "Use the blue one" and lanes.take_correction("2") == ""


# ------------------------------------------------------------ the finish line
def test_a_background_finish_is_said_once_after_the_person_stops_speaking():
    talking = [True, True, True]
    polls: list[float] = []
    spoken_at: list[int] = []

    def speaking():
        return talking.pop(0) if talking else False

    def sleep(s):
        polls.append(s)

    lanes, talker, spoken = two_tasks(Talker(
        Heard("poster banao", calls=[call("do_task", brief="Generate poster assets")]), Heard("", reply=""),
        Heard("background hatao", calls=[call("do_task", brief="Remove the background")]), Heard("", reply=""),
        line="Poster ka background ready hai."), speaking=speaking, sleep=sleep)
    lanes.speak = lambda text, lang: (spoken.append(text), spoken_at.append(len(polls)))
    lanes.finished("Background removed", True, "2")
    lanes.finished("Background removed", True, "2")  # a second report changes nothing
    assert spoken == ["Poster ka background ready hai."] and spoken_at == [3]  # after three polls of talking
    done_asks = [a for m, a in talker.asked if m == "say" and str(a[0]).startswith("[done] task 2")]
    assert len(done_asks) == 1 and "Remove the background" in done_asks[0][0]
    assert any(n.startswith("[done] task 2 done") for n in talker.notes)
    lanes.finished("Poster ready", True, "1")  # the foreground task says its own result
    assert spoken == ["Poster ka background ready hai."]


def test_a_stopped_background_task_is_not_announced():
    lanes, talker, spoken = two_tasks(Talker(
        Heard("a", calls=[call("do_task", brief="A")]), Heard("", reply=""),
        Heard("b", calls=[call("do_task", brief="B")]), Heard("", reply=""), line="B ho gaya."))
    lanes.run(call("stop_task", task="2"))
    lanes.finished("Stopped by the user.", False, "2")
    assert "B ho gaya." not in spoken


# ------------------------------------------------------------ small parts
def test_labels_numbers_and_steps():
    assert label("Generate poster assets in the ChatGPT app\n\nEarlier tasks...") == "Generate poster assets in the ChatGPT…"
    assert task_number("Task #2") == "2" and task_number(" 3 ") == "3" and task_number("") == ""
    assert pretty_step('wait "the poster to be generated"') == "Waiting for the poster to be generated"
    assert pretty_step('camera "fingers"') == "Looking through the webcam"


def test_wait_for_change_compares_fingerprints_with_no_model():
    from PIL import Image

    frames = [Image.new("RGB", (64, 40), (0, 0, 0))] * 3 + [Image.new("RGB", (64, 40), (255, 255, 255))]
    now = [0.0]

    def sleep(s):
        now[0] += s

    looks = iter(frames)
    assert wait_for_change(60, grab=lambda: next(looks), clock=lambda: now[0], sleep=sleep, period=1.0)
    assert now[0] == 3.0
    still = Image.new("RGB", (64, 40), (9, 9, 9))
    now[0] = 0.0
    assert not wait_for_change(5, grab=lambda: still, clock=lambda: now[0], sleep=sleep, period=1.0)
    assert now[0] == 5.0
    assert not wait_for_change(5, stopped=lambda: True, grab=lambda: still, clock=lambda: now[0], sleep=sleep)


# ------------------------------------------------------------ in flitli live
def test_live_runs_a_second_task_while_the_first_waits(tmp_path, monkeypatch):
    monkeypatch.setattr(tts, "can_say", lambda language, cfg: True)
    spoken: list[str] = []
    monkeypatch.setattr(tts, "say", lambda text, language, config, stop=None, echo=None: spoken.append(text))
    models = [Fake(replies=['wait "the poster to be generated"', 'done "Poster ready"']),
              Fake(replies=['write "b.txt" <<EOF\ny\nEOF', 'done "Background removed"'])]
    monkeypatch.setattr(llm, "get_task_model", lambda *a, **k: models.pop(0))

    class LiveTalker(FakeTalker):
        async def say(self, text):
            self.turns.append(("say", text))
            if text.startswith("[done] task 2"):
                return Heard("", reply="Poster ka background ready hai.")
            return Heard("", reply="")

    made = []

    def make(lane=None):
        made.append(LiveTalker([
            Heard("poster banao", "hi", reply="Bana raha hoon.",
                  calls=[Call("do_task", {"brief": "Generate poster assets"}, "c1")]),
            Heard("", reply=""),
            Heard("background hatao", "hi", reply="Theek hai.",
                  calls=[Call("do_task", {"brief": "Remove the background"}, "c2")]),
            Heard("", reply=""),
        ]))
        return made[-1]

    background_done = threading.Event()

    def until_changed(limit_s, stopped):  # the poster window changes once task 2 has finished
        background_done.wait(10)
        return True

    def follow(feed, until):  # they speak the second task while the first waits
        assert eventually(lambda: live._lanes is not None and "1" in live._lanes.tasks
                          and live._lanes.tasks["1"].state == "waiting")
        audio = talk(seed=131)
        for i in range(0, len(audio), BLOCK):
            feed(audio[i:i + BLOCK])
        until.wait(10)

    cfg = load(None, provider="fake", stt="fake:never used")
    events: list[tuple] = []
    real_finished = Lanes.finished

    def finished(self, summary, done=True, task_id=""):
        real_finished(self, summary, done, task_id)
        if task_id == "2":
            background_done.set()

    monkeypatch.setattr(Lanes, "finished", finished)
    live = Live(cfg, events.append, speak=True, cwd=str(tmp_path), screen=False, barge_in=False,
                follow=follow, lanes=True, talker=make, until_changed=until_changed)
    live.work(pcm=first_words())
    assert (tmp_path / "b.txt").read_text(encoding="utf-8") == "y\n"
    lanes = live._lanes
    assert [h[1] for h in lanes.history] == ["Background removed", "Poster ready"]  # task 2 ended first
    assert eventually(lambda: "Poster ka background ready hai." in spoken)
    assert spoken.count("Poster ka background ready hai.") == 1
    assert ("task", "1", "waiting", "the poster to be generated") in events
    assert ("task", "2", "done", "Background removed") in events
    assert any(e[:3] == ("state", "done", "Poster ready") for e in events)
    live.stop()


def test_a_background_task_that_fails_still_ends_with_a_line(tmp_path, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("no key for this model")

    monkeypatch.setattr(llm, "get_task_model", broken)
    cfg = load(None, provider="fake", stt="fake:never used")
    live = Live(cfg, lambda e: None, speak=False, cwd=str(tmp_path), screen=False, barge_in=False,
                lanes=True, talker=lambda lane=None: FakeTalker([]), until_changed=lambda limit, stop: False)
    lanes = live._lanes_for("hi")
    lanes.run(call("do_task", brief="A"))
    lanes.run(call("do_task", brief="B"))
    live._start_background("B", "hi", "2")
    live._background["2"].join(10)
    assert lanes.tasks["2"].finished and lanes.history[-1] == ("B", "could not finish: no key for this model")
    live.stop()
    assert lanes.stopped("1")  # Esc stops every task
