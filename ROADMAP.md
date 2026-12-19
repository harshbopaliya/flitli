# Flitli roadmap

Flitli should let anyone use their computer by talking to it in their own language, as fast as OpenAI's Skydive demo, with any model and in all 22 scheduled Indian languages. You speak Hindi, it answers in Hindi within about a second and keeps working while you keep talking.

This page says what we build next, in which order, and how we know a phase is finished. Phases are ordered by what brings Flitli closest to the demo soonest. You can pick any free issue; before you start, comment on the issue and read [CONTRIBUTING.md](CONTRIBUTING.md).

_Checked against `main` (80096fc) on 19 December 2026._

## The plan in one picture

```
 you speak ──► TALKER (always listening, answers in ~1 s, your language)
                  │  do_task / correct_task / stop_task / task_status
                  ▼
               DOER (Flitli's agent: any model, thinking off)
                  │  shell, app command lines, browser, screen agent
                  ▼
               your computer (every monitor, instant window actions)
```

Today one agent does everything, so you wait while it plans before you hear anything. The new design puts a fast **talker** in front: a live voice model that always listens, answers right away, and passes the work to Flitli's agent, the **doer**, in the background. You can correct it, ask it something or stop it at any moment, because the talker is never busy doing the work itself.

## The goals we measure

