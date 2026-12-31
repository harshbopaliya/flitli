<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/flitli-logo-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="assets/flitli-logo-light.png">
    <img src="assets/flitli-logo-light.png" alt="Flitli" width="440">
  </picture>
</h1>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache%202.0-blue" alt="License: Apache 2.0"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-blue?logo=python&logoColor=white" alt="Python 3.11 or later">
  <img src="https://img.shields.io/badge/platforms-Windows%20%7C%20macOS%20%7C%20Linux-555" alt="Windows, macOS and Linux">
  <img src="https://img.shields.io/badge/languages-22%20Indian%20%2B%20English-orange" alt="22 Indian languages and English">
</p>

<p align="center"><b>Speak in your language. Your computer does the rest.</b></p>

<p align="center">English · <a href="README.hi.md">हिन्दी</a></p>

**[Live voice setup and measured latency](VOICE.md)** covers streaming speech, Gujarati-to-English tasks, model discovery, optional local voices for 22 Indian languages plus English, and costs.

For microphone input from a local transcription server, see [local speech setup](VOICE.md#local-microphone-and-speech). Language support depends on the installed model.

The [real-time controls](PHASE2.md) check numbered targets again just before a click or drag. Right-click the butterfly and choose **Annotate screen** to [draw and highlight](PHASE3.md). To use a smaller first-turn model for short tasks, see [cost routing](PHASE4.md).

Flitli is an open-source voice agent for your computer. Say what you want in Hindi, Tamil, Bengali, Hinglish or any of the 22 scheduled Indian languages, or in English, and it does the task: makes the file, sorts the photos, converts the document, fills the web form. Then it tells you what it did, in your language.

It is built for people who are not technical. They never see a terminal, a command or a model name. Under the hood Flitli works through the command line and the browser's text wherever it can, because that is faster and far cheaper than reading screenshots.

It works with any AI model: Claude (the default, `claude-haiku-5-5`, the fastest Claude), OpenAI, Gemini, Sarvam, DeepSeek, Kimi, Mistral, Grok, MiniMax, models on Azure, Amazon Bedrock or Google Cloud Vertex AI, anything on OpenRouter, or a free model on your own computer with Ollama.

> **Status: early preview.** Flitli is young and changes quickly. Please [open an issue](https://github.com/harshbopaliya/flitli/issues) when something breaks.

## What works today

| Part | Status |
|---|---|
| `flitli do`: type or speak a task; it is done with shell commands, app CLIs and the browser | preview |
| Speech in all 22 scheduled Indian languages, Hinglish and English (Sarvam) | preview |
| Spoken replies in 11 Indian languages and English (Sarvam) | preview |
| 20 model providers, cloud and local | works |
| Local index of your folders for fast "find my resume" lookups | works |
| Screen agent in any Windows app: reads the app's buttons and fields, clicks by number, screenshots only when needed | preview |
| See what it does: pink arrow with a flying butterfly, sparkles and click ripples, letter-by-letter typing, step captions, glowing screen edge | preview |
| Instant commands with no model call ("scroll down", "ctrl s dabao") | preview |
| Instant window moves and settings on every monitor, no model call ("4 windows banao", "dusri screen pe le jao", "awaaz kam karo"), Windows | preview |
| Choice of voice layer: Sarvam, Gemini Live or OpenAI live | preview |
| A live talker answers at once and passes the work to the agent, which you can correct or stop by voice (two lanes) | preview |
| Always listening between tasks: just speak, no click (`flitli live --always-listen`) | preview |
| Answers within a second while it works, on every talker (Skydive speed) | [on the roadmap](ROADMAP.md) |
| One-line install on Windows ([below](#install-on-windows)); signed one-click installers | preview; signing [on the roadmap](https://github.com/harshbopaliya/flitli/issues/5) |

## Live voice setup

Run `flitli live --setup` to pick a language, voice service, speed and task model for this session. You can type an exact model ID in the model field. Turn on listening between tasks only if you want the microphone to stay open. Click the butterfly to speak, or right-click it to type a task.

For example, with a Sarvam key and an installed Ollama model:

```powershell
flitli live --language gu --voice-layer sarvam --talker sarvam --provider ollama:qwen3 --english-brain --speed fast --stream-input --controls-only
```

Try “ડાઉનલોડ્સ ફોલ્ડર ખોલો”. In English task mode, Sarvam translates speech into English and translates the talker's and agent's English replies back into Gujarati. The model must follow Flitli's JSON tool instructions. Gemini Live and OpenAI Live can instead speak directly and send English task briefs to the agent. Choose a fixed Indian language for this mode. Use `--translate sarvam`, `--translate gemini` or `--translate openai` to override the default reply translator. Without English task mode, multilingual models can answer directly in Gujarati, avoiding an extra translation call.

Translation can change names. Check the exact paths and actions before approving changes. Unsupported voices use captions. A local task model still sends speech to the voice service and text to any cloud translator. With `--stream-input`, speech is sent during recording. With `--controls-only`, the desktop model receives accessible labels without screenshots. Use `--no-screen` to disable the screen agent.

## Desktop controls and live explanations

The top-center bar opens at launch unless hands-free listening is enabled. Drag the Flitli grip to move it. Enter submits, Shift+Enter adds a line, and Escape minimizes with your draft intact. Right-click the butterfly and choose **Type a task** to reopen it. During a foreground task the editor requests a pause and sends a correction to the next agent step. An action already running can finish. The Voice button starts recording and unmutes the mic.

| Try in the bar | Result |
|---|---|
| `/note આજે સાંજે ૫ વાગ્યે મીટિંગ છે` | Display a movable, selectable local note without a model call. |
| `/guide Where is the Save button?` | Ask the screen model to locate it. The dedicated guide route rejects clicks, keys and typing. Windows draws a ring. Other desktops show instructions. |
| `/clear` | Clear the note, ring and diagram locally. |
| “Write three ideas on screen in Gujarati, white on navy” | A live talker can use the screen note tool. Color and font size can be changed in follow-ups. |

Use `flitli live --speed fast --action-speed careful` for faster model selection with slower pointer and typing. Action speeds are `auto`, `careful`, `normal` and `quick`. For instructions without edits use the explicit `/guide` prefix. Ordinary requests are interpreted by the talker and can perform actions. See [architecture comparison](SKYDIVE-COMPARISON.md).

Install the optional desktop dependencies with `python -m pip install -e ".[voice,screen]"`. Start with `flitli live --setup`. Right-click the butterfly to mute input without stopping a task. A red dot means muted. This is a software mute; a running task can still hold the audio device open. Speech already sent cannot be recalled.

Ask “Explain DNS in a diagram”, then “Make that simpler” or “Clear the diagram”. Live talkers can show up to six connected labels. The panel also has a close button. This is a flow diagram, not a freehand drawing surface.

| Desktop | Available paths | Requirements and limits |
|---|---|---|
| Windows | UI Automation, guarded screenshots, pointer overlay, window management | Use the screen extra. Some elevated apps block control. |
| macOS (experimental) | System Events accessibility labels, keyboard and pointer, compact captions, zoom, minimize, snap, tile, move across displays | Allow Accessibility and Automation for the launching app and microphone access for voice. Tiling uses standard windows of the foreground app. |
| Linux X11 (experimental) | AT-SPI controls, keyboard and pointer, compact captions, zoom, snap, tile, move across displays | Install the distribution's PyAT-SPI bindings, Tk, PortAudio, wmctrl and xprop. On Debian/Ubuntu use `python3-pyatspi python3-tk libportaudio2 wmctrl x11-utils` and a system Python venv created with `--system-site-packages`. Enable desktop accessibility. |
| Linux Wayland | Voice, shell and browser tools where installed | Native input and window placement are disabled. |

The experimental agents send the selected model accessibility labels for the foreground window. They stop on a private or unreadable window and do not send desktop screenshots. Apps with custom canvases, games and image editors can lack accessible controls. Use the CLI or browser tools when available. Test with a disposable document before using real work.

See [Phase 1 demo coverage](PHASE1.md) for checks and remaining gaps.

## Install from a checkout

On Windows, macOS or Linux, use Python 3.11 or newer with Tk. Linux desktop control needs X11 and the system packages listed above. Run these commands from the project directory.

```sh
python tools/install_desktop.py --dry-run
python tools/install_desktop.py
```

The installer creates a dedicated environment under `~/.local/share/flitli/desktop`, checks desktop and audio imports, and prints the command to launch setup. It preserves existing keys in `~/.config/flitli/.env`. To use pre-downloaded dependencies, pass `--wheelhouse PATH` with the build and runtime wheels for your platform. Installing offline does not make cloud voice services local.

## Install on Windows

Open PowerShell (no admin needed) and paste this one line:

```powershell
irm https://raw.githubusercontent.com/harshbopaliya/flitli/main/install.ps1 | iex
```

It installs [uv](https://docs.astral.sh/uv/) if you don't have it, installs Flitli from this repository with Python 3.12 and the `voice` and `screen` extras in its own environment, adds **Flitli** to your Start menu (it runs `flitli live`), makes `~/.config/flitli/.env` from [`.env.example`](.env.example) if you have none, and runs `flitli doctor`. Then put your keys in that file (see [Quick start](#quick-start)). Run the same line again to upgrade. To see the steps without changing anything, set `$env:FLITLI_INSTALL_DRY_RUN = "1"` first. Read the script before you run it: [`install.ps1`](install.ps1).

## Quick start

Python 3.11 or later, on Windows, macOS or Linux:

```bash
git clone https://github.com/harshbopaliya/flitli && cd flitli
python -m venv .venv
source .venv/bin/activate           # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -e ".[voice]"
```

Put a key for Indian-language speech and one for a model (any model in [Models](#models) works) in a file named `.env` in the folder you run Flitli from, or in `~/.config/flitli/.env`. Copy [`.env.example`](.env.example), which lists every key name and setting with a short explanation, and fill in your keys. Git ignores `.env`, so it never leaves your computer:

```bash
cp .env.example .env                # Windows PowerShell: copy .env.example .env
```

```bash
SARVAM_API_KEY=...
ANTHROPIC_API_KEY=...
```

Environment variables work too, and win over the file. Check what Flitli found:

```bash
flitli doctor
flitli models                       # list the models your configured keys can use
```

Then just run `flitli` and type tasks one after another, or ask once:

```bash
flitli
flitli do "मेरे Downloads के सारे PDF एक नए फ़ोल्डर में डाल दो"
flitli do --voice --speak                                  # speak the task, hear the answer
flitli do --provider sarvam:sarvam-105b "Desktop par hello.py banao jo Namaste print kare"
flitli do --provider ollama:qwen3 "convert report.docx in Documents to PDF"   # free, on your computer
```

Or keep Flitli on screen and just talk to it:

```bash
flitli live
```

Want to see it first, with no keys? `flitli live --demo` plays a scripted tour of the pointer: nothing is clicked or typed.

Only the Flitli icon appears, small, above every app in the bottom-right corner. Click the idle butterfly or hold **Ctrl+P+K** together on Windows to start continuous listening. Flitli shows replies as temporary text and speaks them aloud. Listening resumes after each reply. Use the shortcut again to switch it off. Talk over the answer and it stops at once and takes what you say as the next task; headphones keep its own voice out of the microphone, and `--no-barge-in` turns this off. A thin ring around the icon shows that it is listening, working or speaking. When it needs your OK it asks aloud; say "haan" or "nahi" (or click the icon for yes). While it works on screen you see everything: an orange arrow with the butterfly flies to each spot, a ripple shows each click, a bubble shows the text as it is typed, a caption says the current step, and the screen edge glows. When you name no place, a new folder or file goes in the folder open in front of you (a File Explorer window or your VS Code project), else on the Desktop, and Flitli says where before making it. It reuses an app that is already open, asks once before opening one, types into a new tab instead of your open work, and never closes what you had open without asking. Click the icon or press Esc twice to stop. If you move the mouse, Flitli waits until it rests for 2 seconds and then goes on. Right-click it to type a task, turn **Always listen** on or off, or quit. With `flitli live --always-listen` (or `always_listen = true`) you don't need to click first: between tasks the microphone stays open and you just speak. With streaming input enabled, audio is sent during detected speech. Between tasks the microphone pauses while Flitli speaks. While a task runs, a small pill above the icon shows the step ("Working · Step 3 of 6") with **Pause** and **Stop**: Pause lets the current step finish and then waits until you press Resume; Stop ends the task after the current step. The pill is hidden from Flitli's own screenshots; `status_pill = false` hides it.

**A talker in front, the agent behind it (two lanes).** When a Gemini Live or OpenAI Realtime key is set, `flitli live` puts that live model in front as the **talker**: it hears you, answers in a sentence right away ("Theek hai, Chrome khol raha hoon") and hands the work to Flitli's agent, the **doer**, with a full English brief that keeps names and paths exactly as you said them. While the doer works you can keep talking: a change goes to the running task before its next step, "ruko" or "stop" stops it, "abhi kya kar rahe ho?" is answered from its latest steps, and window moves ("bada karo", "dusri screen pe le jao") happen at once without the doer. The talker remembers the conversation, so "ab iska naam Project kar do" after "Drafts naam ka folder banao" names the Drafts folder. Now and then it says one short line about the progress. Questions that need your yes are still asked aloud and only your own spoken or clicked yes answers them. What the agent reads on pages and in commands reaches the talker only as notes marked as data. A Gemini Live or OpenAI Realtime talker answers in its own voice, played as it streams in, so you hear it as soon as its first words arrive instead of waiting for a second text-to-speech call; `--no-talker-voice` (or `talker_voice = false`) reads its words with the usual voice instead. `--no-lanes` (or `lanes = false`) goes back to one agent doing everything; without a Gemini, OpenAI or Sarvam key, Flitli works as before.

**The talker for your language.** Flitli picks the talker by the language you speak: Gemini Live for Hindi, Bengali, Marathi, Telugu, Gujarati, Kannada, Malayalam, Punjabi, Odia, Nepali, Konkani, Maithili, Sindhi and English, and the Sarvam talker for Tamil, Urdu, Assamese, Bodo, Dogri, Kashmiri, Manipuri, Sanskrit and Santali. The Sarvam talker streams your speech to Sarvam (you see the words as you speak; only the final words start work), a small fast model answers with the same tools, and Sarvam Bulbul speaks; where Bulbul has no voice yet, the reply is shown and Flitli says so once. Switch language mid-conversation and the talker changes with you, keeping the conversation so far. If a live model hears nothing twice in a row, or its server refuses the session, Flitli switches to the Sarvam talker and says so. When a talker's key is missing, another one takes its place. `--talker gemini-live|openai-live|sarvam` (or `talker = "..."`) picks one for every language. The table, with the date it was checked against each provider's language list, is `TALKER_BY_LANGUAGE` in `src/flitli/constants.py`. `FLITLI_TIMING=1` prints the time to the talker's first line.

**Talk to it while it works.** With `--stay-connected` (or `stay_connected = true`), one Gemini Live or OpenAI Realtime session stays open from your first word to the final reply. Flitli tells it each step, so "abhi kya kar rahe ho?" gets a short spoken answer while the task goes on. The moment you start talking mid-task, the next step waits until your words are understood: "ruko", "bas" or "stop" on its own stops the task, and anything else ("not that file, the PDF") is a correction the task follows. Audio goes to the session only while you speak, because both providers bill by audio time, and the session closes after two minutes with nobody speaking (`session_idle_s`), when the task ends, or on Esc. The audio time of each session is shown with the task's cost.

**Two tasks at once.** With the talker on, you can start a second task while the first one waits: "let the poster generate; meanwhile, remove the background in Photoshop". Up to three tasks run at once, each with a number the talker can use ("stop the image one"). A task whose next step needs a slow app (a generation, a download, a page loading) waits for its window to change, with no model calls, and the other tasks work meanwhile. Only one task uses the mouse and keyboard at a time; commands and files run side by side, and questions come one at a time. When a task finishes in the background, the talker says so in one short line once you stop speaking. "Stop" with no number, or Esc, stops every task before its next step.

**Names and places.** Before Flitli makes a folder or a document, it says the name and the place ("Making the folder "Demo" in your Desktop"). In `flitli live`, new folders and documents go on your real Desktop (also with OneDrive) unless you name a place or pass `--cwd`. A folder name that may be misheard, such as one or two letters ("Ed"), gets one short question first. Keep your own words (names of people, shops, projects) with `flitli words add "Rajkot Traders"`: they live in `~/.config/flitli/words.txt` on your computer, and the model is told to spell them your way.

**Undo the last task.** Say "undo" ("wapas karo", "પાછું કરો") or run `flitli undo`, and Flitli shows what the last task changed in your folders and, after your yes, puts it back: moved and renamed files go back, replaced files get their old version, files Flitli deleted come out of its bin, and new files and folders go into the bin. Flitli notices these changes by listing your folders (names, sizes and times, never contents) before and after each task. Its own deletes go to its bin (`~/.flitli/undo/`, kept for 30 days) instead of being lost; a file deleted some other way can't come back, and undo says so.

**When the connection drops.** Flitli saves a task's progress after each turn (in `~/.flitli/tasks/`, with no pictures and no key values). If the connection drops mid-task, say or type "continue" ("aage badho", "jaari rakho", "આગળ વધો" work too) and it goes on from where it stopped, with the same conversation. A step that had started but may not have finished is asked about before it runs again. The file is deleted when the task ends, finished or stopped.

**Your own instructions for every task.** Write the things you say every time, like "save new files in D:\Work", "reply in Gujarati" or "never open Edge", in `~/.config/flitli/instructions.md` (or `instructions = "..."` in `config.toml`, or `--instructions-file PATH`). Flitli adds them to every task: the agent, the screen agent and the talker all see them as your preferences. Up to 2,000 characters are used; longer text is cut with a warning. They never switch off a safety check: risky steps still ask you, whatever the text says. `flitli doctor` shows whether they are loaded.

**Recording a demo.** By default the butterfly, the arrow and the captions are hidden from all screen capture, so the model never sees Flitli in its own screenshots. That also hides them from screen recorders, so a recorded demo looks like things happen by themselves. To record a demo where the overlay is visible, run `flitli live --show-in-recordings` (or set `show_in_recordings = true` in `~/.config/flitli/config.toml`). It stays off by default. Even with it on, Flitli hides the overlay for the instant it takes its own screenshot, so the model still never sees itself. Windows 10 (version 2004) or later.

**Looking through the webcam.** Ask "how many fingers am I holding up?" and Flitli can take one still picture from your webcam and answer from it. It is off by default: turn it on with `--camera` (or `camera = true`), and install the camera extra once with `pip install -e ".[camera]"`. Flitli takes a picture only when your own words ask it to look at you, or you say yes when it asks. The picture goes to the model once, is never saved, and each use shows in the caption. The camera light works as it always does on your computer. A model that can't read pictures (Sarvam's chat models) is never sent one.

To let it use websites, install [agent-browser](https://github.com/vercel-labs/agent-browser) once: `npm install -g agent-browser && agent-browser install`. To act on a site where you are already signed in, opt in with `flitli do --browser-profile "..."` (or `--browser-cdp 9222`): Flitli asks permission first, tells you what the model can see, and never enters passwords.

No key yet? `flitli do --provider fake "hi"` runs a scripted demo with no network.

## Speed and cost

**One speed setting.** `--speed fast`, `balanced` (the default) or `smart` (`speed = "..."` in `config.toml`, or `FLITLI_SPEED`) sets several things at once:

| | fast | balanced | smart |
|---|---|---|---|
| Brain and screen model | the vendor's usual one | the vendor's usual one | Claude Sonnet with a Claude key, else the usual one |
| Thinking first (`reasoning`) | off | off | medium |
| Routine screen steps | a small model (Gemini 2.5 Flash when Gemini reads the screen) | the screen model | the screen model |
| Wait after a screen step, screen quiet time | 0.4 s, 0.2 s | 0.7 s, 0.35 s | 0.9 s, 0.5 s |
| Pointer flight | quicker | normal | normal |

Anything you set by hand (`--provider`, `--screen`, `--reasoning`, `screen_fast`) wins over the speed. The models per vendor are in `SPEED_MODELS` in `src/flitli/constants.py`. `flitli doctor` shows the speed in use, and `flitli bench --speed fast --speed balanced --speed smart` runs the same tasks at each speed and prints time, cost and how many finished, with which model answered each reply and how often the prompt cache was hit. `prompt_cache = false` (or `FLITLI_PROMPT_CACHE=off`) stops asking Claude and OpenAI to reuse the repeated start of each prompt, to measure what the cache saves; Gemini caches by itself either way.

`flitli live` keeps the model's connection open from one task to the next, so a task no longer starts with a new DNS, TCP and TLS set-up (often half a second to a second on a phone's hotspot); while you use it, a small request every 25 seconds stops the server from closing it, and after 10 minutes without a task it is left to close. Replies that end with `[DONE]` (OpenAI and compatible providers) are now read to their end, so even within one task the next reply reuses the connection. Speech-to-text (Sarvam, and OpenAI-style services such as Groq) goes through the same kept-open connection, and `flitli live` opens it, and the screen model's, at start, so the first thing you say and the first screen step skip the set-up too. After the computer sleeps, the kept-open connection is dead without knowing it, so the first task after waking used to wait up to two minutes for an answer on it; now Flitli notices the sleep (its 25-second timer ran far too late by the wall clock) and the next task opens a fresh connection at once. `keep_warm = false` (or `FLITLI_KEEP_WARM=off`) turns the kept-open connection off. To see what it saves on your network, run `flitli doctor --net`: it times a new connection to each service (the model, the screen model, speech-to-text) against a kept-open one, with a HEAD and no key, so nothing is charged.

**OpenAI's Fast mode (off by default).** `flitli live --fast-mode` (or `fast_mode = true`, `FLITLI_FAST_MODE=on`) asks OpenAI's own API for its Fast mode (`service_tier: "fast"`, formerly priority processing) for OpenAI models: quicker answers, billed at a higher rate, about twice the standard price for most models, which Flitli's cost lines don't add yet. Other providers and proxies are sent nothing new. A model that has no Fast mode is asked again without it, once, and then never sent it. (Idea from BUA Dive's Codex Fast mode.)

Every model answers with its thinking turned off by default (`reasoning = "off"`): a model that thinks first makes every step wait seconds before its first word, and the thinking is billed as output. Flitli sends each provider its own "no thinking" setting (OpenAI `reasoning_effort: "none"`, Gemini `thinkingLevel: "minimal"`, Claude thinking off and effort `low`, Sarvam, DeepSeek, OpenRouter, Ollama and vLLM their own), and steps down by itself when a model refuses one. A hard task may want more: `--reasoning low`, `medium` or `high`, or `default` to send nothing and let the provider decide (`reasoning = "..."` in `config.toml`, or `FLITLI_REASONING`).

Measure it on your own connection:

```bash
flitli doctor --speed                                     # one short call: first word, total, tokens, cost
flitli doctor --speed --runs 3 --provider anthropic:claude-haiku-5-5 --provider gemini:gemini-3.5-flash
flitli doctor --speed --provider openai:gpt-6.1-terra --reasoning off --reasoning default   # thinking on vs off
flitli doctor --live                                      # try Gemini Live, OpenAI Realtime and Sarvam with one short turn each
flitli doctor --hear                                      # say one sentence: what each live voice service heard
flitli bench --provider anthropic:claude-haiku-5-5 --provider anthropic:claude-sonnet-5-5   # whole tasks
flitli bench --speed fast --speed balanced --speed smart                                  # the three speeds
```

`flitli bench` runs a set of real tasks in a temporary folder (risky steps are declined) and shows, per task, the total time, model calls, time to the first word, tokens and cost in rupees, then one line per model and reasoning setting to compare. `--tasks my_tasks.json` uses your own tasks, `--output run.json` saves the numbers, and `flitli bench --compare run1.json run2.json` compares two saved runs. `flitli bench --dry-run` runs the same tasks offline with a scripted model, no key needed.

`flitli eval` checks whether tasks really get done: 10 everyday file tasks in 10 Indian languages, each in a throwaway folder that is checked afterwards, with the success rate, time and cost per model. See [BENCHMARKS.md](BENCHMARKS.md).

## Search local files offline

Search file and folder names without a model, API key or internet connection.

```sh
flitli search "resume"
flitli search "*.pdf"
flitli search "invoice" --limit 5
flitli search "project" --refresh
```

Matching ignores case. All words must occur in the same name. Quote wildcards
so your shell passes them to Flitli. Folder paths end with a separator.
The default limit is 30 results. Use a positive integer to change it.

The first search builds the local index in the configured data directory.
It covers common home folders such as Documents and Downloads, falling back
to the home directory if none exist. It skips some folders and has depth
and size limits. The index refreshes after an hour. Use `--refresh` to see
recent changes immediately. Searches never read file contents.

### File type, size and local modification date

```sh
flitli search --type pdf --modified last-week
flitli search --type image --modified yesterday
flitli search "invoice" --min-bytes 1024 --limit 5
flitli search --type pdf --watch
```

The agent understands `find "photos from yesterday"` and `find "PDFs from last week"`.
Last week means the previous Monday through Sunday in local time. Types use
file extensions. Filters return regular files. In agent queries, use `from`
before a date. For example, `meeting today` matches both words in the name,
while `meeting from today` filters by modification date.

Plain name and wildcard searches reuse the cached index until `--refresh`
or hourly expiry. Refreshes and metadata filters reuse unchanged directory
listings and check file size, extension and modification time locally.

`--watch` polls every 30 seconds until Ctrl+C and prints changed result lists.

## How it works

```mermaid
flowchart LR
    U[You speak or type<br/>any of 22 languages] --> STT[Speech to text<br/>Sarvam saaras:v4]
    STT --> M[Model<br/>any provider]
    M -->|1. cheapest| SH[Shell<br/>files, folders, code]
    M -->|2.| APP[App CLIs<br/>LibreOffice, Godot, Blender...]
    M -->|3.| BR[Browser<br/>agent-browser, page as text]
    M -->|4. last resort| GUI[Screen<br/>controls list, click #N]
    SH & APP & BR -->|results as text| M
    M --> R[Reply in your language<br/>text and voice]
```

The model writes one action per line (`run`, `app`, `browser`, `find`, `tree`, `ask`, `say`, `done`). Each action runs, its result goes back to the model as text, and the loop continues until the task is done:

1. **Shell commands** (PowerShell on Windows, sh on macOS and Linux) for files, folders, settings and code.
2. **An app's own command line.** `src/flitli/hands/apps.py` finds LibreOffice, Microsoft Office, Tally, Godot, Blender, VS Code, Inkscape, GIMP, Photoshop, ffmpeg, ImageMagick, pandoc, 7-Zip, VLC, OBS, OBS WebSocket, Zoom, WhatsApp, curl, yt-dlp, Tesseract, Calibre, HandBrake, git, Python, Node, winget and Homebrew when they are installed. You can add your own app as one TOML file in `~/.flitli/apps/` (see CONTRIBUTING.md).
3. **The browser** through [agent-browser](https://github.com/vercel-labs/agent-browser): the page comes back as text with a reference for each element, so the model clicks `@e3` instead of reading a screenshot.
4. **The screen**, only for what none of the above can reach. Flitli reads the front window's buttons and fields from Windows UI Automation (about 50 ms) and the model answers "click #12", so most steps need no screenshot; a picture is sent only when the list is not enough. The picture goes as a JPEG, which takes a few milliseconds to make and is about a third the size of a PNG; `screenshot_format = "png"` in `config.toml` (or `FLITLI_SCREENSHOT_FORMAT=png`) sends PNG instead. Plain commands such as "scroll down" or "ctrl s dabao" run at once with no model call. Pass `--dry-run` to `flitli do` or `flitli live` to plan and highlight screen steps without clicking or typing. Flitli also watches the screen live (several frames a second, compared in a few milliseconds), shows the model the newest frame once the screen settles, and runs each step the moment the model has written it, even mid-answer. The butterfly flies to each spot first; risky steps ask you; moving the mouse makes it wait, and pressing Esc twice stops it. Point and say "this": when you start to speak, Flitli notes what the mouse pointer is on, so "isko PDF bana do" with the pointer on a file in File Explorer or on the Desktop converts that file. The note is added only when your words point ("this", "that", "yeh", "isko", "aa", "pelu" and the like, in the 22 languages), and only for spoken tasks. It can also drag: a file into a folder, a slider, a clip on a timeline. A drag presses at the start, moves in small steps so the app sees the pointer travel, and lets go at the drop, and the button is always released, even if a move fails. A drop into the Recycle Bin, or into a place Flitli can't name, asks you first. Some apps miss fast drags: raise `drag_pause_ms` (default 20) in `config.toml`. For a button that must stay held, as in some games, the screen agent can press and later release. Every screen step goes into a local log (`~/.flitli/audit.jsonl`: the app, the action, the target and the result; never a screenshot, and typed text only as its length). `flitli audit` lists the last task's steps, and `flitli audit --undo` reverses what it can, newest first: typed text (Ctrl+Z), scrolling, bold or italic, and an app Flitli opened (it asks first). It says which steps stayed and why, since a click or a sent message can't be taken back. The same list is in the icon's right-click menu. `audit_log = false` turns the log off.

**Every monitor, watched.** The screenshot the model clicks on is of the monitor the front window is on, so a window on a second screen (also one left of or above the main screen) is seen and clicked right. When a picture is sent, the other monitors that changed since the model last saw them go along as smaller pictures, for context; monitors that did not change are not sent again, and a monitor with a private app on it is never sent. When the front window turns up on another monitor, the model and the live talker are told ("the front window is now on monitor 2"). `FLITLI_TIMING=1` prints the picture bytes sent.

**Done once, repeated with no model.** When a screen goal ends well and every step named a control from the list (or was a key, typed text or a wait), with nothing risky, Flitli keeps the steps by each control's kind and name in `~/.flitli/skills.json`, on this computer only. The same goal in the same app next time runs those steps with no model call, finding each control again by name, so a button that moved still works. The first step that can't find its control, changes nothing or misses what it should show hands the rest to the model, which is told what was already done; a saved way that goes wrong twice is dropped. The file holds the text that was typed, so delete it to forget everything, or set `FLITLI_SKILLS=0` to turn this off. Within one answer, a step can also say what it expects to see (`"expect": "Save As"`): when those words don't show, the rest of the answer is skipped and the model looks again.

**Waiting for words, not seconds.** A screen step can wait until words show or go: `{"action": "wait", "gone": "Uploading", "seconds": 30}` or `"until": "Save|Retry"`. Flitli reads the front window's controls about three times a second with no model call, and runs the next step the moment it is true; the text typed in the focused box does not count, so after typing "rust" a wait for "rust" waits for the results. When the time runs out, the rest of that answer is skipped and the model looks again. Without a control list it waits one second, as before. (Idea from BUA Dive's semantic waits.)

**A playing video doesn't hold every step.** After each screen step Flitli waits for the screen to rest before it looks again. The screen's small grey copy is now split into 40 tiles: a tile that kept changing before the step (a playing video, a spinner, an animated ad) is left out of that wait, so a YouTube page no longer makes each step wait the full 3 seconds. A change anywhere else still counts, and when more than half the screen is moving nothing is left out. `FLITLI_IGNORE_MOVING=0` turns this off. (Idea from BUA Dive's tile watcher.)

**Open the app while you finish the sentence (off by default).** With `flitli live --early-open` (or `early_open = true`, `FLITLI_EARLY_OPEN=on`), when the live text says "open Notepad and ..." (also "notepad kholo aur ...", "notepad kholo ane ..."), Flitli opens Notepad as soon as you go on past the app's name, while you are still saying the rest. The task is then told Notepad is already open and not to open it again, and a final text that lost the rest ("open Notepad") doesn't open a second copy. Only opening an app this way is done early; everything else still waits for the final text. It needs a talker that shows live text (Sarvam). (Idea from BUA Dive, which sends the sentence so far into the run every few words.)

**"Where is Save?" with no model call.** "Where is the Save button?", "show me where Report.pdf is", "save kahan hai", "सेव कहाँ है", "save kya che" or "સેવ ક્યાં છે" circles that control in the front window at once, read from its control list. When no control or more than one fits, the agent looks instead, as before. Nothing is clicked. `FLITLI_LOCAL_WHERE=0` turns it off. (Idea from BUA Dive's "show me where".)

**A slow model shows as slow, not stuck.** When no word of the model's answer has come after 6 seconds, the bar says "Waiting for the model: no answer after 6 s", for the doer and the screen agent alike, so a slow model or connection doesn't look like Flitli hanging. Tasks running in the background don't change the bar. (Idea from BUA Dive.)

**Stuck steps stop early.** When 5 screen steps in a row change nothing on screen (the agent already asks for a picture after 2), the screen agent stops and tells the doer this way is not working, instead of spending model turns up to the 25-step limit; the doer can then try another way or tell you. `FLITLI_STUCK_STEPS` sets the number, `0` turns it off. (Idea from BUA Dive, which stops after three planning turns without progress.)

**"Open YouTube" with no model call.** "Open YouTube", "youtube kholo", "यूट्यूब खोलो", "યુટ્યુબ ખોલો", "open Gmail" and other well-known sites (Google, Maps, Drive, Docs, Sheets, GitHub, LinkedIn, Instagram, Facebook, X, WhatsApp Web, ChatGPT, Claude, Gemini, Wikipedia, Amazon, Flipkart) open at once in your browser, or the browser window already showing that site comes to the front. An installed app with that name wins (the WhatsApp app over WhatsApp Web). Anything more ("open YouTube and play a song") still goes to the agent, and with `--early-open` the site opens while you finish the sentence. `FLITLI_LOCAL_SITES=0` turns this off. (Idea from BUA Dive's local command router.) "Search rust tutorial on YouTube", "youtube pe arijit singh search karo", "यूट्यूब पर भजन सर्च करो" or "youtube ma garba shodho" (the Google search phrases, said of YouTube) open YouTube's results in a new tab the same way. "Play X on YouTube" still goes to the agent, since playing needs a click.

**Window moves are instant, on every monitor.** On Windows, plain asks about windows and settings run at once, with no model call: full screen, minimize, back to normal, left or right half, two to four windows side by side, move the front window to the next, other, left, right, centre or a numbered monitor, switch to an app that is already open, zoom in and out, volume, mute, brightness on laptops, and dark or light mode. Monitors left of or above the main one and screens at 125% or 150% work too: a moved window keeps the same share of the screen. You can say them in English, Hinglish, Hindi or Gujarati ("4 windows banao", "isko dusri screen pe le jao", "awaaz kam karo", "બીજી સ્ક્રીન પર લઈ જાઓ"). The phrases are in one file per language in `src/flitli/screen/reflex_phrases/`, so adding a language is adding a file; see the top of `src/flitli/screen/reflex.py` for the format. None of them closes, deletes, types or sends anything. See the desktop table above for the subset available on macOS and X11.

**Browser and desktop keys by voice.** "Go back", "go forward", "refresh", "new tab", "next tab", "previous tab" and "show desktop" (also "peeche jao", "naya tab kholo", "पेज रिफ्रेश करो", "નવું ટેબ ખોલો") press the one key they stand for at once, with no model call: Alt+Left, Alt+Right, F5, Ctrl+T, Ctrl+Tab, Ctrl+Shift+Tab and Win+D. On a Mac the browser ones use Cmd ([, ], R, T); "show desktop" is left to the agent on macOS and Linux. Nothing closes a tab or window, and "go back to Chrome" still switches to Chrome. "Undo", "redo", "save" and "find on this page" ("undo karo", "सेव करो", "સેવ કરો") work the same way (Ctrl+Z, Ctrl+Y, Ctrl+S, Ctrl+F; Cmd on a Mac, Ctrl+Shift+Z for redo on Linux). "Save the report to my desktop" or "find my resume" still go to the agent, and copy and paste are left to it too, since "copy it" may mean a file. "Play", "pause", "next song", "skip" and "previous song" ("gaana roko", "agla gaana", "ગીત ચલાવો") press the keyboard's media keys, so Spotify, YouTube or any player that listens to them plays, pauses or skips, even when it is behind other windows. "Play X on YouTube" still goes to the agent. "Take a screenshot" ("screenshot lo", "સ્ક્રીનશોટ લો") saves the whole screen at once: Win+Print Screen on Windows (Pictures, Screenshots), Cmd+Shift+3 on a Mac (the desktop). On Windows, "open Wi-Fi settings", "Bluetooth settings", "display settings", "sound settings" and other Settings pages (battery, notifications, apps, Windows Update, night light, mouse, storage; also "bluetooth settings kholo", "ब्लूटूथ सेटिंग्स खोलो", "વાઇફાઇ સેટિંગ્સ ખોલો") open that one page at once. Nothing in it is changed: "turn on Wi-Fi" still goes to the agent.

**It knows your folders.** An index of your Desktop, Documents, Downloads and other common folders is saved in `~/.flitli/filetree.json` with file sizes, types and modification times, and updated incrementally when folders change or after an hour, so "my resume" or "photos from yesterday" is one lookup. The index stays on your computer; only matching paths go to the model.

**It keeps going when the network does not.** Rate limits, overloaded servers and dropped connections are retried up to three times; when no fixed provider is chosen and one stays down, Flitli falls back to the next configured provider in `BRAIN_ORDER` and routes short tasks to a fast model automatically. Long tasks keep the latest results whole and shorten older ones, and a model that keeps repeating the same steps is stopped. Each task ends with the number of steps, tokens used, and estimated cost in rupees (`Cost: ₹...`).

**It asks first.** Commands that delete, overwrite, install or uninstall software, run code downloaded from the internet, change system settings, stop programs or publish wait for your yes, screen steps pass through an offline second risk check (`screen/guard.py`, `screen_guard = true`), and the model is told to ask before anything that sends, posts, buys or pays. Answer `y`, `yes`, `haan` or `हाँ`.

## Indian languages

| | Languages | How |
|---|---|---|
| Understanding your voice | All 22 scheduled languages (Assamese, Bengali, Bodo, Dogri, Gujarati, Hindi, Kannada, Kashmiri, Konkani, Maithili, Malayalam, Manipuri, Marathi, Nepali, Odia, Punjabi, Sanskrit, Santali, Sindhi, Tamil, Telugu, Urdu), English and mixed speech such as Hinglish | Sarvam `saaras:v4`, up to 30 seconds per task; or Gemini Live `gemini-transcribe-live-1` (no Tamil or Urdu yet); or OpenAI live `gpt-4o-transcribe` |
| Typing | Any language the model reads; the script you type in sets the reply language | the model |
| Writing the reply | All 22 scheduled languages and English | The model itself; for Bodo, Dogri, Kashmiri, Konkani, Maithili, Manipuri, Sanskrit, Santali and Sindhi it replies in English and Sarvam `sarvam-translate:v1` translates it (needs `SARVAM_API_KEY`), or Gemini or OpenAI if you pick one with `--translate` |
| Speaking the reply (`--speak`) | Bengali, English, Gujarati, Hindi, Kannada, Malayalam, Marathi, Odia, Punjabi, Tamil, Telugu | Sarvam Bulbul, or Gemini Live `gemini-4-live` / OpenAI live `gpt-realtime` (also Urdu, not Odia); other languages are printed |

**Choosing the translator.** `--translate vendor:model` (or `translate = "..."` in `config.toml`, `FLITLI_TRANSLATE`) picks who translates the replies, from three vendors: Gemini, OpenAI or Sarvam, for example `--translate gemini:gemini-3.5-flash`, `--translate openai:gpt-6-luna` or `--translate sarvam:sarvam-translate:v1`. A vendor name alone means its default translate model, and Gemini or OpenAI needs no Sarvam key. Left out, nothing changes: Sarvam turns your speech into English and translates the replies for the 9 languages above. File names, paths and links stay exactly as they are, and a model's tokens are counted in the task's cost. `--no-translate` is for English speakers: your speech is written down in English, goes straight to the model, and its English reply is shown and spoken, with no translation step either way (`translate = "no"` in `config.toml`).

`flitli languages` lists them. `--language ta` fixes the language instead of detecting it. Sarvam turns speech into English text for the model, and the reply still comes back in the language you spoke. `FLITLI_SARVAM_MODE=transcribe` keeps your own words instead, for example to dictate a note in Gujarati (also `codemix` for Hinglish, `translit`, `verbatim`). `FLITLI_SARVAM_SPEAKER` picks the voice.

## Models

Flitli splits the work. **The voice layer only listens and speaks**; it never does the task. Pick it with `--voice-layer` or `voice_layer = "..."`: `sarvam` (the default when `SARVAM_API_KEY` is set), `gemini-live` (Gemini Live, used when `GEMINI_API_KEY` is set and Sarvam's is not) or `openai-live` (OpenAI Realtime, used when only `OPENAI_API_KEY` is set). **The brain is any model you like**: one `vendor:model` string picks it, with `--provider`, `FLITLI_PROVIDER` or `provider = "..."` in `~/.config/flitli/config.toml`. With none set, Flitli thinks with the first of Claude (`claude-haiku-5-5`, chosen for speed: it answers several times faster than Sonnet), Gemini or Sarvam whose key it finds; any other model, OpenAI included, is one `--provider` away. All default models, for the brain, the voice and translation, are in one file: [`src/flitli/constants.py`](src/flitli/constants.py).

The screen agent (for apps with no command line) uses `--screen` or `FLITLI_SCREEN`, else Claude or Gemini when their key is set. It mostly reads a text list of the app's controls, so a fast model works well, for example `--screen gemini:gemini-3.5-flash`. `flitli doctor` shows which model does what. Keys are read from environment variables (or a `.env` file) and never written anywhere.

| Vendor | Example | Key |
|---|---|---|
| Sarvam | `sarvam:sarvam-105b` | `SARVAM_API_KEY` |
| Google Gemini | `gemini:gemini-3.5-flash` | `GEMINI_API_KEY` |
| Anthropic Claude | `anthropic:claude-haiku-5-5` (or `claude-sonnet-5-5` for harder tasks) | `ANTHROPIC_API_KEY` |
| OpenAI | `openai:<model>` | `OPENAI_API_KEY` |
| Azure OpenAI / AI Foundry | `azure:<deployment>` | `AZURE_OPENAI_API_KEY` and `FLITLI_AZURE_BASE_URL` |
| Google Cloud Vertex AI | `vertex:<model>`, e.g. `vertex:gemini-3.5-flash` or `vertex:meta/llama-4-maverick-17b-128e-instruct-maas` | A service-account file in `GOOGLE_APPLICATION_CREDENTIALS` (with `pip install -e ".[vertex]"`), or `gcloud auth login`, or `VERTEX_ACCESS_TOKEN`; `GOOGLE_CLOUD_PROJECT`, and `GOOGLE_CLOUD_LOCATION` (default `global`) |
| Amazon Bedrock (any model: Claude, Llama, Mistral, Nova...) | `bedrock:<model id>`, e.g. `bedrock:anthropic.claude-haiku-5-5-v1:0` | `AWS_BEARER_TOKEN_BEDROCK`, or your normal AWS credentials (`AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY` or `aws configure`, `AWS_PROFILE`); region from `AWS_REGION` or `~/.aws/config` |
| DeepSeek | `deepseek:<model>` | `DEEPSEEK_API_KEY` |
| Mistral | `mistral:mistral-large-latest` | `MISTRAL_API_KEY` |
| Kimi (Moonshot) | `kimi:<model>` | `MOONSHOT_API_KEY` |
| MiniMax | `minimax:<model>` | `MINIMAX_API_KEY` |
| Grok (xAI) | `grok:<model>` | `XAI_API_KEY` |
| Groq, Together, Fireworks | `groq:<model>` | `GROQ_API_KEY`, `TOGETHER_API_KEY`, `FIREWORKS_API_KEY` |
| OpenRouter | `openrouter:<vendor>/<model>` | `OPENROUTER_API_KEY` |
| Vercel AI Gateway | `vercel:<vendor>/<model>` | `AI_GATEWAY_API_KEY` |
| Ollama, LM Studio, vLLM (on your computer) | `ollama:qwen3` | none |

Model names change often; run `flitli models` to list the models your keys can use. A server on another address: `FLITLI_<VENDOR>_BASE_URL`, for example `FLITLI_OLLAMA_BASE_URL=http://127.0.0.1:11434/v1`. Plain `http://` is accepted only for this computer.

## What leaves your computer

| Who gets it | What | When |
|---|---|---|
| The model you picked | Your task, the output of the commands it ran (cut to a few thousand characters), a few matching paths from the folder index, web pages as text | Every step of a task |
| The voice layer (Sarvam, Gemini Live or OpenAI live) | Your recorded voice (up to 30 seconds); with `--speak`, the reply text | Each spoken task and reply |
| The screen model, for gui steps | Screenshots of your screen (password fields blacked out locally; hidden for private apps) | Each step in an app with no command line |

Nothing else: no telemetry, and no screenshots unless a step needs the screen agent (`--no-screen` turns it off). With Ollama and typed tasks, nothing leaves your computer at all.

## Project layout

```
src/flitli/
  cli.py          the flitli command: do, live, search, bench, models, doctor, languages
  config.py       settings, providers and their keys
  languages.py    22 Indian languages and their codes
  llm/            one small adapter per API format (OpenAI-style, Claude, Gemini, Sarvam, Azure, Bedrock, Vertex)
  voice/          speech-to-text, spoken replies, microphone
  hands/          the agent loop, shell, app CLIs, browser, folder index
vendor/agent-browser/   browser automation CLI by Vercel Labs (Apache-2.0)
tests/            offline tests: python -m pytest
```

## Roadmap and open issues

The full plan, with how each moment of OpenAI's Skydive demo maps to Flitli and what "finished" means, is in **[ROADMAP.md](ROADMAP.md)**. In short:

| Phase | What you get |
|---|---|
| 0. Finish what is open | Open pull requests reviewed and merged |
| 1. Answer in a second, act at once | A fast talker in front, the agent working behind it, instant window moves on every monitor |
| 2. Every language, always listening | Talk in any of the 22 languages and hear the answer in it |
| 3. See every screen without asking | Changed-frame screen stream, drag and drop, webcam on request |
| 4. One place to set speed and preferences | Fast, balanced or smart, and your own standing instructions |
| 5. Long tasks that stay safe | Checks, two tasks at once, resume, stop bar, undo |
| 6. Any model, any computer | More providers, macOS, Linux, installers |

Comment on the matching [GitHub issue](https://github.com/harshbopaliya/flitli/issues) before you start, so two people do not build the same thing.

### Done
- [x] `flitli do`: shell commands, app CLIs and the browser (agent-browser), with the screen as the last step
- [x] Speech in all 22 scheduled Indian languages with Sarvam, and spoken replies in 11
- [x] 20 model providers, cloud and local, in one small adapter layer
- [x] Local JSON index of the user's folders
- [x] Confirmation before risky shell commands
- [x] Screen agent for any Windows app: UI Automation controls list, click by number, live screen watcher, steps run while the model writes
- [x] See what it does: pointer, butterfly, click ripples, typing bubble, captions, edge glow, and `flitli live --demo`
- [x] Instant commands without a model call, and a careful-helper rule set (reuse open apps, ask before opening, never close your work)
- [x] Any model as the brain (Claude Haiku 5.5 by default), with thinking off unless you ask for it, and a choice of voice layer (Sarvam, Gemini Live or OpenAI live)
- [x] Sarvam turns speech into English for the model, and replies come back in your language, with translation for 9 weaker ones by Sarvam, Gemini or OpenAI, and `--no-translate` for English only
- [x] Offline file search, a folder index that updates itself, and searches by type and date
- [x] Your signed-in browser (opt-in), and more apps: Office, Tally, OBS, Photoshop, Zoom
- [x] A second risk check for screen steps, and a dry-run mode that only shows the plan
- [x] Password fields blacked out and private apps hidden before a screenshot is sent
- [x] Another model takes over when one fails, and short tasks use a fast model (when no model is fixed)
- [x] Task cost in rupees (model, listening, speaking, translating), `flitli bench` and `flitli doctor --speed` that compare models on time and cost, `flitli models`, and automatic tests on Windows, macOS and Linux
- [x] v0.3: a fresh, lean codebase written for Flitli (about 2,000 lines, one runtime dependency)

## Contributing

Contributions are welcome, from first-timers too. The short version:

1. **Pick an issue** from the [open issues](https://github.com/harshbopaliya/flitli/issues) (new here? try a [`good first issue`](https://github.com/harshbopaliya/flitli/issues?q=is%3Aopen+label%3A%22good+first+issue%22)) and comment **"I'm picking this"** with a one-line plan, so nobody else builds the same thing. Unclaimed after 7 days without an update, it is free again.
2. **Fork the repo and create a feature branch** from the latest `main`, named `<type>/<issue>-<short-description>`, for example `feat/12-indian-number-format` or `fix/31-sarvam-timeout`. Never work on `main`.
3. **Make the change with offline tests**, run `python -m pytest tests`, and **pull the latest `main` into your branch** at least once a day and right before opening the PR (`git fetch upstream && git rebase upstream/main`).
4. **Open a pull request** to `main` with `Closes #<issue>` in the description and fill in the template: what changed, how you tested it.
5. **Respond to review**; the PR is squash-merged.

The full guide, with commit message style and the project's safety rules, is in [CONTRIBUTING.md](CONTRIBUTING.md).

## License

Apache License 2.0. See [LICENSE](LICENSE). Third-party code and its licenses are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
