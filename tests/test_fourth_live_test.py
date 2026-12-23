"""What went wrong in the fourth live test: a promise with nothing done, and Hindi answered in Gujarati."""

import asyncio

from flitli.hands.agent import DoAgent, Hooks
from flitli.lanes import with_context
from flitli.voice.talker import SarvamTalker, promises
from flitli.voice.turn_language import turn_language


class Model:
    name = "fake"

    def __init__(self, *answers):
        self.answers, self.seen = list(answers), []

    async def stream(self, messages, max_tokens=0):
        self.seen.append([m.content for m in messages])
        yield self.answers.pop(0)


def say(model, text):
    async def go():
        talker = SarvamTalker(model, None, "")
        await talker.open()
        return await talker.say(text)
    return asyncio.run(go())


def test_a_promise_without_a_call_is_asked_again():
    model = Model('{"say": "I’ll draw it in Paint.", "calls": []}',
                  '{"say": "I’ll draw it in Paint.", "calls": [{"name": "do_task", "args": {"brief": "Draw a chess game in Paint."}}]}')
    heard = say(model, "Draw the chess game in the paint")
    assert [c.name for c in heard.calls] == ["do_task"] and heard.reply == "I’ll draw it in Paint."
    assert "[check]" in model.seen[1][-1]


def test_an_answer_or_a_question_is_not_asked_again():
    assert len(say(Model('{"say": "It is five.", "calls": [], "acts": false}'), "what time is it").calls) == 0
    assert not promises("", "Shall I draw it?")
    assert promises("", "હું લખીશ.") and promises("", "मैं 10% भरूँगा।") and promises('{"acts": true}', "வரைகிறேன்")


def test_results_in_another_language_are_left_out_of_the_brief():
    text = with_context("Fill 10%.", [("Write A to J.", "કૉલમ Bમાં દાખલ કર્યા"), ("Open Excel.", "Excel is open.")])
    assert "દાખલ" not in text and "Excel is open." in text


def test_the_last_line_is_written_again_in_the_language_spoken(tmp_path):
    said = []
    model = Model('run "echo hi"\ndone "કૉલમ Bમાં દાખલ કર્યા."', 'done "कॉलम B में भर दिया।"')
    agent = DoAgent(model, Hooks(confirm=lambda q: True, say=said.append), str(tmp_path), language="hi", cwd=str(tmp_path))
    out = asyncio.run(agent.run("Fill it."))
    assert out.done and said == ["कॉलम B में भर दिया।"]


def test_a_misheard_scrap_does_not_switch_the_language():
    assert turn_language("એ 10 ટક.", "gu", "hi") == "hi"
    assert turn_language("તમે અહીં લખી શકો", "gu", "hi") == "gu"


def test_indian_words_in_english_letters_keep_their_language():
    assert turn_language("Atyare kai kai window khulli che?", "en") == "gu"
    assert turn_language("Mere desktop par kaun si filein hain?", "en", "gu") == "hi"
    assert turn_language("How many folders are on my desktop?", "en", "gu") == "en"
    assert turn_language("Draw the chess game in Paint.", "en", "hi") == "en"


def test_an_english_answer_to_an_indian_language_is_written_again(tmp_path):
    from flitli.hands.agent import DoAgent, Hooks

    agent = DoAgent(None, Hooks(confirm=lambda q: True, say=lambda t: None), str(tmp_path), language="ta", cwd=str(tmp_path))
    assert agent._other_script("There are 4 folders on your Desktop.")
    assert not agent._other_script("உங்கள் டெஸ்க்டாப்பில் 4 கோப்புறைகள் உள்ளன.")
    assert not agent._other_script("One_to_Ten.xlsx") and not agent._other_script("42")
    agent.language = "en"
    assert not agent._other_script("There are 4 folders on your Desktop.")


def test_the_brief_always_names_an_indian_language():
    from flitli.live import Live

    assert Live._said_in("Count the folders.", "te").endswith("(Write say and done in Telugu.)")
    assert Live._said_in("Count the folders.", "en") == "Count the folders."


def test_the_script_of_the_reply_tells_a_language_written_in_english_letters():
    from flitli.voice.turn_language import answered_in

    assert answered_in("Zzz desktop-il koppuraigal", "en", "உங்கள் டெஸ்க்டாப்பில் பார்க்கிறேன்.") == "ta"
    assert answered_in("How many folders are there?", "en", "4 ફોલ્ડર છે.") == "en"  # said in English: stays
    assert answered_in("Mere folder", "hi", "ફોલ્ડર") == "hi" and answered_in("Zzz", "en", "Yes.") == "en"
    assert turn_language("En desktop-il ethanai koppuraigal ullana?", "en") == "ta"
    assert turn_language("Naa desktoplo enni folderlu unnaayi?", "en") == "te"


def test_the_model_gets_no_totals_it_could_take_for_an_answer(tmp_path):
    from flitli.hands.filetree import FileTree

    root = tmp_path / "Desktop"
    (root / "Demo").mkdir(parents=True)
    for name in ("a.txt", "desktop.ini", "Demo/b.txt"):
        (root / name).write_text("x", encoding="utf-8")
    tree = FileTree(tmp_path / "index.json", roots=[root])
    assert tree.summary(counts=False) == f"- {root}" and "(1 folders, 2 files)" in tree.summary()
    assert ": 1 folders, 1 files\n" in tree.listing(str(root))
    assert "desktop.ini" not in tree.listing(str(root)) and "a.txt" in tree.listing(str(root))


def test_nothing_is_reported_before_the_lookup_is_read(tmp_path):
    said = []
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    model = Model(f'tree "{tmp_path}"\ndone "I cannot see the list."', 'done "One file: a.txt."')
    agent = DoAgent(model, Hooks(confirm=lambda q: True, say=said.append), str(tmp_path / "data"), language="en", cwd=str(tmp_path))
    out = asyncio.run(agent.run("Which files are here?"))
    assert out.done and said == ["One file: a.txt."]
