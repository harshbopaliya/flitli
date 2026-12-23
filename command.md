# Run Flitli

From the project folder, start the desktop app with one command.

```powershell
python main.py
```

The launcher uses the project's `.venv` automatically. Click the butterfly or hold **Ctrl+P+K** together on Windows to start listening. Flitli resumes listening after each reply. Press the shortcut again to turn listening off. Right-click the butterfly and choose **Type a task** to write instead. Replies appear briefly as text and are spoken when a voice is available. Right-click the butterfly and choose **Quit** to exit.

## First installation

Use Python 3.11 or newer with Tk and uv. This checkout already has a configured environment. For a fresh checkout run the following commands.

```powershell
uv venv
uv pip install -e ".[voice,screen]"
uv pip check
```

Put your Sarvam and OpenAI keys in the project’s ignored `.env` file or in `~/.config/flitli/.env`. Keep existing keys when editing either file.

```dotenv
SARVAM_API_KEY=your_key_here
OPENAI_API_KEY=your_key_here
```

No activation is needed for `python main.py`. To use the `flitli` CLI directly, activate the environment with `.\.venv\Scripts\Activate.ps1` in PowerShell, `.venv\Scripts\activate.bat` in Command Prompt, or `source .venv/bin/activate` in bash or zsh.

## Default behavior

The launcher uses Sarvam for live speech and OpenAI GPT-6 Luna in fast mode for tasks. Its model tiers are capped at the small model; `python main.py --route-max strong` lets a failing task move to stronger ones (see [PHASE4.md](PHASE4.md)). It streams microphone audio to Sarvam during recording. Hands-free listening is off in a fresh configuration. Desktop tasks can use accessibility labels and screen vision on Windows. Add `--controls-only` to avoid sending screenshots. Cloud calls may incur charges.

## Other ways to launch

| Goal | Command |
|---|---|
| Open the settings window first | `python main.py --setup` |
| Speak Gujarati and translate through English | `python main.py --language gu --english-brain` |
| Keep listening between tasks | `python main.py --always-listen` |
| Use an installed Ollama model with Sarvam speech | `python main.py --provider ollama:qwen3` |
| Use a separate vision model on Windows with a Gemini key | `python main.py --screen gemini:gemini-3.5-flash` |
| Show all live options | `python main.py --help` |

See [voice setup](VOICE.md) for local transcription servers and [desktop requirements](README.md#desktop-controls-and-live-explanations) for macOS and Linux.

## See the screen JSON (Windows)

Flitli keeps the front window as one small JSON in the background, and the model reads that instead of a screenshot. To see it:

```powershell
flitli screen
```

This prints it once, after 3 seconds to switch to the window you want. To print it on every change, use:

```powershell
flitli screen --watch
```

The output is the text on your screen, so do not share it without reading it.
