# Flitli architecture

Status: agreed direction, 22 December 2026. Sections marked **today** describe the current code. Everything else is the target.

**One rule: use the cheapest thing that can do the job, and start before the person has finished waiting.** Most requests should never reach a large model, and many should reach no model at all.

## The design

```mermaid
flowchart TB
    Mic[Microphone] --> VAD[Local speech detection<br/>nothing is sent during silence]
    VAD --> STT[Streaming speech to text<br/>Sarvam, Gemini Live or OpenAI Live]
    STT -->|partial words| L0
    subgraph Ladder[The ladder: climb only when the step below cannot do it]
      L0[Level 0: Reflex<br/>open app, scroll, volume, windows<br/>0 tokens]
      L1[Level 1: One small-model call<br/>reply and actions in one stream]
      L2[Level 2: Small-model loop<br/>reads control labels, not pictures]
      L3[Level 3: Strong model<br/>only after evidence of failure]
      L0 -->|not a known command| L1 -->|needs to see the result| L2 -->|stuck twice| L3
      L3 -->|one short hint| L2
    end
    L0 --> Gate
    L1 --> Gate
    L2 --> Gate
    Gate[Safety gate<br/>risky actions ask first] --> Act[Keyboard, mouse, app, shell, browser]
    Act --> See[Window labels and local change detection]
    See -->|only what changed| L2
    Act --> Say[One spoken line<br/>common phrases cached on disk]
    Act --> Report[Report: time, tokens and rupees per stage]
```

| Level | Handles | Model | Token budget | Target, end of speech to first action |
|---|---|---|---:|---:|
| 0 Reflex | "Open Excel", "VS Code kholi sakho", scroll, volume, windows | none | 0 | under 0.7 s |
| 1 One call | a question, one or two simple actions | small | about 1,000 | under 1.5 s |
| 2 Loop | several steps in an app or on the web | small | about 1,500 per step | under 1.5 s, then about 1 s per step |
| 3 Strong | the small model failed twice | medium, then strong | one short hint, at most 2 per task | adds 2 to 7 s, rarely |

These are targets to test against, not measurements.

## Where the tokens and rupees go today

Prompt sizes measured offline from this repository on 22 December 2026, at about 4 characters per token:

| Part | Tokens, every call |
|---|---:|
| Talker (instructions and tools) | about 1,400 |
| Doer (system prompt) | about 1,700 |
| Screen agent (prompt, before any labels or picture) | about 900 |

"Open Excel" used the talker twice and the doer at least once or twice, so roughly 4,500 to 6,200 tokens and about 14 seconds. As a reflex it needs no model.

With GPT-6 Luna, speech costs more than thinking. 6,000 input tokens cost about ₹0.05. Speaking one 40-character sentence with Bulbul v3 costs about ₹0.12, and speech recognition costs ₹0.49 a minute. So saving money means **fewer spoken lines and cached phrases** as well as fewer tokens.

## Decisions

