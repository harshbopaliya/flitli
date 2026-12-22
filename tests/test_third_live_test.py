"""What a person hit while using Flitli by voice: a request cut at "Can you",
"still searching" said again and again, a new window that only showed the old
one, Store apps that did not open, and a search that was only talked about."""

from __future__ import annotations

import asyncio
import json

import pytest
from test_excel import Excel

from flitli import languages
from flitli.hands import excel
from flitli.hands.agent import DoAgent, Hooks
from flitli.lanes import Call, Lanes
from flitli.live import _with_text
from flitli.llm.fake import Fake
from flitli.screen import instant, open_app, reflex, web
from flitli.voice import opener
from flitli.voice.session import Heard
from flitli.voice.stt import Transcript
from flitli.voice.talker import SarvamTalker


@pytest.fixture
def index(monkeypatch):
    idx = open_app.Index([open_app.App("vscode", "C:/x/Code.exe"), open_app.App("excel", "C:/x/EXCEL.EXE")])
    idx = open_app.with_store_apps(idx, [
        {"Name": "Paint", "AppID": "Microsoft.Paint_8wekyb3d8bbwe!App"}, {"Name": "Excel", "AppID": "other"},
        {"Name": "Python Manuals", "AppID": "x"}, {"Name": "Site", "AppID": "https://example.com"}])
    monkeypatch.setattr(open_app, "_index", idx)
    return idx


# ------------------------------------------------------------ the start of a sentence
@pytest.mark.parametrize("text,only", [("Can you?", True), ("Can can you", True), ("Kya aap?", True), ("શું શું તમે?", True),
                                       ("Shu tame", True), ("Can you open Excel?", False), ("Excel", False), ("", False),
                                       ("Why?", False), ("Stop", False)])
def test_only_the_start_of_a_request(text, only):
    assert opener.is_opener(text) is only


def hearing(talker, *texts):
    texts = list(texts)

    class STT:
        async def stream(self, pcm, rate, on_partial):
            return Transcript(texts.pop(0), "en")

    talker.stt = STT()
    return [asyncio.run(talker.hear_foreground(b"\0\0" * 160)) for _ in range(len(texts))]


def test_the_rest_is_added_to_the_start_with_one_model_call():
    talker = SarvamTalker(Fake(replies=['{"say": "Sure.", "calls": []}']), None)
    asyncio.run(talker.open())
    first, second = hearing(talker, "Can you?", "make a folder?")
    assert first.held and first.text == "" and _with_text(first).held
    assert second.text == "Can you make a folder?" and len(talker.model.seen) == 1


def test_an_old_start_is_forgotten(monkeypatch):
    monkeypatch.setattr(opener, "KEEP_S", -1.0)
    talker = SarvamTalker(Fake(replies=['{"say": "Yes.", "calls": []}']), None)
    asyncio.run(talker.open())
    assert hearing(talker, "Can you?", "what time is it?")[1].text == "what time is it?"


def test_a_new_language_is_named_beside_the_words():
    talker = SarvamTalker(Fake(replies=['{"say": "a", "calls": []}'] * 2), None, "")
    asyncio.run(talker.open())
    hearing(talker, "મને મદદ કરો હવે")
    hearing(talker, "कुछ अक्षर लिख सकते हो?")
    assert "(Reply in Hindi.)" in talker.model.seen[-1][-1].content


# ------------------------------------------------------------ no chatter
def test_looking_at_the_status_says_one_line():
    said = []
    answers = [Heard("", "en", "It is still searching.", [Call("task_status")]), Heard("", "en", "Again.", [Call("task_status")])]
    asked = []

    def ask(method, *args):
        asked.append(method)
        return answers.pop(0) if method == "results" and answers else None

    lanes = Lanes(ask, speak=lambda text, language, audio=None: said.append(text), post=lambda e: None)
    lanes.run(Call("do_task", {"brief": "search"}))
    lanes.turn(Heard("Then you.", "en", "I'll check.", [Call("task_status")]), "en")
    assert said == ["It is still searching."] and asked.count("results") == 1


