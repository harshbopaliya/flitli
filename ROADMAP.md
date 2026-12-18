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
| Bug: newer OpenAI models reject `max_tokens` | new, see [N1](#new-work-without-an-issue-yet) |
| Bug: a file index test sometimes fails on Windows | new, see [N2](#new-work-without-an-issue-yet) |

## Stage 1: Fast and dependable (v0.4)

Thinking time is most of the wait, so we make fewer, smaller and earlier model calls. We measure first, so we know that each change helps.

**Finished when** the first step comes in under 2 seconds and 20 everyday tasks run as a repeatable test.

1. [#22](https://github.com/harshbopaliya/flitli/issues/22) Real-world test suite. Start small: 20 tasks in Hindi, Gujarati and English, then grow to 100 tasks in 10 languages.
2. Run the first step while the model is still writing. The screen agent already does this, the main agent still waits for the whole answer. New, see [N3](#new-work-without-an-issue-yet).
3. [#37](https://github.com/harshbopaliya/flitli/issues/37) Plan before the person stops speaking. Early speech-to-text is in `main`, early planning is not.
4. [#40](https://github.com/harshbopaliya/flitli/issues/40) Small fast model for routine screen steps. The router is in `main` but off by default (`screen_fast`). Left to do: measure it, log which model answered, and choose a good default.
5. [#60](https://github.com/harshbopaliya/flitli/issues/60) `flitli doctor --speed`, so people can see what is slow on their computer.
6. [#38](https://github.com/harshbopaliya/flitli/issues/38) Update the list of buttons and fields live instead of reading it again.

## Stage 2: Talk to it like a person (v0.5)

**Finished when** you can interrupt, correct or question Flitli by voice while it works.

1. [#47](https://github.com/harshbopaliya/flitli/issues/47) Stop when the person starts speaking.
2. [#48](https://github.com/harshbopaliya/flitli/issues/48) Keep listening during a task, so "no, the other folder" works. Build it after #47.
3. Get names and places right: say the name and the place before creating something, and ask when the name was unclear. New, see [N4](#new-work-without-an-issue-yet).
4. [#49](https://github.com/harshbopaliya/flitli/issues/49) Instant commands in all 22 languages. Hindi, Gujarati and English have scroll and key presses today.
5. [#51](https://github.com/harshbopaliya/flitli/issues/51) Say each step aloud, with mute. Today Flitli says what it will do first, not every step.
6. [#12](https://github.com/harshbopaliya/flitli/issues/12) Lakh, crore and Indian dates, and [#21](https://github.com/harshbopaliya/flitli/issues/21) a Hindi voice for typed Hinglish.
7. [#1](https://github.com/harshbopaliya/flitli/issues/1) Spoken replies in all 22 languages, and [#50](https://github.com/harshbopaliya/flitli/issues/50) Tamil and Urdu when Gemini Live is the voice.

## Stage 3: Safe enough to trust (v0.6)

**Finished when** you can see every step, stop at any moment, and undo a task.

1. [#42](https://github.com/harshbopaliya/flitli/issues/42) A small bar with Stop, Pause and the step count.
2. [#43](https://github.com/harshbopaliya/flitli/issues/43) A list of finished steps. It can share its data with #42.
3. [#56](https://github.com/harshbopaliya/flitli/issues/56) A local log of steps, then [#15](https://github.com/harshbopaliya/flitli/issues/15) `flitli undo`. Undo needs the log, so build them in this order.
4. [#46](https://github.com/harshbopaliya/flitli/issues/46) Show a box around the target before each click. The box is drawn in dry-run mode today, not in normal runs.
5. Show the full cost, with listening and speaking. New, see [N5](#new-work-without-an-issue-yet).

## Stage 4: Anyone can install it (v0.7)

**Finished when** a person who has never seen a terminal installs Flitli and finishes a task in under 3 minutes.

1. [#5](https://github.com/harshbopaliya/flitli/issues/5) One-click installers, Windows first. [#23](https://github.com/harshbopaliya/flitli/issues/23) is the same goal: the floating icon is done, the installer, tray menu and start with Windows are not.
2. [#7](https://github.com/harshbopaliya/flitli/issues/7) First-run setup in your own language.
3. [#8](https://github.com/harshbopaliya/flitli/issues/8) A wake word. `flitli live` already has a shortcut (Ctrl+Alt+O).
4. [#16](https://github.com/harshbopaliya/flitli/issues/16) Full use by voice alone and with a screen reader, tested with people who need it.
5. [#45](https://github.com/harshbopaliya/flitli/issues/45) More than one monitor. Only the main screen is captured today.

## Stage 5: More places, more skills (after v0.7)

- **Point and teach:** [#3](https://github.com/harshbopaliya/flitli/issues/3) "this one" and "open that", then [#44](https://github.com/harshbopaliya/flitli/issues/44) guide mode that shows you how without clicking.
- **Other systems:** [#57](https://github.com/harshbopaliya/flitli/issues/57) macOS, [#58](https://github.com/harshbopaliya/flitli/issues/58) Linux, [#14](https://github.com/harshbopaliya/flitli/issues/14) Android companion.
- **Offline and private:** [#18](https://github.com/harshbopaliya/flitli/issues/18) speech on your own computer, [#2](https://github.com/harshbopaliya/flitli/issues/2) translation for small local models.
- **For developers:** [#59](https://github.com/harshbopaliya/flitli/issues/59) screen agent as an MCP server, [#4](https://github.com/harshbopaliya/flitli/issues/4) Google Vertex AI, [#9](https://github.com/harshbopaliya/flitli/issues/9) Amazon Bedrock.
- **System settings:** [#24](https://github.com/harshbopaliya/flitli/issues/24) Wi-Fi, volume, brightness and more without clicking.

## Nearly done: check and close

[#39](https://github.com/harshbopaliya/flitli/issues/39) Prompt caching works for Claude and OpenAI and has tests. Left to do: a switch to turn it off, and a benchmark that shows the gain.

## New work without an issue yet

| | Work | Finished when | Size |
|---|---|---|---|
| N1 | **OpenAI: use `max_completion_tokens` for newer models.** `llm/openai_chat.py` always sends `max_tokens`, which models such as `gpt-5.5` reject. | Both kinds of models answer, other vendors still get `max_tokens`, with offline tests. | Small, good first issue |
| N2 | **Fix the file index tests that sometimes fail on Windows**, such as `test_filetree_incremental_sync_and_edits`. The cause is not known yet. It may be a real bug that misses a rename. | The cause is explained, and the tests pass 50 times in a row on Windows. | Medium |
| N3 | **Main agent: start the first step while the model is still writing.** `hands/agent.py` collects the whole reply before it acts. | The first complete line runs at once, risky steps still ask, no step runs twice, and `flitli bench` shows the gain. | Large |
| N4 | **Get names and places right.** In a real test, a spoken folder name became `Ed`, and the folder went into the home folder where nobody saw it. | Flitli says the name and the place, uses the Desktop for new things when no place was said, and asks when a name is unclear. | Medium |
| N5 | **Count speech in the task cost.** The total shows only the main model, not Sarvam's listening and speaking or the screen model. | The total includes them, or says which part is missing. | Small, good first issue |
| N6 | **Let people record Flitli.** The arrow and butterfly are hidden from all screen capture, so demo videos do not show them. | One setting shows them in recordings. They stay hidden by default, so the model never sees them. | Small, good first issue |
| N7 | **Ask before every upload or download with `curl`.** Some forms, such as `-F file=@name` or combined short flags, are not recognised. | Uploads and saved downloads ask first, through `app curl` and `run`, with tests. | Small |

## Where to start

- **First contribution:** N1, N5 or N6.
- **You speak an Indian language:** #49, or add tasks in your language to #22.
- **You like speed:** N3 or #60.
- **You design interfaces:** #42 and #43.
- **You have a Mac or Linux computer:** #57 or #58.