| Goal | Today | Target |
|---|---|---|
| From the end of your speech to Flitli's first word | about 2.3 s with Claude Haiku 5.5, 9.2 s with Sonnet 5.5 | under 1.5 s ([#125](https://github.com/harshbopaliya/flitli/issues/125)) |
| A window action such as "move it to the other screen" | waits for the model | under 200 ms, no model call ([#127](https://github.com/harshbopaliya/flitli/issues/127)) |
| Listening while it works | yes, during a task ([#48](https://github.com/harshbopaliya/flitli/pull/121)) | always, between tasks too |
| Languages you can talk to it in | all 22 by Sarvam, spoken replies in 11 | talk in all 22, replies in all 22 ([#126](https://github.com/harshbopaliya/flitli/issues/126), [#1](https://github.com/harshbopaliya/flitli/issues/1)) |
| Everyday tasks that finish correctly | not measured | 90% of the task list in [#22](https://github.com/harshbopaliya/flitli/issues/22) |

The times come from one real Hindi task run from India on 19 December 2026. They are a starting point, not a benchmark. Measure your own with `FLITLI_TIMING=1`, `flitli bench` or `flitli doctor --speed`.

## How we match the Skydive demo

Each line is a moment from the demo, what Flitli needs for it, and where that work is.

| In the demo | What Flitli needs | Where |
|---|---|---|
| Answers within about a second, then works | A fast talker in front, the agent as a doer behind it | [#125](https://github.com/harshbopaliya/flitli/issues/125) |
| "No, you opened it on the other display" while it is working | Hear corrections mid-task and pass them to the doer | Listening during a task and barge-in are in `main` ([#47](https://github.com/harshbopaliya/flitli/issues/47), [#48](https://github.com/harshbopaliya/flitli/issues/48)); steering the doer is [#125](https://github.com/harshbopaliya/flitli/issues/125) |
| "Bring it to the center display", "four windows, top left, top right..." | Window moves and tiling with no model call, on every monitor | [#127](https://github.com/harshbopaliya/flitli/issues/127) |
| "I can't see that text, make that bigger", "minimize this" | Instant actions and phrases in every language | [#127](https://github.com/harshbopaliya/flitli/issues/127), [#49](https://github.com/harshbopaliya/flitli/issues/49) |
| Reads out traffic, weather, view counts | Short spoken progress and answers in your language | [#125](https://github.com/harshbopaliya/flitli/issues/125) |
| Switches to Kannada halfway through | Pick the voice lane by language, for all 22 | [#126](https://github.com/harshbopaliya/flitli/issues/126), [#1](https://github.com/harshbopaliya/flitli/issues/1), [#21](https://github.com/harshbopaliya/flitli/issues/21) |
| Always knows what is on each screen | A stream of changed frames across monitors, and a live list of controls | [#128](https://github.com/harshbopaliya/flitli/issues/128), [#96](https://github.com/harshbopaliya/flitli/issues/96) |
| "How many fingers am I holding up?" | One webcam frame, only when you ask | [#129](https://github.com/harshbopaliya/flitli/issues/129) |
| Long Photoshop and DaVinci Resolve chains | Act while the model is still writing, dragging, checking each result | [#82](https://github.com/harshbopaliya/flitli/issues/82), [#94](https://github.com/harshbopaliya/flitli/issues/94), [#84](https://github.com/harshbopaliya/flitli/issues/84) |
| "Let it run. Meanwhile, come back to Photoshop" | A second task while the first one waits | [#131](https://github.com/harshbopaliya/flitli/issues/131) |
| "Please complete the human check" | Stop and hand control back at sensitive steps | [#53](https://github.com/harshbopaliya/flitli/issues/53) ([PR #75](https://github.com/harshbopaliya/flitli/pull/75)) |
| "Undo. Bring that back." | Undo inside the app now, undo a whole task later | Ctrl+Z is a safe key today; [#56](https://github.com/harshbopaliya/flitli/issues/56) then [#15](https://github.com/harshbopaliya/flitli/issues/15) |
| Settings: model speed, mouse speed, custom instructions | One speed setting, and your own standing instructions | [#130](https://github.com/harshbopaliya/flitli/issues/130), [#132](https://github.com/harshbopaliya/flitli/issues/132) |
| Fast replies already | Thinking off by default and a fast default model | Done in [PR #124](https://github.com/harshbopaliya/flitli/pull/124) |

## Phase 0: Finish what is open

**Finished when** these pull requests are merged or closed.

| Work | State |
|---|---|
| [#11](https://github.com/harshbopaliya/flitli/issues/11) Say in plain words what a risky command will change, and [#107](https://github.com/harshbopaliya/flitli/issues/107) its `--sandbox` follow-up | [PR #69](https://github.com/harshbopaliya/flitli/pull/69) in review |
| [#53](https://github.com/harshbopaliya/flitli/issues/53) Stop at sensitive apps and hand control back | [PR #75](https://github.com/harshbopaliya/flitli/pull/75) in review |
| [#80](https://github.com/harshbopaliya/flitli/issues/80) Newer OpenAI models reject `max_tokens` | [PR #108](https://github.com/harshbopaliya/flitli/pull/108) in review |
| [#84](https://github.com/harshbopaliya/flitli/issues/84) Check that a task really worked before saying "done" | [PR #123](https://github.com/harshbopaliya/flitli/pull/123) in review |
| [#57](https://github.com/harshbopaliya/flitli/issues/57) macOS and [#58](https://github.com/harshbopaliya/flitli/issues/58) Linux screen agents | [PR #114](https://github.com/harshbopaliya/flitli/pull/114) in review |

## Phase 1: Answer in a second, act at once

The biggest gap to the demo. Build these three in this order.

**Finished when** a short Hindi task speaks its first words in under 1.5 seconds, you can correct or stop the doer by voice mid-task, and window moves happen with no model call.

1. [#125](https://github.com/harshbopaliya/flitli/issues/125) Two lanes: a fast talker in front, Flitli's agent as the doer. The talker is always listening, holds the conversation, and turns "now rename it" into a full brief.
2. [#127](https://github.com/harshbopaliya/flitli/issues/127) Instant window actions on every monitor: maximize, minimize, snap, tile into 2 to 4, move to another screen, zoom, volume and brightness. The talker can call them directly.
3. [#82](https://github.com/harshbopaliya/flitli/issues/82) The main agent starts its first step while the model is still writing. The screen agent already does this.
4. Alongside: [#22](https://github.com/harshbopaliya/flitli/issues/22) a real-world test suite, so every change shows its time to first word and its success rate. Start with 20 tasks in Hindi, Gujarati and English, including a few from the demo.

## Phase 2: Every language, always listening

**Finished when** you can talk to Flitli in any of the 22 languages, switch language mid-conversation, and hear the answer in that language.

1. [#126](https://github.com/harshbopaliya/flitli/issues/126) Pick the talker by language: Gemini Live or OpenAI Realtime for the big languages, a Sarvam lane (streaming speech-to-text, a small fast model, Bulbul voice) for all 22.
2. [#1](https://github.com/harshbopaliya/flitli/issues/1) Spoken replies for the 11 languages Bulbul does not speak yet.
3. [#21](https://github.com/harshbopaliya/flitli/issues/21) Detect the language of typed Hinglish and other Latin-script text.
4. [#49](https://github.com/harshbopaliya/flitli/issues/49) Instant command phrases in all 22 languages, in the same format as [#127](https://github.com/harshbopaliya/flitli/issues/127).
5. [#12](https://github.com/harshbopaliya/flitli/issues/12) Lakh, crore and Indian dates in replies.
6. [#97](https://github.com/harshbopaliya/flitli/issues/97) Research: does briefing the doer in English lose names and places? The answer sets the talker's brief language.

## Phase 3: See every screen without asking

**Finished when** Flitli knows what each monitor shows, sends a picture only when something changed, and can drag, point and look through the webcam when you ask.

1. [#128](https://github.com/harshbopaliya/flitli/issues/128) A changed-frame stream across all monitors, and a control list kept live from UI Automation events. Needs the monitor helper from [#127](https://github.com/harshbopaliya/flitli/issues/127).
2. [#96](https://github.com/harshbopaliya/flitli/issues/96) Research: control list, screenshots or both. The answer sets [#128](https://github.com/harshbopaliya/flitli/issues/128)'s defaults.
3. [#94](https://github.com/harshbopaliya/flitli/issues/94) Drag and drop, and press-and-hold, for Photoshop and video timelines.
4. [#3](https://github.com/harshbopaliya/flitli/issues/3) "This one" and "open that": point at what is on screen in words.
5. [#129](https://github.com/harshbopaliya/flitli/issues/129) A webcam frame, off by default and only on your request.

## Phase 4: One place to set speed and your preferences

**Finished when** one setting chooses fast, balanced or smart, and your standing instructions reach every task.

1. [#130](https://github.com/harshbopaliya/flitli/issues/130) One speed setting: fast, balanced or smart. It sets the model, thinking, the small screen model, wait times and pointer speed, and `flitli bench` compares the three.
2. [#132](https://github.com/harshbopaliya/flitli/issues/132) Your own standing instructions for every task. Good first issue.
3. [#103](https://github.com/harshbopaliya/flitli/issues/103) A plugin folder for app command lines, the fast path that skips the screen.

## Phase 5: Long tasks that stay safe

The demo runs a long chain across Photoshop, the ChatGPT app and DaVinci Resolve. Long tasks need checks, memory of what was done, and a way back.

**Finished when** a 30-step task across three apps finishes, survives a dropped connection, and can be stopped and undone.

1. [#84](https://github.com/harshbopaliya/flitli/issues/84) Check each result before saying "done" ([PR #123](https://github.com/harshbopaliya/flitli/pull/123)).
2. [#131](https://github.com/harshbopaliya/flitli/issues/131) Run a second task while the first one waits.
3. [#90](https://github.com/harshbopaliya/flitli/issues/90) Continue a task after the connection drops.
4. [#86](https://github.com/harshbopaliya/flitli/issues/86) Get names and places right when creating files and folders.
5. [#42](https://github.com/harshbopaliya/flitli/issues/42) A small bar with Stop, Pause and the step count.
6. [#56](https://github.com/harshbopaliya/flitli/issues/56) A local log of steps, then [#15](https://github.com/harshbopaliya/flitli/issues/15) `flitli undo`. Undo needs the log, so build them in this order.
7. [#98](https://github.com/harshbopaliya/flitli/issues/98) Research: how often text on the screen misleads the agent.

## Phase 6: Any model, any computer

These can be built at any time, in parallel with the phases above.

- **More models:** [#4](https://github.com/harshbopaliya/flitli/issues/4) Google Vertex AI, [#9](https://github.com/harshbopaliya/flitli/issues/9) Amazon Bedrock, [#80](https://github.com/harshbopaliya/flitli/issues/80) newer OpenAI models.
- **More systems:** [#57](https://github.com/harshbopaliya/flitli/issues/57) macOS, [#58](https://github.com/harshbopaliya/flitli/issues/58) Linux, [#5](https://github.com/harshbopaliya/flitli/issues/5) one-click installers.
- **Faster start:** [#109](https://github.com/harshbopaliya/flitli/issues/109) a Rust version, for a quick start and one file to install.
- **More people:** [#105](https://github.com/harshbopaliya/flitli/issues/105) a Hindi README.

## Where to start

- **First contribution:** [#132](https://github.com/harshbopaliya/flitli/issues/132) standing instructions or [#105](https://github.com/harshbopaliya/flitli/issues/105) the Hindi README.
- **You like speed:** [#127](https://github.com/harshbopaliya/flitli/issues/127) instant window actions or [#82](https://github.com/harshbopaliya/flitli/issues/82) acting while the model writes.
- **You like voice and real-time systems:** [#125](https://github.com/harshbopaliya/flitli/issues/125) the talker, then [#126](https://github.com/harshbopaliya/flitli/issues/126) the language lanes.
- **You speak an Indian language:** [#49](https://github.com/harshbopaliya/flitli/issues/49), [#97](https://github.com/harshbopaliya/flitli/issues/97), or add tasks in your language to [#22](https://github.com/harshbopaliya/flitli/issues/22).
- **You design interfaces:** [#42](https://github.com/harshbopaliya/flitli/issues/42).
- **You have a Mac or Linux computer:** test [PR #114](https://github.com/harshbopaliya/flitli/pull/114) for [#57](https://github.com/harshbopaliya/flitli/issues/57) and [#58](https://github.com/harshbopaliya/flitli/issues/58).

## What matters most now

If you want to work on the most useful thing, take one of these, in this order: [#125](https://github.com/harshbopaliya/flitli/issues/125) the talker, [#127](https://github.com/harshbopaliya/flitli/issues/127) instant window actions, [#82](https://github.com/harshbopaliya/flitli/issues/82) acting while the model writes, [#126](https://github.com/harshbopaliya/flitli/issues/126) the language lanes, and [#22](https://github.com/harshbopaliya/flitli/issues/22) the test suite that measures them.
