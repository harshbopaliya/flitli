"""The screen agent, with a fake screen, a fake mouse and keyboard, and a
scripted model: nothing real is clicked or sent."""

from __future__ import annotations

import json
import sys

import pytest

from conftest import last_state

from flitli.config import ConfigError, load
from flitli.hands.agent import GUI_ON, system_prompt
from flitli.llm.anthropic import Anthropic
from flitli.llm.base import Message
from flitli.llm.fake import Fake
from flitli.llm.gemini import Gemini
from flitli.llm.openai_chat import OpenAIChat
from flitli.screen import ScreenAgent, parse_action
from flitli.screen.agent import ScreenHooks
from flitli.screen.capture import Shot
from flitli.screen.control import key_codes


class FakeControl:
    def __init__(self, cursor_after=None):
        self.calls: list[tuple] = []
        self.pos = (0, 0)
        self.cursor_after = cursor_after  # where a person drags the mouse after the first click

    def click(self, x, y, button="left", times=1):
        self.calls.append(("click", x, y, button, times))
        self.pos = (x, y)

    def scroll(self, x, y, amount):
        self.calls.append(("scroll", x, y, amount))
        self.pos = (x, y)

    def type_text(self, text, on_progress=None, cps=45.0, stopped=None):
        self.calls.append(("type", text))
        for n in range(1, len(text) + 1):
            if stopped is not None and stopped():
                return
            if on_progress:
                on_progress(n)

    def press(self, keys):
        self.calls.append(("key", keys))

    def cursor(self):
        if self.cursor_after and self.calls:
            return self.cursor_after
        return self.pos


def shot():
    return Shot(b"\x89PNG fake", width=1000, height=500, scale=2.0, left=10, top=0)


def agent(replies, control=None, confirm=lambda q: True, **hooks):
    model = Fake(replies=[json.dumps(r) if isinstance(r, dict) else r for r in replies])
    pointed, asked = [], []

    def ask(q):
        asked.append(q)
        return confirm(q)

    h = ScreenHooks(point=lambda x, y, why: pointed.append((x, y, why)), confirm=ask, **hooks)
    a = ScreenAgent(model, shot, control or FakeControl(), h, language="Hindi", settle_s=0)
    return a, model, pointed, asked


# ------------------------------------------------------------ parsing
def test_parse_action_reads_json_inside_prose():
    act = parse_action('Sure.\n{"action": "click", "x": 12, "y": 30, "why": "फ़ाइल मेनू"}')
    assert (act.action, act.x, act.y, act.why) == ("click", 12, 30, "फ़ाइल मेनू")


@pytest.mark.parametrize("bad", ["no json", '{"action": "fly"}', '{"action": "click"}',
                                 '{"action": "type"}', '{"action": "key"}'])
def test_parse_action_rejects_bad_steps(bad):
    with pytest.raises(ValueError):
        parse_action(bad)


def test_key_codes():
    assert key_codes("ctrl+s") == [0x11, ord("S")]
    assert key_codes("Alt + F4") == [0x12, 0x73]
    with pytest.raises(ValueError):
        key_codes("ctrl+banana")


# ------------------------------------------------------------ the loop
def test_clicks_are_scaled_to_the_screen_and_shown_first():
    control = FakeControl()
    a, model, pointed, _ = agent([
        {"action": "click", "x": 100, "y": 50, "why": "Notepad खोलो"},
        {"action": "type", "text": "मैं फ्लितली हूँ", "why": "लिखो"},
        {"action": "key", "keys": "ctrl+s", "why": "सेव"},
        {"action": "done", "summary": "लिख दिया"},
    ], control)
    assert a.run("Notepad में लिखो") == "लिख दिया"
    assert pointed == [(210, 100, "Notepad खोलो")]  # 100*2 + 10 left offset, 50*2
    assert control.calls == [("click", 210, 100, "left", 1), ("type", "मैं फ्लितली हूँ"), ("key", "ctrl+s")]
    first = model.seen[0]
    assert first[1].images == [b"\x89PNG fake"]  # the model saw the screenshot
    assert "Never do these" in first[0].content
    # the goal and language ride in the first user turn, so the system prompt is the same for every task
    assert "Hindi" in first[1].content and "Notepad में लिखो" in first[1].content
    assert "Notepad में लिखो" not in first[0].content and "Hindi" not in first[0].content


def test_risky_step_waits_for_yes():
    control = FakeControl()
    a, _, _, asked = agent([{"action": "click", "x": 5, "y": 5, "why": "Send दबाओ", "risky": True}],
                           control, confirm=lambda q: False)
    result = a.run("mail bhejo")
    assert asked == ["Send दबाओ"] and control.calls == []
    assert "said no" in result


def test_yes_to_a_risky_step_clicks_even_if_the_mouse_moved_to_answer():
    control = FakeControl(cursor_after=(900, 900))
    a, _, _, asked = agent([
        {"action": "click", "x": 5, "y": 5, "why": "open"},
        {"action": "click", "x": 50, "y": 5, "why": "Send", "risky": True},
        {"action": "done", "summary": "sent"},
    ], control)
    control.cursor_after = None
    assert a.run("send") == "sent"
    assert asked == ["Send"] and len(control.calls) == 2


def test_moving_the_mouse_pauses_and_a_stop_then_ends_it():
    control, stop = FakeControl(cursor_after=(900, 900)), []
    a, _, _, _ = agent([
        {"action": "click", "x": 5, "y": 5, "why": "one"},
        {"action": "click", "x": 50, "y": 5, "why": "two"},
    ], control, stopped=lambda: bool(stop))
    a.hooks.log = lambda line: stop.append(line) if "you have the mouse" in line else None
    assert a.run("x") == "stopped by the user"
    assert len(control.calls) == 1  # the second click never happened


