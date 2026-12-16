# Security

Flitli runs commands on your computer when you ask it to. Treat it like any tool with that power.

## Reporting a vulnerability

Report privately through GitHub: the repository's **Security** tab > **Report a vulnerability**. Please do not open a public issue for security problems. We aim to reply within 7 days.

## What Flitli does to keep you safe

- **Asks before risky commands.** Deleting, overwriting, installing or uninstalling, running code downloaded from the internet, changing system settings or the registry, stopping programs and publishing wait for your yes. The model is told to ask before anything that sends, posts, buys or pays.
- **Shows every step.** Each command and action is printed as it runs (unless you pass `--quiet`). Ctrl+C stops the task.
- **Keys stay out of files.** API keys are read from environment variables only. Error messages from providers have key values removed before they are shown.
- **No secrets over plain HTTP.** Provider URLs must use `https://`, except servers on your own computer.
- **No telemetry.** Flitli sends data only to the model and speech providers you choose. See "What leaves your computer" in the README.
- **One pinned dependency** (`httpx`), plus `sounddevice` for the microphone.

## What you should know

- The model sees the output of the commands it runs. Do not ask Flitli to work on folders holding secrets you would not send to that provider; use a local model (Ollama) for private work.
- The confirmation list catches common risky commands, not every possible one. Read a command before you answer yes.
- Text on web pages and in files is data, but a model can still be misled by it. Flitli's confirmation step is the last line of defense: keep it on.
