"""One webcam frame, only on request (#129). Offline: a fake camera that
returns a PIL picture, fake models and fake talker sockets."""

from __future__ import annotations

import asyncio
import os

import pytest
from PIL import Image
from test_voice_layer import FakeSocket

from flitli import camera as camera_mod
from flitli.camera import Camera, CameraError, asked
from flitli.config import ConfigError, load
from flitli.hands.agent import DoAgent, Hooks, system_prompt
from flitli.hands.filetree import FileTree
from flitli.lanes import Call, Lanes, instruction, tools
from flitli.voice.session import Heard
from flitli.voice.talker import GeminiLiveTalker, OpenAIRealtimeTalker, SarvamTalker


class FakeGrab:
    """A webcam: counts how often it was asked for a picture."""

    def __init__(self, width=640, height=480):
        self.size = (width, height)
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return Image.new("RGB", self.size, (200, 150, 120))


class SeeingModel:
    """Replies from a list and records, per request, how many pictures each message carried."""

    name = "anthropic:claude-haiku-5-5"

    def __init__(self, replies):
        self.replies = list(replies)
        self.images: list[list[int]] = []
        self.last: list[str] = []  # the newest message of each request

    async def stream(self, messages, max_tokens=1500):
        self.images.append([len(m.images) for m in messages])
        self.last.append(messages[-1].content)
        yield self.replies.pop(0)


def files_under(path):
    return sorted(os.path.join(d, f) for d, _, fs in os.walk(path) for f in fs)


def agent_with(tmp_path, replies, camera=None, confirm=True, own_words=None):
    said, questions, logged = [], [], []
    hooks = Hooks(confirm=lambda q: questions.append(q) or confirm, say=said.append, log=logged.append)
    tree = FileTree(tmp_path / "data", roots=[tmp_path / "home"])
    model = SeeingModel(replies)
    agent = DoAgent(model, hooks, str(tmp_path / "data"), cwd=str(tmp_path), tree=tree, camera=camera,
                    own_words=own_words)
    return agent, model, said, questions, logged


# ------------------------------------------------------------ the setting
def test_the_camera_is_off_by_default_and_set_by_file_env_or_flag(monkeypatch, tmp_path):
    assert load().camera is False
    assert load(camera=True).camera is True
    monkeypatch.setenv("FLITLI_CAMERA", "on")
    assert load().camera is True
    monkeypatch.setenv("FLITLI_CAMERA", "maybe")
    with pytest.raises(ConfigError, match="camera must be true or false"):
        load()
    monkeypatch.delenv("FLITLI_CAMERA")
    cfg = tmp_path / "c.toml"
    cfg.write_text("camera = true\n", encoding="utf-8")
    assert load(cfg).camera is True


def test_with_the_setting_off_no_model_is_offered_the_camera(tmp_path):
    prompt = system_prompt("", {}, False, "", str(tmp_path))
    assert 'camera "' not in prompt
    assert 'camera "what to look at"' in system_prompt("", {}, False, "", str(tmp_path), has_camera=True)
    assert "camera_frame" not in [t["name"] for t in tools()]
    assert "camera_frame" in [t["name"] for t in tools(camera=True)]
    assert "camera_frame" not in instruction("hi") and "camera_frame" in instruction("hi", camera=True)

    for talker, field in ((GeminiLiveTalker("key", language="hi"), "setup"),
                          (OpenAIRealtimeTalker("key", language="hi"), "session")):
        payload = getattr(talker, field)()
        assert "camera_frame" not in str(payload)
        talker.camera = True
        assert "camera_frame" in str(getattr(talker, field)())


def test_with_the_setting_off_the_doer_cannot_look(tmp_path):
    agent, model, said, _, _ = agent_with(tmp_path, ['camera "fingers"', 'done "ok"'])
    asyncio.run(agent.run("How many fingers am I holding up?"))
    assert model.images[1] == [0, 0, 0, 0] and "the camera is off" in model.last[1]


# ------------------------------------------------------------ the person's own words
@pytest.mark.parametrize("text", [
    "How many fingers am I holding up?", "camera se dekho main kya pakda hoon", "कैमरा से देखो",
    "મને જો, કેટલી આંગળી છે?", "can you see me", "Turn on the WEBCAM and tell me how I look",
])
def test_their_words_ask_for_the_camera(text):
    assert asked(text)