def test_stop_and_bad_answers_end_the_run():
    a, _, _, _ = agent([{"action": "click", "x": 1, "y": 1}], stopped=lambda: True)
    assert a.run("x") == "stopped by the user"
    a, _, _, _ = agent(["nonsense", "still nonsense", '{"action": "jump"}'])
    assert "could not continue" in a.run("x")


def test_fail_is_reported():
    a, _, _, _ = agent([{"action": "fail", "summary": "password needed"}])
    assert "password needed" in a.run("login")


# ------------------------------------------------------------ choosing the seeing model
def _cfg(monkeypatch, **keys):
    for name, value in keys.items():
        monkeypatch.setenv(name, value)
    return load(None)


def test_screen_model_prefers_claude_then_gemini(monkeypatch):
    assert _cfg(monkeypatch, SARVAM_API_KEY="s", CLAUDE_API_KEY="c").screen_spec() == "anthropic:claude-haiku-5-5"
    monkeypatch.delenv("CLAUDE_API_KEY")
    assert _cfg(monkeypatch, GEMINI_API_KEY="g").screen_spec().startswith("gemini:")


def test_sarvam_alone_cannot_see(monkeypatch):
    with pytest.raises(ConfigError, match="needs a model that can see"):
        _cfg(monkeypatch, SARVAM_API_KEY="s").screen_spec()


def test_any_seeing_model_can_be_chosen(monkeypatch):
    cfg = load(None, screen="openai:gpt-5.1")
    assert cfg.screen_spec() == "openai:gpt-5.1"
    cfg = load(None, provider="ollama:qwen3-vl")
    assert cfg.screen_spec() == "ollama:qwen3-vl"  # the main model, when its API takes images


def test_gui_explains_when_the_screen_cannot_be_used(monkeypatch):
    from flitli.screen.setup import make_gui

    gui = make_gui(_cfg(monkeypatch, SARVAM_API_KEY="s"), "hi", confirm=lambda q: False)
    said = gui("type in Notepad")
    # a Mac has a control list but no permission to read it there: it stops before any click
    assert "can't run" in said or (sys.platform == "darwin" and "accessibility access unavailable" in said)


def test_agent_prompt_mentions_the_screen_agent_only_when_on():
    on = system_prompt("hi", {}, False, "", ".", has_screen=True)
    off = system_prompt("hi", {}, False, "", ".", has_screen=False)
    assert GUI_ON.split()[0] in on and "No screen agent" in off and "No screen agent" not in on


# ------------------------------------------------------------ screenshots reach each API
def test_adapters_send_screenshots():
    msgs = [Message("system", "s"), Message("user", "look", images=[b"png"])]  # unknown bytes: labelled PNG
    a = Anthropic("m", "k", "u").payload(msgs, 10)["messages"][0]["content"]
    assert a[0]["type"] == "image" and a[0]["source"]["data"] == "cG5n" and a[1] == {"type": "text", "text": "look"}
    o = OpenAIChat("m", "k", "u").payload(msgs, 10)["messages"][1]["content"]
    assert o[1]["image_url"]["url"] == "data:image/png;base64,cG5n"
    g = Gemini("m", "k", "u").payload(msgs, 10)["contents"][0]["parts"]
    assert g[0]["inline_data"]["data"] == "cG5n" and g[1] == {"text": "look"}
    text_only = Anthropic("m", "k", "u").payload([Message("user", "a"), Message("user", "b")], 10)
    assert text_only["messages"] == [{"role": "user", "content": "a\n\nb"}]  # unchanged without images


# ------------------------------------------------------------ live view and streamed steps
from flitli.screen.agent import ActionStream  # noqa: E402
from flitli.screen.watch import Watcher, changed, fingerprint  # noqa: E402


def test_action_stream_finds_steps_as_they_arrive():
    text = '{"actions": [{"action": "click", "x": 1, "y": 2, "why": "a {b}"}, {"action": "key", "keys": "enter"}]}'
    s = ActionStream()
    got = [d["action"] for i in range(0, len(text), 7) for d in s.feed(text[i:i + 7])]
    assert got == ["click", "key"]


class Streaming:
    """A model that writes its answer in pieces and records what was done meanwhile."""

    def __init__(self, control, answers):
        self.control, self.answers, self.done_when = control, list(answers), []

    async def stream(self, messages, max_tokens=0):
        text = self.answers.pop(0)
        for i in range(0, len(text), 5):
            self.done_when.append(len(self.control.calls))
            yield text[i:i + 5]


def test_steps_run_while_the_model_is_still_writing():
    c = FakeControl()
    batch = json.dumps({"actions": [
        {"action": "click", "x": 10, "y": 10, "why": "open"},
        {"action": "type", "text": "namaste", "why": "write"},
        {"action": "done", "summary": "too early"},  # ignored: done only after looking again
    ]})
    model = Streaming(c, [batch, json.dumps({"action": "done", "summary": "written"})])
    a = ScreenAgent(model, shot, c, ScreenHooks(), settle_s=0)
    assert a.run("write namaste") == "written"
    assert c.calls == [("click", 30, 20, "left", 1), ("type", "namaste")]
    assert 0 < model.done_when.index(1) < len(model.done_when) - 1  # the click ran mid-answer


def frames(*colours):
    from PIL import Image

    queue = [Image.new("RGB", (200, 100), c) for c in colours]
    return lambda: (queue.pop(0) if len(queue) > 1 else queue[0], 0, 0)


def test_watcher_spots_change_and_settles():
    from PIL import Image

    black, white = Image.new("RGB", (80, 50), "black"), Image.new("RGB", (80, 50), "white")
    assert changed(fingerprint(black), fingerprint(black)) == 0
    assert changed(fingerprint(black), fingerprint(white)) == 1
    w = Watcher(frames("black", "white", "white"), fps=50)
    w.capture()
    assert w.settle(timeout=2, quiet=0.05)
    assert w.signature() == fingerprint(Image.new("RGB", (200, 100), "white"))
    shot = w.look()
    assert shot.image.startswith(b"\xff\xd8\xff") and (shot.width, shot.scale) == (200, 1.0)  # JPEG by default


