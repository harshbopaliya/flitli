# Flitli roadmap

Flitli should let anyone use their computer by speaking in their own language: fast, safe, and without opening a terminal. This page says what we build next, in which order, and how we know a stage is finished.

Work is grouped into stages. Earlier stages matter more, but you can pick any free issue. Before you start, comment on the issue and read [CONTRIBUTING.md](CONTRIBUTING.md).

_Checked against `main` on 18 December 2026._

## The goals we measure

| Goal | Today | Target |
|---|---|---|
| From the end of your speech to Flitli's first step | about 4.1 s | under 2 s |
| A simple task, such as "make a folder", from start to finish | about 12.5 s | under 6 s |
| Everyday tasks that finish correctly | not measured | 90% of the task list in #22 |
| Cost of a simple task, voice included | about ₹0.50 (estimate) | shown exactly, then lower |
| From install to the first finished task | not measured | under 3 minutes (#7) |

The two times come from one real Hindi task on Windows with Claude Sonnet 5.5 and Sarvam. They are a starting point, not a benchmark. Measure your own with `FLITLI_TIMING=1` or `flitli bench`.

## Stage 0: Finish what is open

**Finished when** the open pull requests are merged or closed, and the known bugs are fixed.

| Work | State |
|---|---|
| [#52](https://github.com/harshbopaliya/flitli/issues/52) Black out passwords and private apps in screenshots | [PR #74](https://github.com/harshbopaliya/flitli/pull/74): good, needs a rebase and one privacy fix |
| [#13](https://github.com/harshbopaliya/flitli/issues/13) Fall back to another model on errors | [PR #71](https://github.com/harshbopaliya/flitli/pull/71): must also work for spoken tasks |
| [#11](https://github.com/harshbopaliya/flitli/issues/11) Say in plain words what a risky command will change | [PR #69](https://github.com/harshbopaliya/flitli/pull/69): the preview must never run the command |
| [#53](https://github.com/harshbopaliya/flitli/issues/53) Stop at sensitive apps | [PR #75](https://github.com/harshbopaliya/flitli/pull/75): the list of apps is being decided |
| [#80](https://github.com/harshbopaliya/flitli/issues/80) Bug: newer OpenAI models reject `max_tokens` | free, good first issue |
| [#81](https://github.com/harshbopaliya/flitli/issues/81) Bug: file index tests sometimes fail on Windows | free |

## Stage 1: Fast and dependable (v0.4)

Thinking time is most of the wait, so we make fewer, smaller and earlier model calls. We measure first, so we know that each change helps.

**Finished when** the first step comes in under 2 seconds and 20 everyday tasks run as a repeatable test.

1. [#22](https://github.com/harshbopaliya/flitli/issues/22) Real-world test suite. Start small: 20 tasks in Hindi, Gujarati and English, then grow to 100 tasks in 10 languages.
2. [#82](https://github.com/harshbopaliya/flitli/issues/82) Run the first step while the model is still writing. The screen agent already does this, the main agent still waits for the whole answer.
3. [#84](https://github.com/harshbopaliya/flitli/issues/84) Check that a task really worked before saying "done".
4. [#83](https://github.com/harshbopaliya/flitli/issues/83) A sense of time: the model knows the clock, the time used and the time limit.
5. [#87](https://github.com/harshbopaliya/flitli/issues/87) Wait for an app to load without asking the model again and again.
6. [#37](https://github.com/harshbopaliya/flitli/issues/37) Plan before the person stops speaking. Early speech-to-text is in `main`, early planning is not.
7. [#40](https://github.com/harshbopaliya/flitli/issues/40) Small fast model for routine screen steps. The router is in `main` but off by default (`screen_fast`). Left to do: measure it, log which model answered, and choose a good default.
8. [#38](https://github.com/harshbopaliya/flitli/issues/38) Update the list of buttons and fields live instead of reading it again.
9. [#90](https://github.com/harshbopaliya/flitli/issues/90) Continue a task after the connection drops.
10. [#91](https://github.com/harshbopaliya/flitli/issues/91) A pace setting: fast, normal or careful.

## Stage 2: Talk to it like a person (v0.5)

**Finished when** you can interrupt, correct or question Flitli by voice while it works.

1. [#47](https://github.com/harshbopaliya/flitli/issues/47) Stop when the person starts speaking.
2. [#48](https://github.com/harshbopaliya/flitli/issues/48) Keep listening during a task, so "no, the other folder" works. Build it after #47.
3. [#85](https://github.com/harshbopaliya/flitli/issues/85) Remember the last task, so "now rename it" works.
4. [#86](https://github.com/harshbopaliya/flitli/issues/86) Get names and places right when creating files and folders.
5. [#92](https://github.com/harshbopaliya/flitli/issues/92) Dictation: speak in your language and type the words into any app.
6. [#49](https://github.com/harshbopaliya/flitli/issues/49) Instant commands in all 22 languages. Hindi, Gujarati and English have scroll and key presses today.
7. [#51](https://github.com/harshbopaliya/flitli/issues/51) Say each step aloud, with mute. Today Flitli says what it will do first, not every step.
8. [#12](https://github.com/harshbopaliya/flitli/issues/12) Lakh, crore and Indian dates, and [#21](https://github.com/harshbopaliya/flitli/issues/21) a Hindi voice for typed Hinglish.
9. [#1](https://github.com/harshbopaliya/flitli/issues/1) Spoken replies in all 22 languages, and [#50](https://github.com/harshbopaliya/flitli/issues/50) Tamil and Urdu when Gemini Live is the voice.

## Stage 3: Safe enough to trust (v0.6)

**Finished when** you can see every step, stop at any moment, and undo a task.

1. [#42](https://github.com/harshbopaliya/flitli/issues/42) A small bar with Stop, Pause and the step count.
2. [#43](https://github.com/harshbopaliya/flitli/issues/43) A list of finished steps. It can share its data with #42.
3. [#56](https://github.com/harshbopaliya/flitli/issues/56) A local log of steps, then [#15](https://github.com/harshbopaliya/flitli/issues/15) `flitli undo`. Undo needs the log, so build them in this order.
4. [#46](https://github.com/harshbopaliya/flitli/issues/46) Show a box around the target before each click. The box is drawn in dry-run mode today, not in normal runs.
5. [#88](https://github.com/harshbopaliya/flitli/issues/88) Treat text from web pages and command output as data, not orders.
6. [#89](https://github.com/harshbopaliya/flitli/issues/89) Show the full cost, with listening, speaking and the screen model.
7. [#104](https://github.com/harshbopaliya/flitli/issues/104) A privacy-safe report to attach to a bug.

## Stage 4: Anyone can install it (v0.7)

**Finished when** a person who has never seen a terminal installs Flitli and finishes a task in under 3 minutes.

1. [#5](https://github.com/harshbopaliya/flitli/issues/5) One-click installers, Windows first. [#23](https://github.com/harshbopaliya/flitli/issues/23) is the same goal: the floating icon is done, the installer, tray menu and start with Windows are not.
2. [#7](https://github.com/harshbopaliya/flitli/issues/7) First-run setup in your own language.
3. [#8](https://github.com/harshbopaliya/flitli/issues/8) A wake word. `flitli live` already has a shortcut (Ctrl+Alt+O).
4. [#16](https://github.com/harshbopaliya/flitli/issues/16) Full use by voice alone and with a screen reader, tested with people who need it.
5. [#45](https://github.com/harshbopaliya/flitli/issues/45) More than one monitor. Only the main screen is captured today.

## Stage 5: More places, more skills (after v0.7)

- **More that Flitli can do:** [#101](https://github.com/harshbopaliya/flitli/issues/101) saved routines, [#102](https://github.com/harshbopaliya/flitli/issues/102) tasks and reminders for later, [#95](https://github.com/harshbopaliya/flitli/issues/95) web research with sources, [#94](https://github.com/harshbopaliya/flitli/issues/94) drag and drop.
- **Point and teach:** [#3](https://github.com/harshbopaliya/flitli/issues/3) "this one" and "open that", then [#44](https://github.com/harshbopaliya/flitli/issues/44) guide mode that shows you how without clicking. [#99](https://github.com/harshbopaliya/flitli/issues/99) Boxes, arrows and notes on screen, and [#100](https://github.com/harshbopaliya/flitli/issues/100) explaining selected text in your language.
- **Other systems:** [#57](https://github.com/harshbopaliya/flitli/issues/57) macOS, [#58](https://github.com/harshbopaliya/flitli/issues/58) Linux, [#14](https://github.com/harshbopaliya/flitli/issues/14) Android companion.
- **Offline and private:** [#18](https://github.com/harshbopaliya/flitli/issues/18) speech on your own computer, [#2](https://github.com/harshbopaliya/flitli/issues/2) translation for small local models.
- **For developers and the community:** [#103](https://github.com/harshbopaliya/flitli/issues/103) plugins for apps, [#93](https://github.com/harshbopaliya/flitli/issues/93) Flitli visible in screen recordings, [#105](https://github.com/harshbopaliya/flitli/issues/105) a Hindi README, [#59](https://github.com/harshbopaliya/flitli/issues/59) screen agent as an MCP server, [#4](https://github.com/harshbopaliya/flitli/issues/4) Google Vertex AI, [#9](https://github.com/harshbopaliya/flitli/issues/9) Amazon Bedrock.
- **System settings:** [#24](https://github.com/harshbopaliya/flitli/issues/24) Wi-Fi, volume, brightness and more without clicking.

## Research

Each one ends with a short written result and numbers, so later choices are based on facts.

- [#96](https://github.com/harshbopaliya/flitli/issues/96) The list of controls, screenshots, or both: which is most accurate, cheapest and fastest?
- [#97](https://github.com/harshbopaliya/flitli/issues/97) Does turning speech into English lose names and places? The result decides the default for [#86](https://github.com/harshbopaliya/flitli/issues/86).
- [#98](https://github.com/harshbopaliya/flitli/issues/98) How often does text on the screen mislead the agent? The result shows how well [#88](https://github.com/harshbopaliya/flitli/issues/88) works.

## Nearly done: check and close

- [#60](https://github.com/harshbopaliya/flitli/issues/60) `flitli doctor --speed` is in `main`, with tests. Check it against the issue and close it.
- [#39](https://github.com/harshbopaliya/flitli/issues/39) Prompt caching works for Claude and OpenAI and has tests. Left to do: a switch to turn it off, and a benchmark that shows the gain.

## Where to start

- **First contribution:** [#80](https://github.com/harshbopaliya/flitli/issues/80), [#89](https://github.com/harshbopaliya/flitli/issues/89), [#93](https://github.com/harshbopaliya/flitli/issues/93) or [#105](https://github.com/harshbopaliya/flitli/issues/105).
- **You speak an Indian language:** [#49](https://github.com/harshbopaliya/flitli/issues/49), [#97](https://github.com/harshbopaliya/flitli/issues/97), or add tasks in your language to [#22](https://github.com/harshbopaliya/flitli/issues/22).
- **You like speed:** [#82](https://github.com/harshbopaliya/flitli/issues/82) or [#87](https://github.com/harshbopaliya/flitli/issues/87).
- **You design interfaces:** [#42](https://github.com/harshbopaliya/flitli/issues/42), [#43](https://github.com/harshbopaliya/flitli/issues/43) or [#99](https://github.com/harshbopaliya/flitli/issues/99).
- **You have a Mac or Linux computer:** [#57](https://github.com/harshbopaliya/flitli/issues/57) or [#58](https://github.com/harshbopaliya/flitli/issues/58).

## What matters most now

If you want to work on the most useful thing, take one of these five, in this order: [#22](https://github.com/harshbopaliya/flitli/issues/22) the test suite, [#82](https://github.com/harshbopaliya/flitli/issues/82) the first step while the model writes, [#84](https://github.com/harshbopaliya/flitli/issues/84) checking that a task worked, [#85](https://github.com/harshbopaliya/flitli/issues/85) remembering the last task, and [#83](https://github.com/harshbopaliya/flitli/issues/83) a sense of time.
