# Flitli desktop comparison

Scope: public product documentation and repository descriptions reviewed on 20 December 2026. These five projects are ranked by relevance to Flitli's voice, desktop, cost and language goals. This is not a global popularity or performance ranking. No competitor binaries were benchmarked.

## What to learn from five alternatives

| Project | Architecture described by its authors | Implication for Flitli |
|---|---|---|
| 1. [Freefall](https://github.com/walidboulanouar/freefall) | Swift menu-bar app on macOS sends speech and display context to a separate agent that returns commands. | Keep UI updates independent of the model. Measure audio, planning and input delays separately. |
| 2. [Opensky](https://github.com/saadkamal/opensky) | Cross-platform bar with local speech recognition, cloud live conversations and an Ollama/Whisper path. | Keep local commands free of cloud calls. Flitli still needs a fully local speech path. |
| 3. [DeskDive](https://github.com/lymvista/DeskDive) | Native Rust observation and input, click-through overlays, local confirmation and a stdio MCP interface. | Separate observation from authorization. A guide request must never be able to inject a click. |
| 4. [localdive](https://github.com/EschatiaLabs/localdive/blob/main/docs/architecture.md) | Shared Python runtime, accessibility and visual inputs, labeled choices, confidence gate and policy checks. | Prefer stable control numbers to pixel guesses. Reject unsupported actions before input dispatch. |
| 5. [Spacedive](https://github.com/abuzar0013/spacedive) | Native Swift client with Gemini Live and updated screenshots after actions. | Use native live audio where supported. Avoid repeatedly uploading full-resolution frames for text tasks. |

## Product coverage

The [OpenAI announcement](https://openai.com/index/meet-skydive/) describes real-time audio and images, early work during speech, visual teaching and editable overlay colors. The [desktop help article](https://help.openai.com/en/articles/20001745-using-skydive-on-mac-and-windows) documents interaction, permissions, shortcuts, interruptions, instructions, feedback and speed settings.

| Area | Flitli today | Gap |
|---|---|---|
| Session UI | Draggable top bar, draft, multiline text, voice, mute, pause, stop, typed corrections | No system-wide shortcut editor or dock integration. Voice during a task works through the existing talker. Typed corrections target the foreground agent. |
| Writing and teaching | Text notes, style changes, simple diagrams, explicit guide-only route, Windows target ring | No freehand canvas or arbitrary graphics. Other platforms show guidance as text. |
| Conversation | Optional microphone streaming across three services, translation, configurable task model, corrections and background tasks | Partial transcripts are display-only. Continuous audiovisual inference and speed parity remain unverified. See [voice measurements](VOICE.md). |
| Desktop | Windows UI Automation and image fallback, experimental macOS and Linux X11 controls | No native Wayland input, no tested parity for creative apps or per-monitor scaling. |
| Control | Independent model and action pace, standing instructions, guarded operations, pointer takeover and emergency stop | No guarantee an in-flight action stops immediately. No platform-wide permission wizard or built-in feedback channel. |
| Cost | Local notes and deterministic shortcuts, bounded history, selective screen images, optional local task models | Cloud speech and translation still incur usage. Local model memory and electricity matter. |

## Benchmark protocol

Use matched devices, display scale, language, provider region and task inputs. Test English and Gujarati first, then each remaining scheduled language. Record at least 30 repetitions per configuration, separating cold starts. Compare correctness, median and p95 time to first audible word, first correct action, completion, cancellation and peak process-tree memory. Include retries, speech, translation, screen and task inference, plus idle listening time. Report actual billed cost per successful task. Compare a subscription only against the same workload at an explicit utilization level. OpenAI's published speedup uses its own previous computer-use baseline and cannot establish a Flitli speed ratio.