def test_a_step_that_changed_nothing_is_noted():
    c = FakeControl()
    model = Fake(replies=[json.dumps({"action": "click", "x": 1, "y": 1, "why": "try"}),
                          json.dumps({"action": "done", "summary": "ok"})])
    w = Watcher(frames("black"), fps=50)
    a = ScreenAgent(model, shot, c, ScreenHooks(), watcher=w)
    a.watcher.settle = lambda: True  # the screen is already still
    assert a.run("x") == "ok"
    assert "(the screen did not change)" in model.seen[1][1].content


# ------------------------------------------------------------ show events
def test_show_events_in_order():
    events = []
    a, _, _, _ = agent([
        {"action": "click", "x": 100, "y": 50, "why": "open"},
        {"action": "type", "text": "hi", "why": "write"},
        {"action": "key", "keys": "ctrl+s", "why": "save"},
        {"action": "done", "summary": "ok"},
    ], show=events.append)
    a.run("x")
    assert [e["kind"] for e in events] == ["step", "click", "step", "type", "type", "step", "key"]
    assert events[0] == {"kind": "step", "n": 1, "action": "click", "why": "open"}
    assert (events[1]["x"], events[1]["y"], events[1]["button"], events[1]["times"]) == (210, 100, "left", 1)
    assert events[2]["n"] == 2
    assert events[4] == {"kind": "type", "text": "hi", "shown": 2}
    assert events[6] == {"kind": "key", "keys": "ctrl+s"}


def test_typing_stops_when_stopped_flips():
    events, flag = [], {"stop": False}

    def show(e):
        events.append(e)
        if e["kind"] == "type" and e["shown"] == 2:
            flag["stop"] = True

    a, _, _, _ = agent([{"action": "type", "text": "hello", "why": "w"}],
                       show=show, stopped=lambda: flag["stop"])
    a.run("x")
    assert [e["shown"] for e in events if e["kind"] == "type"] == [1, 2]


def test_caret_is_pointed_at_before_typing():
    class Caret(FakeControl):
        def caret(self):
            return (300, 400)

    a, _, pointed, _ = agent([{"action": "type", "text": "x", "why": "write"},
                              {"action": "done", "summary": "ok"}], Caret())
    a.run("x")
    assert pointed == [(300, 400, "write")]


# ------------------------------------------------------------ reflexes and the control list
from flitli.screen.reflex import match  # noqa: E402
from flitli.screen.elements import Snapshot, pick  # noqa: E402


@pytest.mark.parametrize("said,kind,value", [
    ("scroll down", "scroll", -5), ("neeche scroll karo", "scroll", -5), ("Scroll up please", "scroll", 5),
    ("upar", "scroll", 5), ("press ctrl+s", "key", "ctrl+s"), ("ctrl s dabao", "key", "ctrl+s"),
    ("enter dabao", "key", "enter"),
])
def test_reflexes(said, kind, value):
    r = match(said)
    assert r.kind == kind and (r.amount if kind == "scroll" else r.keys) == value


@pytest.mark.parametrize("said", ["press alt+f4", "delete dabao", "scroll the page to the comments section please",
                                  "notepad kholo aur likho namaste", ""])
def test_no_reflex_for_real_tasks_or_risky_keys(said):
    assert match(said) is None


def raw(kind, name, box, **kw):
    return {"kind": kind, "name": name, "box": box, **kw}


def test_pick_keeps_visible_controls_in_reading_order():
    items = pick([
        raw("Button", "Save", (800, 50, 60, 24)),
        raw("Edit", "Search", (100, 50, 300, 28), focused=True, value="hi"),
        raw("Pane", "", (0, 0, 1000, 800)),  # not actionable
        raw("Button", "Hidden", (10, 10, 50, 20), offscreen=True),
        raw("Edit", "Password", (100, 120, 200, 28), password=True, value="secret"),
    ])
    assert [(e.id, e.name) for e in items] == [(1, "Search"), (2, "Save"), (3, "Password")]
    assert items[0].focused and items[0].value == "hi" and items[2].value == ""  # passwords are never read
    text = Snapshot("Notepad", items).to_text()
    assert '#2 Button "Save" @(830,62)' in text and "secret" not in text


class FakeReader:
    def __init__(self, snap):
        self.snap = snap

    def snapshot(self):
        return self.snap


def test_click_by_number_without_a_screenshot():
    items = pick([raw(k, f"{k} {i}", (100 * i, 40, 80, 30)) for i, k in enumerate(["Button"] * 6, 1)])
    c = FakeControl()
    model = Fake(replies=[json.dumps({"action": "click", "target": 3, "why": "press it"}),
                          json.dumps({"action": "done", "summary": "ok"})])
    a = ScreenAgent(model, shot, c, ScreenHooks(), settle_s=0, reader_factory=lambda: FakeReader(Snapshot("App", items)))
    assert a.run("press button 3") == "ok"
    assert c.calls == [("click", 340, 55, "left", 1)]  # the centre of #3, in screen pixels
    first = model.seen[0][1]
    assert first.images == [] and '"3":"Button 3"' in first.content and "@(" not in first.content


