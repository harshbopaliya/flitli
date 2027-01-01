# Flitli live voice

Install with Python 3.11 or newer from the repository root.

```sh
python -m pip install -e ".[voice,screen]"
flitli live --setup
```

For a Gujarati session, set `SARVAM_API_KEY` in your local environment. Choose Gujarati, Sarvam, and a task model. **Find models for selected provider** queries that provider only. Select a chat model from the refreshed list or type the exact ID. Choose **Translate through English** to send English tasks to a model that struggles with Gujarati.

```sh
flitli live --language gu --talker sarvam --voice-layer sarvam --english-brain --provider sarvam:sarvam-105b --speed fast --stream-input --controls-only
```

Try “ગુજરાતની રાજધાની કઈ છે?” first. Check the reply “ગાંધીનગર”. To try a desktop task, say “ડાઉનલોડ્સ ફોલ્ડર ખોલો”. Verify file names and paths before approving changes. Translation can alter them.

## Speech and privacy

* Streaming is opt-in. Audio starts leaving the computer during speech. Partial captions can change. Flitli waits for the submitted turn before dispatching its command. Muting stops further input. It cannot recall audio already sent.
* Hands-free listening is a separate setting. With both options on, detected speech between tasks can go to the service without a click. Use a headset in shared rooms.
* Sarvam's saaras:v4 is told which words to listen for: your own names and places (`flitli words`) and the names of apps like VS Code and Chrome on this computer, up to 50. It biases what it hears toward them; OpenAI, Groq and local speech-to-text get the same words as their prompt (#203). Set `FLITLI_STT_HINTS=0` to stop sending them. If Sarvam ever refuses them, Flitli asks once more without them and stops sending them.
* A turn ends after 750 ms of silence (700 ms with `--speed fast`), streamed or not; it used to be 1000 ms. If Flitli cuts you off when you pause mid-sentence, set `pause_ms = 1000` in `config.toml`, pass `--pause-ms 1000` to `flitli live`, or set `FLITLI_PAUSE_MS=1000` (300 to 5000). `FLITLI_SILENCE_MS` still wins over all of these. Slow Sarvam connections or missing final transcripts can cause one same-provider retry using the submitted recording, up to 30 seconds. Both requests may be billed.
* Sarvam transcribes or translates speech. In English task mode Flitli translates the English reply back. Gemini Live and OpenAI Realtime can speak directly and pass English task instructions to a separate model. Their language coverage varies. A failed translation can leave an English reply.
* For Sarvam speech output, Flitli splits sentences longer than 2,500 characters into separate requests, keeping words together where possible. If you interrupt a long sentence, playback can resume from the start of the interrupted piece.
* A local task model still uses cloud voice. Screen, browser and translation routes can send additional data. Use `--no-screen` to disable the screen agent. Type `/note` followed by text to display a local note or `/clear` to dismiss it.
* With `--controls-only`, the desktop agent uses accessible labels and numbered targets. It uses the task model unless you explicitly selected a screen model. The app skips the screenshot watcher and additional monitor images. Visible names and labels may still reach the model. If an app does not expose the necessary controls, the task may stop. This mode is standard on macOS and Linux X11.
* Exact foreground shortcuts such as “ઝૂમ ઇન કરો” can bypass chat after Sarvam speech recognition. Typed shortcuts can run without speech recognition. The 23 phrase files include common zoom and full-screen commands. Many use transliterated terms and still need native-speaker review. They do not cover arbitrary instructions.

## Models

### Local microphone and speech

Choose **Local** in the voice picker or pass `--stt local:whisper-1`. Flitli expects an already running transcription server at `http://127.0.0.1:8767/v1/audio/transcriptions` that accepts multipart WAV uploads and returns JSON with a `text` field. Set `FLITLI_LOCAL_STT_PORT` to change the port. Replace `whisper-1` with the model ID served on your machine. Confirm the server itself runs locally and supports your language.

```sh
flitli live --stt local:whisper-1 --provider ollama:qwen3 --language gu --controls-only
```

This mode takes buffered utterances and disables cloud talker sessions, including when cloud keys are saved. Leave the English translation and streaming toggles off. Replies use local Indic-Speak if configured, otherwise captions. Explicit translator settings still apply. For local operation use a local task model, local screen and guard settings, no cloud translator, and local tasks. These settings do not restrict network use by browser tasks, tools, or the selected servers.

### Choosing a task model

Use `--provider ollama:<installed-model>` or `--provider local:<model-id>` for a local chat server. Replace the placeholders with actual IDs. For an authenticated chat-completions gateway use a dedicated credential.

