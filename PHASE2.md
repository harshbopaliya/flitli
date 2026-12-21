# Phase 2 real-time speech and screen actions

## Speech responsiveness

- App startup and speech onset now share one model warm-up. When the model is ready, the next task consumes it.
- The Sarvam speech lane reuses its recent model connection on the session's event loop. After longer pauses it can warm the connection while speech is uploaded.
- Interruptions discard queued speech from the previous turn and cut active talker playback. Cancellation also avoids starting new synthesis for a reply already stopped.
- Existing final-transcript shortcuts and the leading-string translation overlap remain available for Indian languages.

## Screen dispatch

- Numbered actions refresh the local accessibility snapshot after the safety guard, confirmation and pause checks. Each endpoint must still match the inspected window, control, position and enabled state, including drag destinations.
- A changed, missing, disabled or ambiguous target discards the remaining batch. A new plan receives fresh controls and the reason the step was skipped. Three stale proposals stop the task.
- A confirmed risky action that was dispatched but produced no detectable screen change stops with an uncertain outcome. The user can inspect the app before continuing.

## Validation

Offline tests exercise model warm-up reuse, queued speech cancellation, target changes during confirmation, bounded replanning and uncertain risky actions. The user can reproduce the latency measurements using the benchmark instructions in [VOICE.md](VOICE.md).

Microphone-to-speaker latency, actual provider charges, and real desktop action accuracy still require measurements on the configured provider and desktop. Screen fingerprints detect visible changes only, and accessibility snapshots are point-in-time observations.