def test_numbered_target_changed_during_confirmation_gets_a_fresh_plan():
    original = Snapshot("Inbox", pick([raw("Button", "Send", (100, 40, 80, 30))]))
    changed = Snapshot("Inbox", pick([raw("Button", "Delete", (100, 40, 80, 30))]))
    reader = FakeReader(original)
    c, asked = FakeControl(), []

    def confirm(question):
        asked.append(question)
        reader.snap = changed
        return True

    a, model, _, _ = agent([
        {"actions": [{"action": "click", "target": 1, "why": "Send"}, {"action": "key", "keys": "enter"}]},
        {"action": "fail", "summary": "Send unavailable"},
    ], c, confirm=confirm)
    a.reader_factory = lambda: reader
    assert "Send unavailable" in a.run("send it")
    assert asked == ["Send"] and c.calls == []
    assert "proposed step did not run" in model.seen[1][1].content
    assert '"button":{"1":"Delete"}' in model.seen[1][1].content


def test_numbered_target_change_replans_at_most_twice():
    original = Snapshot("App", pick([raw("Button", "Next", (100, 40, 80, 30))]))
    changed = Snapshot("App", pick([raw("Button", "Next", (200, 40, 80, 30))]))
    reader = FakeReader(original)

    def move_target(x, y, why):
        reader.snap = changed if reader.snap is original else original

    model = Fake(replies=[json.dumps({"action": "click", "target": 1})] * 4)
    c = FakeControl()
    a = ScreenAgent(model, shot, c, ScreenHooks(point=move_target), settle_s=0, reader_factory=lambda: reader)
    assert "could not continue" in a.run("next")
    assert len(model.seen) == 3 and c.calls == []


def test_uncertain_risky_click_is_not_repeated():
    c = FakeControl()
    model = Fake(replies=[json.dumps({"actions": [{"action": "click", "x": 1, "y": 1, "risky": True},
                                                  {"action": "click", "x": 1, "y": 1, "risky": True}]})])
    w = Watcher(frames("black"), fps=50)
    a = ScreenAgent(model, shot, c, ScreenHooks(confirm=lambda _: True), watcher=w)
    w.settle = lambda: True
    assert "outcome could not be verified" in a.run("send it")
    assert len(c.calls) == 1


def test_look_gets_a_screenshot_next_turn():
    items = pick([raw("Button", f"B{i}", (100 * i, 40, 80, 30)) for i in range(1, 7)])
    model = Fake(replies=[json.dumps({"action": "look"}), json.dumps({"action": "done", "summary": "ok"})])
    a = ScreenAgent(model, shot, FakeControl(), ScreenHooks(), settle_s=0,
                    reader_factory=lambda: FakeReader(Snapshot("App", items)))
    assert a.run("x") == "ok"
    assert model.seen[0][1].images == [] and model.seen[1][1].images == [shot().image]


def test_unknown_target_is_reported_not_clicked():
    items = pick([raw("Button", f"B{i}", (100 * i, 40, 80, 30)) for i in range(1, 7)])
    c = FakeControl()
    model = Fake(replies=[json.dumps({"action": "click", "target": 99}), json.dumps({"action": "done", "summary": "ok"})])
    a = ScreenAgent(model, shot, c, ScreenHooks(), settle_s=0, reader_factory=lambda: FakeReader(Snapshot("App", items)))
    assert a.run("x") == "ok" and c.calls == []
    second = model.seen[1][1]  # the whole JSON again, not a picture
    assert "no control #99" in second.content and '"6":"B6"' in second.content and second.images == []