# ------------------------------------------------------------ apps, windows, search
@pytest.mark.parametrize("said,action,target", [
    ("Can you open painting?", "open_app", "paint"), ("Can you open a new VS Code window?", "new_window", "vscode"),
    ("VS Code ni navi window kholo", "new_window", "vscode"), ("open another Excel window", "new_window", "excel"),
    ("Here, can you search about Injala on Google?", "web_search", "injala"),
    ("search Injala in Google", "web_search", "injala"), ("google ma injala search karo", "web_search", "injala"),
    ("गूगल पर इंजाला सर्च करो", "web_search", "इंजाला"), ("open VS Code", "open_app", "vscode")])
def test_done_at_once(index, said, action, target):
    r = reflex.match(said)
    assert r is not None and r.action == action and r.target.casefold() == target


@pytest.mark.parametrize("said", ["search my downloads folder", "search google for shoes and open the first one",
                                  "open a new file in VS Code", "search for report.pdf"])
def test_left_to_the_model(index, said):
    assert reflex.match(said) is None


def test_store_apps_start_through_windows_and_junk_is_left_out(index, monkeypatch):
    assert [a.name for a in index.apps] == ["vscode", "excel", "Paint"]
    ran = []
    monkeypatch.setattr(open_app.subprocess, "Popen", lambda argv, **k: ran.append(argv))
    open_app._start(index.resolve("paint"))
    open_app.new_window(index.resolve("vs code"))
    assert ran == [["explorer.exe", "shell:AppsFolder\\Microsoft.Paint_8wekyb3d8bbwe!App"], ["C:/x/Code.exe", "--new-window"]]


def test_a_new_window_never_only_shows_the_old_one(index, monkeypatch):
    opened = []
    monkeypatch.setattr(open_app, "_focus", lambda app: pytest.fail("the open window was used"))
    monkeypatch.setattr(open_app, "_start", lambda app, *args: opened.append((app.name, *args)))
    assert instant.do("new_window", "vs code").said == "Opened a new VS Code window"
    assert opened == [("vscode", "--new-window")]


def test_search_uses_the_google_tab_else_a_new_one():
    tabs, new = [], []
    assert web.search("injala software", in_tab=lambda u: tabs.append(u) or True, opener=new.append) == "in your Google tab"
    assert web.search("a&b", in_tab=lambda u: False, opener=new.append) == "in a new tab"
    assert tabs == ["https://www.google.com/search?q=injala+software"] and new == ["https://www.google.com/search?q=a%26b"]


@pytest.mark.parametrize("title,process,yes", [
    ("Google - Google Chrome", "chrome", True), ("injala - Google Search and 1 more page - Work - Microsoft\u200b Edge", "msedge", True),
    ("New tab - Work - Microsoft Edge", "msedge", True), ("Gmail - Google Chrome", "chrome", False),
    ("Google - notes.txt", "notepad", False)])
def test_only_a_real_google_tab_is_typed_in(title, process, yes):
    assert web.is_google_tab(title, process) is yes


# ------------------------------------------------------------ no "done" for nothing, and fewer questions
def test_a_task_from_the_talker_is_not_done_without_an_action(tmp_path):
    said, model = [], Fake(replies=['done "The results are displayed."', 'write "a.txt" <<EOF\nx\nEOF\ndone "Made it."'])
    agent = DoAgent(model, Hooks(confirm=lambda q: False, say=said.append), str(tmp_path / "d"), "en", cwd=str(tmp_path),
                    announced=lambda: True)
    out = asyncio.run(agent.run("search"))
    assert out.summary == "Made it." and "The results are displayed." not in said


def test_flitli_may_change_what_it_wrote_itself_but_not_what_they_changed():
    app, asked = Excel(), []

    def write(body):
        return excel.run('"D1"', body, lambda q: asked.append(q) or False, connect=lambda start: app, language="hi")

    assert write("A\nB").startswith("wrote") and write("क\nख").startswith("wrote") and not asked
    app.ActiveSheet.cells[(1, 4)] = "mine"
    assert write("I\nII").startswith("nothing was written") and "बदल दूँ" in asked[0]


@pytest.mark.parametrize("text,yes", [("कर दो", True), ("કરી દો", True), ("replace it", True), ("go ahead", True), ("मत करो", False),
                                      ("don't replace it", False), ("what does it do and is that correct", False)])
def test_ways_to_agree(text, yes):
    assert languages.is_yes(text) is yes


def test_the_tool_offers_the_new_actions():
    assert {"new_window", "web_search"} <= set(json.loads(json.dumps(instant.TOOL))["parameters"]["properties"]["action"]["enum"])