```dotenv
FLITLI_COMPATIBLE_BASE_URL=https://example.org/v1
COMPATIBLE_API_KEY=
```

Then use `--provider compatible:your-model-id`. The gateway must accept chat completions and return streamed events or a JSON completion. It must follow the tool format for desktop tasks. The model picker cannot guarantee vision, tool use or language quality. Specific cloud adapters include Anthropic, OpenAI, Gemini, Vertex, Bedrock, Azure, xAI, DeepSeek, Kimi, MiniMax, Mistral and OpenRouter.

## Language coverage

[Sarvam speech input](https://docs.sarvam.ai/api/api-guides-tutorials/speech-to-text/how-to/specify-language-codes) covers all 22 scheduled Indian languages and English. [Realtime streaming](https://docs.sarvam.ai/api/api-guides-tutorials/speech-to-text/realtime-streaming) uses 16 kHz mono PCM. The table describes routing capabilities. Only Gujarati and English were tested with live services here.

| Languages | Default Bulbul v3 output | Optional Indic-Speak |
|---|---|---|
| Bengali, English, Gujarati, Hindi, Kannada, Malayalam, Marathi, Odia, Punjabi, Tamil, Telugu | Speech | Speech |
| Assamese, Urdu | Captions | Speech |
| Bodo, Dogri, Kashmiri, Konkani, Maithili, Manipuri, Nepali, Sanskrit, Santali, Sindhi | Captions | Preview speech |

For local speech, review the [Indic-Speak model card, license and inference code](https://huggingface.co/bodhan-ai/indic-speak). Use a separate Python environment with the documented model dependencies and a trusted checkout containing the weights and inference.py. Running the server executes that checkout's Python code. The application does not download it. The server keeps one copy of the model in memory and can use significant RAM or GPU memory.

```sh
python -I tools/indic_voice.py /path/to/indic-speak --port 8766
```

Set `FLITLI_INDIC_PORT=8766` in Flitli's environment to fill missing voices, or also set `FLITLI_INDIC_ALL=1` to prefer local speech even for supported languages. Choose an explicit language. The loopback server must stay running. Routing and audio validation were tested with simulated responses. Real weights and pronunciation were not tested.

## Synthetic measurements

Use `FLITLI_TIMING=1` for live timing lines on stderr. Sarvam reports the final transcript separately from the first chat token. Task estimates include the conversation model when usage is reported. Missing token counts or prices can leave the total incomplete.

`python tools/voice_benchmark.py --paid` makes billable Sarvam requests. It synthesizes a fixed question in Gujarati and English, simulates a microphone clock, asks Sarvam 105B for a city and synthesizes the answer. No microphone, screenshots, personal instructions or desktop actions are involved. Times below are seconds from the nominal end of the sample until the complete reply WAV was available, including any connection backlog.

| Trial | Gujarati | English |
|---|---:|---:|
| Initial synchronous shutdown | 14.93 | 1.38 |
| Asynchronous shutdown and connection warmup | Timeout | 0.74 |
| With timeout recovery available | 3.04 | 2.58 |
| Separate reply translation enabled for Gujarati | 4.20 | 3.76 |

The first three pairs requested the answer directly in the target language. In the last pair (`--paid --english-brain`), the first model token arrived 1.20 s and 1.76 s after speech respectively. Gujarati translation returned “ગાંધીનગર” at 2.07 s. Neither used recovery. Every completed answer named Gandhinagar. These samples exclude silence detection, tool execution and speaker playback. They do not establish a speedup or a comparison with Skydive.

At [Sarvam pay-as-you-go rates](https://www.sarvam.ai/api-pricing), Bulbul v3 costs ₹3 per 1,000 characters, speech recognition ₹0.49 per minute, translation ₹2 per 1,000 characters and Sarvam 105B ₹10/₹25 per million input/output tokens. The eight short trials together are estimated under ₹6 allowing a full minute of recognition per trial. Billing increments, taxes and actual charges were not checked. Local inference also consumes hardware resources.

### Offline checks

* `python tools/check_live_ui.py` checks the language picker and the Note and Guide buttons with a mock task handler. It needs a display.
* `python tools/voice_memory.py` exercises 500 synthetic replies of five seconds each through the session queue. On Windows the replies represented 120 MB cumulatively. Peak resident memory for the probe process including Python rose from 32.46 MB after warmup to 32.73 MB by the end. New traced Python allocations peaked at 509,827 bytes and retained 264,254 bytes after garbage collection. Dispatch took 0.697 ms at the median and 1.071 ms at the 95th percentile. This measures the queue and mock session. It excludes networking, microphone, UI and model memory.
