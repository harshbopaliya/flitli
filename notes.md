# Where the work stands (23 December 2026)

Branch: `claude/openai-codex-plugin-add-4f8841`. Flitli Live works. All 1,297 offline tests pass on Windows.

## Works, tried for real with spoken requests (GPT-6 Luna)

- "Draw the chess game in the paint": a whole chess board with its pieces, drawn in Paint with the mouse
  (`src/flitli/hands/draw.py`). About 7 s until Paint opens, 18 s in total, about Rs 0.05.
- A Hindi request for a house, a tree and the sun: drawn, and answered in Hindi after English and Gujarati turns.
- "Which windows are open?" in Gujarati.
- "Make a snake game and run it" in Gujarati (before the last changes): about 15 s in total.

## Fixed after the fourth live test

- The talker said "I'll draw it" and started nothing. A promise without a tool call is now asked again at once.
- A Hindi request was answered in Gujarati, copied from the results of earlier tasks. Those results are left out now,
  and a last line in the wrong script is written again before it is spoken.
- A misheard scrap ("એ 10 ટક") no longer switches the language.

## Still to do

- Two named windows side by side: tested offline, not yet by voice.
- Corrections while a task runs do not always reach it.
- Drawing: only shapes, letters A-Z and digits; needs Paint in English (tools are found by name).
- `src/flitli/hands/program.py` has no offline tests.
- Speed: the first answer takes about 2.5 to 5 s after the person stops speaking.
- The other Indian languages, Gemini Live and OpenAI Live are mostly untested.
