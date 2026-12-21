# Phase 1 demo coverage

This comparison uses the three supplied NoteGPT transcripts. A narrated demo establishes a behavior to test. Claims about proprietary architecture, speed multipliers and hourly prices are not benchmark results for Flitli.

| Demo | Flitli implementation | Remaining validation or feature gap |
|---|---|---|
| OpenAI Is REALLY BACK, 01:25–04:53 | Live voice, optional streaming input, task status, interruptions, microphone mute and background tasks | [Synthetic timings](VOICE.md) cover reply audio availability. Measure actual playback and first action on each desktop. |
| Same video, 07:23–11:42 | Drag, press, release, wait for changes, edits while working | No continuous game controller, predictive aiming or measured frame-rate guarantee. |
| Same video, 12:14–13:30 | Confirmation, risk checks, step logs and limited file undo | No universal rollback or guaranteed verification inside third-party apps. |
| Same video, 14:27–17:43 | Flow diagram tool, replace and clear, speed picker | No arbitrary drawing over a selection or automatic capture of selected text. |
| Skydive Live Demo & Use Cases | Window arrangement, switching tasks, browser, camera by request, zoom, model speed and multilingual instructions | Verify Chrome profiles, four-window placement, Kannada corrections and creative-app workflows on real desktops. macOS and Linux lack the Windows pixel path. |
| Skydive Has Already Been Reverse Engineered, 04:38–07:58 | Provider adapters, CLI and browser routes, accessibility controls, monitor geometry and usage estimates | Compare actual costs, memory and click accuracy at mixed display scales. Text-only models cannot interpret images. |

## Acceptance checks

1. In a fresh session select Gujarati, enable English task mode, and ask “ડાઉનલોડ્સ ફોલ્ડર ખોલો”. Confirm the resulting folder and reply language. Repeat with each voice service, then a local model. Record captions separately from audible responses.
2. Use four disposable windows. Tile them, zoom one, move it to a display on the left and verify the next click lands on the intended control. On macOS use four windows of the same app.
3. Ask for a diagram, simplify it, and clear it. Mute the microphone during a task and check that spoken commands are ignored. Unmute, correct the task and stop it.
4. Test an unreadable or private window with synthetic content. Confirm no screenshot leaves the accessibility-only backend. Decline a risky action and verify the original document is unchanged.
5. Repeat identical tasks in fast and balanced modes. Record median and 95th-percentile latency, successful tasks, peak memory, model and speech usage, and actual provider charges. Record local model memory separately. Compare only matching workloads.