@pytest.mark.parametrize("text", [
    "open my handbook pdf", "Chrome kholo", "make a folder called Photo Backup",
    "how do i lookup a file", "",
])
def test_other_words_do_not(text):
    assert not asked(text)


# ------------------------------------------------------------ the frame
def test_one_frame_is_shrunk_like_a_screenshot_and_is_jpeg():
    grab = FakeGrab(1920, 1080)
    cam = Camera(grab)
    data = cam.frame()
    assert data[:3] == b"\xff\xd8\xff" and grab.calls == 1 and cam.frames == 1
    from io import BytesIO

    assert Image.open(BytesIO(data)).size == (1280, 720)


def test_a_broken_webcam_is_a_camera_error():
    def broken():
        raise OSError("device busy")

    with pytest.raises(CameraError, match="device busy"):
        Camera(broken).frame()
    with pytest.raises(CameraError, match="no picture"):
        Camera(lambda: None).frame()


def test_the_doer_takes_one_frame_sends_it_once_and_saves_nothing(tmp_path, monkeypatch):
    (tmp_path / "home").mkdir()
    monkeypatch.chdir(tmp_path)
    before = files_under(tmp_path)
    grab = FakeGrab()
    agent, model, said, questions, logged = agent_with(
        tmp_path, ['camera "how many fingers"', 'say "Teen"', 'done "Aap teen ungliyan dikha rahe hain."'],
        camera=Camera(grab))
    out = asyncio.run(agent.run("How many fingers am I holding up?"))
    assert out.done and grab.calls == 1
    assert questions == []  # their own words asked: no question
    # request 1: no picture; request 2: the picture on the results; request 3: dropped again
    assert sum(model.images[0]) == 0 and model.images[1][-1] == 1 and sum(model.images[2]) == 0
    assert any("camera" in line for line in logged)  # shown in the caption
    new = [f for f in files_under(tmp_path) if f not in before and not f.startswith(str(tmp_path / "data"))]
    assert new == []
    assert not any(f.endswith((".jpg", ".jpeg", ".png")) for f in files_under(tmp_path))


def test_without_their_request_the_doer_asks_first_and_a_no_takes_nothing(tmp_path):
    grab = FakeGrab()
    agent, model, _, questions, _ = agent_with(tmp_path, ['camera "the room"', 'done "ok"'],
                                               camera=Camera(grab), confirm=False)
    asyncio.run(agent.run("Open Chrome"))
    assert grab.calls == 0 and len(questions) == 1 and "webcam" in questions[0]
    assert sum(model.images[1]) == 0

    agent, model, _, questions, _ = agent_with(tmp_path, ['camera "the room"', 'done "ok"'],
                                               camera=Camera(grab), confirm=True)
    asyncio.run(agent.run("Open Chrome"))
    assert grab.calls == 1 and len(questions) == 1


def test_the_doer_checks_the_persons_words_not_the_talkers_brief(tmp_path):
    grab = FakeGrab()
    agent, _, _, questions, _ = agent_with(tmp_path, ['camera "x"', 'done "ok"'], camera=Camera(grab),
                                           confirm=False, own_words=lambda: "Chrome kholo")
    asyncio.run(agent.run("Look through the camera and open Chrome"))  # a brief that says camera
    assert grab.calls == 0 and questions


def test_a_model_that_cannot_see_is_not_sent_a_picture(tmp_path, monkeypatch):
    grab = FakeGrab()
    agent, model, _, _, _ = agent_with(tmp_path, ['camera "x"', 'done "ok"'], camera=Camera(grab))
    monkeypatch.setattr(camera_mod, "blind", lambda m: True)
    asyncio.run(agent.run("How many fingers?"))
    assert grab.calls == 0 and sum(model.images[1]) == 0


# ------------------------------------------------------------ the talker
class Script:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.asked: list[tuple] = []

    def __call__(self, method, *args):
        if method == "note":
            return None
        self.asked.append((method, args))
        return self.answers.pop(0) if self.answers else Heard("", reply="")


