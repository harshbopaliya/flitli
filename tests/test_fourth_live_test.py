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
