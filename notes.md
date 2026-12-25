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

## Skydive goal: where it stands (23 December 2026, branch feat/skydive-gaps, not pushed)

By reading the code, of 27 Skydive points: 14 worked, 12 partly, 1 missing (live video and games). Since then
corrections and memory were finished and tried by voice.

Tried with recorded speech through the whole of Flitli Live (GPT-6 Luna, Sarvam), 1,731 offline tests pass:
- A correction said over Flitli's opening line changes the running task.
- "Yaad rakho" (Hindi, Gujarati) and "bhool jao": saved in instructions.md, and taken out again.
- Questions in English, Hindi, Gujarati, Tamil, Telugu, Bengali and Marathi, answered in the same language.
- Reply text 1.2 to 2.5 s after the person stops speaking.

Tried on a real Windows screen (a small test window, a scripted model): a moving hand pauses the work until it has
rested 2 s, and clicks land where they were meant; circle, arrow with a label, and underline are drawn in place.

Offline tests only: the installer's browser step, the longer wait on slow internet, reusing spoken lines, and the
five-word opening line (its saving is not measured).

Left (branch feat/skydive-score, not pushed):
1. Needs good internet (on 25 December upload was about 5 KB/s, live speech needs about 32): measure the shorter
   opening line, two windows side by side by voice, and score all 27 points by trying them.
2. A real microphone with speakers on.
3. Plain commands on partial speech.
4. The new phrases need a check by native speakers. No phrases yet: as, brx, doi, kok, ks, mai, mni, sa, sat, sd.