def test_the_talker_looks_only_when_asked_and_sends_the_frame_once():
    frames = []

    def take():
        frames.append(b"\xff\xd8\xffjpeg")
        return frames[-1]

    script = Script(Heard("kitni ungliyan hain?", reply="", calls=[Call("camera_frame", {}, "c1")]),
                    Heard("", reply="Teen ungliyan."))
    events = []
    lanes = Lanes(script, speak=lambda t, lang: None, post=events.append, camera=take)
    lanes.said("kitni ungliyan hain?")
    method, args = script.asked[1]
    assert method == "results" and args[1] == [b"\xff\xd8\xffjpeg"] and len(frames) == 1
    assert "picture" in args[0][0][1]
    assert any("webcam" in str(e) for e in events)
    # the next answer carries no picture
    script.answers = [Heard("aur ab?", reply="", calls=[Call("task_status", {}, "c2")]), Heard("", reply="")]
    lanes.said("aur ab?")
    assert len(script.asked[-1][1]) == 1


def test_the_talker_asks_first_and_a_yes_lets_it_look():
    frames = []
    script = Script(Heard("main kaisa dikhta hoon office ke liye", reply="", calls=[Call("camera_frame", {}, "c1")]),
                    Heard("", reply="Webcam se ek photo loon?"),
                    Heard("haan", reply="", calls=[Call("camera_frame", {}, "c2")]),
                    Heard("", reply="Achhe lag rahe ho."))
    lanes = Lanes(script, speak=lambda t, lang: None, camera=lambda: frames.append(1) or b"\xff\xd8\xffx")
    lanes.said("main kaisa dikhta hoon office ke liye")
    assert frames == [] and "not taken" in script.asked[1][1][0][0][1] and len(script.asked[1][1]) == 1
    lanes.said("haan")
    assert frames == [1] and script.asked[3][1][1] == [b"\xff\xd8\xffx"]
    # a yes does not carry over to a later turn
    script.answers = [Heard("haan", reply="", calls=[Call("camera_frame", {}, "c3")]), Heard("", reply="")]
    lanes.said("haan")
    assert frames == [1]


def test_with_no_camera_the_talker_is_told_it_is_off():
    lanes = Lanes(Script(), speak=lambda t, lang: None)
    assert "camera is off" in lanes.run(Call("camera_frame", {}, "c"))


def test_gemini_live_gets_the_picture_before_the_call_result():
    ws = FakeSocket([{"setupComplete": {}}, {"serverContent": {"modelTurn": {"parts": [{"text": "Teen."}]}}},
                     {"serverContent": {"turnComplete": True}}])
    t = GeminiLiveTalker("key", language="hi", connect=lambda key: ws)

    async def go():
        await t.open()
        after = await t.results([(Call("camera_frame", {}, "f1"), "picture")], [b"\xff\xd8\xffjpeg"])
        await t.close()
        return after

    assert asyncio.run(go()).reply == "Teen."
    picture, response = ws.sent[-2], ws.sent[-1]
    part = picture["clientContent"]["turns"][0]["parts"][0]["inlineData"]
    assert part["mimeType"] == "image/jpeg" and picture["clientContent"]["turnComplete"] is False
    assert response["toolResponse"]["functionResponses"][0]["id"] == "f1"


def test_openai_realtime_gets_the_picture_after_the_call_output():
    ws = FakeSocket([{"type": "response.output_text.delta", "delta": "Teen."}, {"type": "response.done"}])
    t = OpenAIRealtimeTalker("key", language="hi", connect=lambda key, url: ws)

    async def go():
        await t.open()
        after = await t.results([(Call("camera_frame", {}, "c1"), "picture")], [b"\xff\xd8\xffjpeg"])
        await t.close()
        return after

    assert asyncio.run(go()).reply == "Teen."
    kinds = [m.get("item", {}).get("type") or m["type"] for m in ws.sent[1:]]
    assert kinds[:3] == ["function_call_output", "message", "response.create"]
    content = ws.sent[2]["item"]["content"][0]
    assert content["type"] == "input_image" and content["image_url"].startswith("data:image/jpeg;base64,")


def test_the_sarvam_talker_sends_the_picture_once():
    seen = []

    class Model:
        async def stream(self, messages, max_tokens=400):
            seen.append([len(m.images) for m in messages])
            yield '{"say": "Teen.", "calls": []}'

    t = SarvamTalker(Model(), stt=None, language="hi")
    t.camera = True
    assert "camera_frame" in t._system().content

    async def go():
        await t.open()
        await t.results([(Call("camera_frame", {}, "c1"), "picture")], [b"\xff\xd8\xffx"])
        await t.say("aur?")

    asyncio.run(go())
    assert seen[0][-1] == 1 and sum(seen[1]) == 0