def test_claude_is_the_first_choice_for_brain_and_screen(monkeypatch):
    for env in ("SARVAM_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "ANTHROPIC_API_KEY", "CLAUDE_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setenv("CLAUDE_API_KEY", "x")
    cfg = load()
    assert cfg.model_spec() == "anthropic:claude-haiku-5-5" and cfg.screen_spec() == "anthropic:claude-haiku-5-5"


# ------------------------------------------------------------ careful with the person's things
class AppControl(FakeControl):
    def open_app(self, name):
        self.calls.append(("open", name))

    def focus(self, name):
        self.calls.append(("focus", name))
        return name


def careful(replies, windows, confirm=lambda q: True):
    items = pick([raw("Button", f"B{i}", (100 * i, 40, 80, 30)) for i in range(1, 7)])
    snap = Snapshot("Terminal", items, windows)
    c, asked = AppControl(), []

    def ask(q):
        asked.append(q)
        return confirm(q)

    model = Fake(replies=[json.dumps(r) for r in replies])
    a = ScreenAgent(model, shot, c, ScreenHooks(confirm=ask), settle_s=0, reader_factory=lambda: FakeReader(snap))
    return a, c, asked, model


def test_open_asks_once_then_opens_once():
    a, c, asked, _ = careful([{"action": "open", "app": "notepad"}, {"action": "open", "app": "notepad"},
                              {"action": "done", "summary": "ok"}], windows=["Downloads"])
    assert a.run("open notepad") == "ok"
    assert len(asked) == 1 and c.calls == [("open", "notepad"), ("open", "notepad")]


def test_open_reuses_an_app_that_is_already_open():
    a, c, asked, _ = careful([{"action": "open", "app": "notepad"}, {"action": "done", "summary": "ok"}],
                             windows=["notes.txt - Notepad", "Downloads"])
    assert a.run("open notepad") == "ok"
    assert asked == [] and c.calls == [("focus", "notes.txt - Notepad")]


def test_saying_no_to_opening_stops():
    a, c, asked, _ = careful([{"action": "open", "app": "notepad"}], windows=[], confirm=lambda q: False)
    assert "said no" in a.run("open notepad") and c.calls == []


@pytest.mark.parametrize("bad", ["notepad & del *", "", "c:\\x\\y.exe; rm"])
def test_open_takes_only_plain_names(bad):
    with pytest.raises(ValueError):
        parse_action(json.dumps({"action": "open", "app": bad}))


def test_prompt_and_controls_tell_the_model_to_be_careful():
    a, _, _, model = careful([{"action": "done", "summary": "ok"}], windows=["notes.txt - Notepad"])
    a.run("type hello")
    system, user = model.seen[0][0].content, model.seen[0][1].content
    assert "never open a second copy" in system and "Never close windows" in system and "Ctrl+N" in system
    assert '"open":["notes.txt - Notepad"]' in user


def test_dry_run_plans_three_steps_without_mouse_or_keyboard():
    class StrictControl:
        def click(self, *a, **kw):
            raise AssertionError("click must not be called in dry-run")

        def type_text(self, *a, **kw):
            raise AssertionError("type_text must not be called in dry-run")

        def press(self, *a, **kw):
            raise AssertionError("press must not be called in dry-run")

        def scroll(self, *a, **kw):
            raise AssertionError("scroll must not be called in dry-run")

        def cursor(self):
            return (0, 0)

    items = pick([raw("Button", "Save", (100, 40, 80, 30)), raw("Edit", "Name", (100, 90, 120, 30))])
    snap = Snapshot("Editor", items)
    printed, shown = [], []
    replies = [
        json.dumps({"actions": [
            {"action": "type", "target": 2, "text": "notes.txt", "why": "enter filename"},
            {"action": "click", "target": 1, "why": "save file"},
            {"action": "key", "keys": "enter", "why": "confirm"},
        ]}),
        json.dumps({"action": "done", "summary": "ready"}),
    ]
    a = ScreenAgent(
        Fake(replies=replies),
        shot,
        StrictControl(),
        ScreenHooks(show=shown.append),
        settle_s=0,
        reader_factory=lambda: FakeReader(snap),
        dry_run=True,
        printer=printed.append,
    )
    out = a.run("save notes")
    assert len(printed) == 1
    assert "1. type #2 Edit Name" in out
    assert "2. click #1 Button Save" in out
    assert "3. key enter" in out
    plan_events = [e for e in shown if e.get("kind") == "plan"]
    assert len(plan_events) == 3
    assert plan_events[1]["box"] == (100, 40, 80, 30)


def test_dry_run_plans_reflex_without_running(monkeypatch, tmp_path):
    import sys
    from unittest.mock import Mock

    from flitli import live
    from flitli.config import load
    from flitli.live import Live
    from flitli.screen import control

    class ForbiddenWindows:
        def cursor(self):
            raise AssertionError("cursor must not be called in dry-run")

        def scroll(self, *a, **kw):
            raise AssertionError("scroll must not be called in dry-run")

        def press(self, *a, **kw):
            raise AssertionError("press must not be called in dry-run")

    monkeypatch.setattr(control, "Windows", ForbiddenWindows)
    events = []
    lv = Live(load(None, provider="fake"), events.append, speak=False, cwd=str(tmp_path), dry_run=True)
    # Exercise the Windows-only reflex without changing the platform for other modules.
    monkeypatch.setattr(live, "sys", Mock(wraps=sys, platform="win32"))
    lv.work(text="scroll down")
    assert any(e[0] == "show" and e[1].get("kind") == "plan" for e in events)
    assert last_state(events)[:2] == ("state", "done") and "Dry run:" in last_state(events)[2]


def test_guard_can_only_make_steps_stricter(monkeypatch):
    import asyncio
    import time

    from flitli.config import load
    from flitli.screen import guard

    assert guard.combine(False, guard.Verdict("ask", "delete")).decision == "ask"
    assert guard.combine(False, guard.Verdict("block", "secret")).decision == "block"
    assert guard.combine(True, guard.Verdict("allow")).decision == "ask"
    assert guard.combine(True, guard.Verdict("block", "secret")).decision == "block"

    # Optional model second opinion can escalate allow -> ask, never loosen ask -> allow.
    loosen_model = Fake(replies=['{"decision": "allow", "reason": "ok"}'])
    rg = guard.RiskGuard(model=loosen_model, enabled=True)
    assert asyncio.run(rg.check(parse_action('{"action": "click", "x": 1, "y": 1, "why": "Delete item"}'))).decision == "ask"

    strict_model = Fake(replies=['{"decision": "block", "reason": "risky target"}'])
    rg_strict = guard.RiskGuard(model=strict_model, enabled=True)
    assert asyncio.run(rg_strict.check(parse_action('{"action": "click", "x": 1, "y": 1, "why": "Open folder"}'))).decision == "block"

    # Rules-only mode runs well under 50 ms per step.
    act = parse_action('{"action": "click", "x": 1, "y": 1, "why": "Open menu"}')
    t0 = time.perf_counter()
    for _ in range(100):
        guard.check_rules(act, "Button Open")
    assert ((time.perf_counter() - t0) / 100) * 1000 < 50.0

    # Config switch is on by default and can be toggled off.
    assert load().screen_guard is True
    monkeypatch.setenv("FLITLI_SCREEN_GUARD", "0")
    assert load().screen_guard is False


def test_guard_delete_button_waits_for_confirm_and_blocks_passwords():
    items = pick([raw("Button", "Delete", (100, 40, 80, 30)), raw("Edit", "Password", (200, 40, 80, 30))])
    snap = Snapshot("Settings", items)

    # Even when the main model omits risky=true, clicking Delete button must ask first.
    c, asked = FakeControl(), []
    model = Fake(replies=[json.dumps({"action": "click", "target": 1, "why": "remove entry"})])
    a = ScreenAgent(model, shot, c, ScreenHooks(confirm=lambda q: asked.append(q) or False),
                    settle_s=0, reader_factory=lambda: FakeReader(snap))
    out = a.run("delete entry")
    assert "said no" in out and asked == ["remove entry"] and c.calls == []

    # Typing into Password or pressing shift+delete is blocked outright without confirming or clicking.
    c2, asked2 = FakeControl(), []
    model2 = Fake(replies=[json.dumps({"action": "type", "target": 2, "text": "hunter2", "why": "fill field"})])
    a2 = ScreenAgent(model2, shot, c2, ScreenHooks(confirm=lambda q: asked2.append(q) or True),
                     settle_s=0, reader_factory=lambda: FakeReader(snap))
    out2 = a2.run("sign in")
    assert "blocked by safety guard" in out2 and asked2 == [] and c2.calls == []


def test_agent_prompt_announces_first_and_shows_programs_in_vs_code():
    text = system_prompt("gu", {}, False, "", ".")
    assert "Begin your first reply with one short say" in text
    assert 'app vscode -n' in text and 'start "file"' in text
    assert "Gujarati" in text
    unknown = system_prompt("", {}, False, "", ".")
    assert "same script" in unknown
    assert "English when it is in English" in unknown


def test_password_fields_are_blacked_out_before_model_upload(tmp_path):
    import io
    from PIL import Image

    img = Image.new("RGB", (200, 120), (240, 240, 240))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    bright_shot = Shot(buf.getvalue(), 200, 120, 1.0)

    # a page that lists almost nothing, so a picture is needed
    items = pick([raw("Edit", "Password", (20, 30, 80, 25), password=True, value="hunter2"), raw("Document", "", (0, 60, 200, 60))])
    assert items[0].value == "" and items[0].password is True
    snap = Snapshot("Sign in", items)
    shown = []
    debug_dir = tmp_path / "debug"
    model = Fake(replies=[json.dumps({"action": "done", "summary": "ok"})])
    a = ScreenAgent(model, lambda: bright_shot, FakeControl(), ScreenHooks(show=shown.append),
                    settle_s=0, reader_factory=lambda: FakeReader(snap),
                    screen_debug=False, debug_dir=str(debug_dir))
    assert a.run("sign in") == "ok"
    assert not debug_dir.exists()

    sent_png = model.seen[0][1].images[0]
    with Image.open(io.BytesIO(sent_png)) as sent:
        assert sent.getpixel((50, 42)) == (0, 0, 0)  # inside password box: blacked out
        assert sent.getpixel((5, 5)) == (240, 240, 240)  # outside password box: unchanged
    assert any(e.get("kind") == "privacy" and "Blacked out" in e.get("note", "") for e in shown)

    # When screen_debug=True, save only the already-redacted screenshot.
    model2 = Fake(replies=[json.dumps({"action": "done", "summary": "ok"})])
    a2 = ScreenAgent(model2, lambda: bright_shot, FakeControl(), ScreenHooks(),
                     settle_s=0, reader_factory=lambda: FakeReader(snap),
                     screen_debug=True, debug_dir=str(debug_dir))
    assert a2.run("sign in") == "ok"
    saved = list(debug_dir.glob("*.png"))
    assert len(saved) == 1
    with Image.open(saved[0]) as dbg:
        assert dbg.getpixel((50, 42)) == (0, 0, 0)


def test_private_app_sends_no_screenshot_and_watch_redacts(monkeypatch):
    from PIL import Image

    from flitli.config import load
    from flitli.screen.watch import Watcher

    monkeypatch.setenv("FLITLI_PRIVATE_APPS", "MyBank, SecretChat")
    cfg = load()
    assert cfg.private_apps == ("MyBank", "SecretChat") and cfg.screen_debug is False

    items = pick([raw("Button", "Balance", (20, 30, 80, 25))])  # not useful (< 5 items), would normally take shot
    snap = Snapshot("MyBank - Accounts", items)
    shown = []
    model = Fake(replies=[json.dumps({"action": "done", "summary": "ok"})])
    a = ScreenAgent(model, shot, FakeControl(), ScreenHooks(show=shown.append),
                    settle_s=0, reader_factory=lambda: FakeReader(snap), private_apps=cfg.private_apps)
    assert a.run("check balance") == "ok"
    assert model.seen[0][1].images == []
    assert "Screenshot hidden" in model.seen[0][1].content
    assert any(e.get("kind") == "privacy" and "Screenshot hidden" in e.get("note", "") for e in shown)

    w = Watcher(grab=lambda: (Image.new("RGB", (100, 80), (200, 100, 50)), 0, 0))
    w.capture()
    redacted = w.look(encode=True, redact_boxes=[(10, 10, 30, 20)])
    import io

    with Image.open(io.BytesIO(redacted.image)) as img:  # JPEG: close to the colours, not exact
        assert max(img.getpixel((20, 20))) < 12
        assert all(abs(a - b) < 12 for a, b in zip(img.getpixel((2, 2)), (200, 100, 50)))
    png = Watcher(grab=lambda: (Image.new("RGB", (100, 80), (200, 100, 50)), 0, 0), fmt="png")
    png.capture()
    with Image.open(io.BytesIO(png.look(encode=True, redact_boxes=[(10, 10, 30, 20)]).image)) as img:
        assert img.getpixel((20, 20)) == (0, 0, 0)
        assert img.getpixel((2, 2)) == (200, 100, 50)


def test_snap_none_fails_closed_and_normal_app_capture_and_failures(tmp_path):
    from flitli.screen.redact import redact_shot

    # Direct redact_shot(shot, None) fails closed instead of returning unredacted bytes.
    hidden, note = redact_shot(shot(), None)
    assert hidden.image == b"" and "Screenshot hidden" in note

    # When reader_factory fails / returns snap=None with a private front title, no screenshot is taken or uploaded.
    shots_taken = []
    shown = []
    model = Fake(replies=[json.dumps({"action": "done", "summary": "ok"})])
    a_priv = ScreenAgent(
        model, lambda: shots_taken.append(1) or shot(), FakeControl(), ScreenHooks(show=shown.append),
        settle_s=0, reader_factory=lambda: FakeReader(None), front_title=lambda: "1Password Vault",
    )
    assert a_priv.run("check vault") == "ok"
    assert shots_taken == [] and model.seen[0][1].images == []
    assert any(e.get("kind") == "privacy" and "1password" in e.get("note", "") for e in shown)

    # Even without a matching title, configured reader returning snap=None fails closed and never writes debug PNGs.
    dbg = tmp_path / "dbg"
    model2 = Fake(replies=[json.dumps({"action": "done", "summary": "ok"})])
    a_fail = ScreenAgent(
        model2, lambda: shots_taken.append(1) or shot(), FakeControl(), ScreenHooks(),
        settle_s=0, reader_factory=lambda: FakeReader(None), front_title=lambda: "",
        screen_debug=True, debug_dir=str(dbg),
    )
    assert a_fail.run("inspect screen") == "ok"
    assert shots_taken == [] and model2.seen[0][1].images == [] and not dbg.exists()

    # Screenshot capture failure (raising or empty bytes) does not crash or upload empty bytes.
    items = pick([raw("Button", "OK", (10, 10, 40, 20)), raw("Document", "", (0, 60, 200, 60))])
    normal_snap = Snapshot("Notepad", items)
    model3 = Fake(replies=[json.dumps({"action": "done", "summary": "ok"})])
    a_err = ScreenAgent(
        model3, lambda: (_ for _ in ()).throw(RuntimeError("mss failed")), FakeControl(), ScreenHooks(),
        settle_s=0, reader_factory=lambda: FakeReader(normal_snap),
    )
    assert a_err.run("edit note") == "ok" and model3.seen[0][1].images == []

    # A page that lists almost none of its controls, in a normal app, sends the screenshot.
    model4 = Fake(replies=[json.dumps({"action": "done", "summary": "ok"})])
    a_ok = ScreenAgent(
        model4, shot, FakeControl(), ScreenHooks(),
        settle_s=0, reader_factory=lambda: FakeReader(normal_snap),
    )
    assert a_ok.run("edit note") == "ok" and model4.seen[0][1].images == [b"\x89PNG fake"]


# ------------------------------------------------------------ JPEG screenshots (#115)
JPEG = b"\xff\xd8\xff\xe0 fake"
PNG = b"\x89PNG\r\n\x1a\n fake"


def test_adapters_label_jpeg_and_png_screenshots():
    for data, mime in ((JPEG, "image/jpeg"), (PNG, "image/png")):
        msgs = [Message("system", "s"), Message("user", "look", images=[data])]
        a = Anthropic("m", "k", "u").payload(msgs, 10)["messages"][0]["content"]
        assert a[0]["source"]["media_type"] == mime
        o = OpenAIChat("m", "k", "u").payload(msgs, 10)["messages"][1]["content"]
        assert o[1]["image_url"]["url"].startswith(f"data:{mime};base64,")
        g = Gemini("m", "k", "u").payload(msgs, 10)["contents"][0]["parts"]
        assert g[0]["inline_data"]["mime_type"] == mime


def test_screenshot_format_setting(tmp_path, monkeypatch):
    missing = tmp_path / "none.toml"
    assert load(missing).screenshot_format == "jpeg"
    monkeypatch.setenv("FLITLI_SCREENSHOT_FORMAT", "PNG")
    assert load(missing).screenshot_format == "png"
    monkeypatch.setenv("FLITLI_SCREENSHOT_FORMAT", "jpg")
    assert load(missing).screenshot_format == "jpeg"
    monkeypatch.delenv("FLITLI_SCREENSHOT_FORMAT")
    file = tmp_path / "config.toml"
    file.write_text('screenshot_format = "png"\n', encoding="utf-8")
    assert load(file).screenshot_format == "png"
    file.write_text('screenshot_format = "gif"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="jpeg or png"):
        load(file)


def test_watcher_encodes_jpeg_by_default_and_png_when_asked():
    from PIL import Image

    from flitli.screen.capture import image_format
    from flitli.screen.watch import Watcher

    def grab():
        return Image.new("RGB", (2560, 1440), (30, 120, 200)), 0, 0

    jpeg, png = Watcher(grab=grab), Watcher(grab=grab, fmt="png")
    for w in (jpeg, png):
        w.capture()
    j, p = jpeg.look(), png.look()
    assert image_format(j.image) == "jpeg" and j.ext == "jpg"
    assert image_format(p.image) == "png" and p.ext == "png"
    assert (j.width, j.height, j.scale) == (p.width, p.height, p.scale) == (1280, 720, 2.0)  # 1280 px limit kept


def test_password_boxes_are_blacked_out_before_encoding(monkeypatch):
    """With the live watcher, the agent passes the password boxes to the
    watcher, which blacks them out on the raw frame and encodes once."""
    import io

    from PIL import Image

    from flitli.screen import capture, redact, watch

    encoded = []
    real = capture.encode_image

    def spy(img, fmt="jpeg", quality=capture.JPEG_QUALITY):
        encoded.append((img.getpixel((50, 42)), fmt))
        return real(img, fmt, quality)

    monkeypatch.setattr(watch, "encode_image", spy)
    monkeypatch.setattr(redact, "redact_image", lambda *a, **k: pytest.fail("no decode and re-encode needed"))
    w = watch.Watcher(grab=lambda: (Image.new("RGB", (200, 120), (240, 240, 240)), 0, 0))
    items = pick([raw("Edit", "Password", (20, 30, 80, 25), password=True), raw("Document", "", (0, 60, 200, 60))])
    shown = []
    model = Fake(replies=[json.dumps({"action": "done", "summary": "ok"})])
    a = ScreenAgent(model, shot, FakeControl(), ScreenHooks(show=shown.append), watcher=w,
                    reader_factory=lambda: FakeReader(Snapshot("Sign in", items)))
    assert a.run("sign in") == "ok"
    assert encoded == [((0, 0, 0), "jpeg")]  # black before the encoder saw the picture
    sent = model.seen[0][1].images[0]
    assert sent[:3] == b"\xff\xd8\xff"
    with Image.open(io.BytesIO(sent)) as img:
        assert max(img.getpixel((50, 42))) < 12 and min(img.getpixel((5, 5))) > 228
    assert any(e.get("kind") == "privacy" and "Blacked out 1 password field" in e.get("note", "") for e in shown)


def test_redact_image_keeps_the_format():
    import io

    from PIL import Image

    from flitli.screen.capture import encode_image, image_format
    from flitli.screen.redact import redact_image

    img = Image.new("RGB", (100, 60), (240, 240, 240))
    for fmt in ("jpeg", "png"):
        out, count = redact_image(encode_image(img, fmt), [(10, 10, 20, 20)])
        assert count == 1 and image_format(out) == fmt
        with Image.open(io.BytesIO(out)) as back:
            assert max(back.getpixel((20, 20))) < 12


# ------------------------------------------------------------ expected results: plan a screen, check each step locally
def _press_changes(reader, after):
    class Control(FakeControl):
        def press(self, keys):
            super().press(keys)
            reader.snap = after
    return Control()


def test_a_step_whose_expected_words_show_lets_the_batch_go_on():
    editor = Snapshot("notes - Notepad", pick([raw("Edit", "Text editor", (10, 40, 800, 400))]))
    save_as = Snapshot("Save As", pick([raw("Edit", "File name", (10, 40, 300, 30)), raw("Button", "Save", (320, 40, 80, 30))]))
    reader = FakeReader(editor)
    c = _press_changes(reader, save_as)
    a, model, _, _ = agent([
        {"actions": [{"action": "key", "keys": "ctrl+s", "expect": "Save As", "why": "save"},
                     {"action": "type", "text": "notes", "why": "name it"}]},
        {"action": "done", "summary": "saved"},
    ], c)
    a.reader_factory = lambda: reader
    assert a.run("save it") == "saved"
    assert ("key", "ctrl+s") in c.calls and ("type", "notes") in c.calls  # both steps ran from one answer
    assert len(model.seen) == 2


def test_a_missing_expected_result_skips_the_rest_and_shows_the_screen():
    editor = Snapshot("notes - Notepad", pick([raw("Edit", "Text editor", (10, 40, 800, 400))]))
    popup = Snapshot("notes - Notepad", pick([raw("Text", "You don't have permission to save here", (10, 40, 300, 30)),
                                               raw("Button", "OK", (320, 40, 80, 30))]))
    reader = FakeReader(editor)
    c = _press_changes(reader, popup)
    a, model, _, _ = agent([
        {"actions": [{"action": "key", "keys": "ctrl+s", "expect": "Save As", "why": "save"},
                     {"action": "type", "text": "notes", "target": 1, "why": "name it"},
                     {"action": "key", "keys": "enter", "why": "confirm"}]},
        {"action": "fail", "summary": "no permission"},
    ], c)
    a.reader_factory = lambda: reader
    assert "no permission" in a.run("save it")
    assert c.calls == [("key", "ctrl+s")]  # the typing and enter never ran
    second = model.seen[1][-1].content
    assert 'expected "Save As" to show' in second and "permission" in second


def test_expect_is_read_from_the_step():
    act = parse_action('{"action": "key", "keys": "ctrl+s", "expect": "  Save As  ", "why": "save"}')
    assert act.expect == "Save As"
    assert parse_action('{"action": "key", "keys": "enter"}').expect == ""


# ------------------------------------------------------------ done in the same answer once every step was seen to work (#205)
def test_done_in_the_same_answer_when_every_step_showed_its_new_words():
    editor = Snapshot("notes - Notepad", pick([raw("Edit", "Text editor", (10, 40, 800, 400))]))
    save_as = Snapshot("Save As", pick([raw("Edit", "File name", (10, 40, 300, 30)), raw("Button", "Save", (320, 40, 80, 30))]))
    reader = FakeReader(editor)
    c = _press_changes(reader, save_as)
    a, model, _, _ = agent([
        {"actions": [{"action": "key", "keys": "ctrl+s", "expect": "Save As", "why": "open save"},
                     {"action": "done", "summary": "the Save As box is open"}]},
    ], c)
    a.reader_factory = lambda: reader
    assert a.run("open save as") == "the Save As box is open"
    assert len(model.seen) == 1  # no second look before finishing


def test_a_step_without_expect_still_needs_a_look_before_done():
    editor = Snapshot("notes - Notepad", pick([raw("Edit", "Text editor", (10, 40, 800, 400))]))
    save_as = Snapshot("Save As", pick([raw("Edit", "File name", (10, 40, 300, 30))]))
    reader = FakeReader(editor)
    c = _press_changes(reader, save_as)
    a, model, _, _ = agent([
        {"actions": [{"action": "key", "keys": "ctrl+s", "expect": "Save As", "why": "open save"},
                     {"action": "type", "text": "notes", "why": "name it"},
                     {"action": "done", "summary": "early"}]},
        {"action": "done", "summary": "named"},
    ], c)
    a.reader_factory = lambda: reader
    assert a.run("save as notes") == "named"
    assert len(model.seen) == 2


def test_words_already_on_screen_prove_nothing():
    menu = Snapshot("notes - Notepad", pick([raw("MenuItem", "Save As", (10, 10, 80, 20)),
                                             raw("Edit", "Text editor", (10, 40, 800, 400))]))
    reader = FakeReader(menu)
    c = _press_changes(reader, menu)  # the key changes nothing: "Save As" was there all along
    a, model, _, _ = agent([
        {"actions": [{"action": "key", "keys": "ctrl+s", "expect": "Save As", "why": "open save"},
                     {"action": "done", "summary": "early"}]},
        {"action": "fail", "summary": "it did not open"},
    ], c)
    a.reader_factory = lambda: reader
    assert "did not open" in a.run("open save as")
    assert len(model.seen) == 2