1. **Try reflexes on partial speech.** When the partial text is already a complete, safe command, act after about 260 ms of quiet instead of the full pause. Anything else waits longer, so a sentence is not cut in two. (Opensky measured 266 ms for a scroll this way.)
2. **Merge talker and doer for small requests.** Today each has its own prompt and both run for every task. Level 1 is one call with one compact prompt that streams a spoken line and action lines together. The separate doer starts only at Level 2.
3. **Run each action line as it arrives.** Actions are short text lines, not JSON, and run at the newline. (NanoSkydive's loop adds about 0.05 s after the first token.)
4. **One screen JSON instead of screenshots.** `screen/screen_json.py` keeps the front window as one small JSON, updated in the background when Windows reports a change. A task reads it at once and names controls by number; Flitli works out the position itself and checks that one control again just before clicking. A picture is sent only when a page or canvas lists almost nothing, when the model asks for one, or after two steps in a row that changed nothing. The JSON stays in memory. `flitli screen --watch` shows it.
5. **Send only what changed.** Watch the screen locally for free and skip a model call when nothing changed.
6. **Keep the fixed text first in every prompt.** Providers discount repeated prefixes. (DSDiveX went from 0% to about 41% cached by reordering its prompt.)
7. **A strong model advises, it does not take over.** It gets a short summary and returns one hint; the small model carries on. No routing call is ever made just to choose a model.
8. **Say one opening line at most, and one result.** Reflexes say only the result. Common phrases are synthesized once per language and replayed from disk.
9. **Follow the person's language every turn.** Command words and app names are matched by sound across scripts, so "ges code" still means VS Code.
10. **Noise never cancels work.** Sound pauses the voice. Only recognised words stop or change a task.
11. **Every task gets a report,** including stopped ones: time, tokens and rupees for listening, thinking, acting and speaking.
12. **Usable without sight.** Every state has a sound, every confirmation is spoken, and setup can be done by voice.

## Voice and model choices

All of these sit behind the same interface, so the ladder does not depend on the vendor.

| Setup | Good for | Watch out for |
|---|---|---|
| Sarvam + small model (default) | all 22 languages, lowest idle cost | speech recognition, model and voice are three separate steps |
| Gemini Live + small model | fastest conversation | open sessions keep receiving audio, so close them when idle |
| OpenAI Live + small model | natural conversation | names no Indian language as supported; test each one |

Development testing uses GPT-6 Luna only. The ceiling is raised after the flow is correct.

## What Skydive does, and what we do differently

From OpenAI's [launch post](https://openai.com/index/meet-skydive/) and [help page](https://help.openai.com/en/articles/20001745-using-skydive-on-mac-and-windows):

| Skydive | Flitli |
|---|---|
| Live video of the whole desktop goes to the model | Labels as text, a picture only when needed |
| Raw audio goes straight into the model | Same with the Live options; text with Sarvam |
| Often starts before you finish speaking | Reflexes on partial speech; later, safe first steps |
| 50 credits a minute, 500 on Fastest, and background listening counts | Nothing is sent during silence; many commands use no model |
| Claims over 10× its previous computer use, and 17× faster response | Must be measured side by side; no ratio is claimed |

OpenAI does not publish the frame rate, tokens per task or absolute latency.

**What we will not match with this design:** games, video and anything that must be watched continuously. Labels cannot replace live video there.

## What we learned from open-source projects

GitHub has hundreds of these; one [index](https://github.com/manuelpaulo/awesome-skydive-alternatives) lists 254. We read the published designs and measurements of the projects below. Numbers are the authors' own, on different machines, so they are not comparable with each other.

| Project | Idea worth using | Their number |
|---|---|---|
| [Opensky](https://github.com/saadkamal/opensky) | Whole local commands end after a short pause; others wait longer | 266 ms for a local scroll; 1.31 s to first action with Gemini 4 Live |
| [Freefall](https://github.com/walidboulanouar/freefall) | Show the target while safety is still deciding; small planner models | GPT-6 Luna: 26 of 30 fixture tasks, 3.8 s median, $0.0012 a task |
| [Open Skydive (Rikinshah787)](https://github.com/Rikinshah787/open-skydive) | Act without narrating; an advisor model only when stuck | first action usually 0.4 to 0.8 s with Gemini 4 Live |
| [NanoSkydive](https://github.com/TianyuCodings/NanoSkydive) | Run each output line at its newline | first action about 1 to 1.5 s, $0.01 to $0.02 a request |
| [DSDiveX](https://github.com/FangKuaiAAA/DSDiveX) | Fixed prompt first, at most 192 output tokens | 0.889 s fastest between actions |
| [localdive](https://github.com/EschatiaLabs/localdive) | Choose from labelled options; ask when unsure | not compared |
| [Doppio](https://github.com/bigai-nlco/Doppio) | Start recognising at a plausible pause; reuse the answer if the words did not change | not compared |
| [MiniSkydive](https://github.com/MiG-NJU/MiniSkydive) | Fast acting separate from checking the result | see below |

MiniSkydive's authors ran one shared test, [Skydive-Arena](https://github.com/MiG-NJU/MiniSkydive/tree/main/skydive-arena), out of 1,000 points: Skydive 815, MiniSkydive 453, Open-Skydive 227, Freefall 200. They built both the test and one entrant, but it shows that **no open project in it is close to Skydive overall**. Matching Skydive on everyday commands is realistic. Matching it everywhere is not yet.

We reuse ideas, not code. DSDiveX is GPL-3.0, so none of its code can go into this Apache-2.0 project.

## Build order

Each phase ends with a measurement. The next one starts only if the numbers improved.

| Phase | Work | Done when |
|---|---|---|
| 1 | Instant app opening, one announcement, language following, noise handling, model ladder | "Open Excel" and "VS Code kholi sakho" work with 0 model tokens |
| 2 | Report per task | every task, also a stopped one, shows time, tokens and rupees |
| 3 | Merge talker and doer for small requests; line-by-line actions; short prompts | simple requests use half the tokens of phase 2 or less |
| 4 | Reflexes on partial speech; cached phrases | reflexes start under 0.7 s after speech |
| 5 | Changes only, cropped pictures, advisor model | multi-step tasks use fewer tokens at the same success rate |
| 6 | Use without sight; replies in all 22 languages | a blind tester completes setup and five tasks unaided |
| 7 | Same tasks on Flitli and Skydive | published results, including where Flitli loses |

## The test every phase uses

Ten everyday requests in English, Hindi, Gujarati and Hinglish, three runs each on GPT-6 Luna: open an app, open a misheard app, switch language mid-conversation, ask a question, type a note, find a file, interrupt a reply, make noise over a reply, stop a task, and one three-step task. Record success, time to first action, total time, tokens and rupees.
