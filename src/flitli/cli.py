"""The `flitli` command.

    flitli do "मेरे Desktop पर notes नाम का फ़ोल्डर बनाओ"
    flitli do --voice --speak
    flitli live                 the Flitli icon floats above every app; click it and talk
    flitli search "*.pdf"
    flitli doctor
    flitli doctor --speed       time the model, the control read and a screenshot
    flitli languages
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time

from . import __version__, languages
from .config import REASONING_LEVELS, SPEEDS, VENDORS, VOICE_LAYERS, Config, ConfigError, load
from .constants import TALKERS, TIERS

SPEED_HELP = ("one setting for speed: fast (quickest replies and screen steps), balanced (default) or smart "
              "(a stronger model that thinks first); --provider, --screen and --reasoning still win")
REASONING_HELP = ("how much every model thinks before it answers: off (default: fastest and cheapest), "
                  "low, medium, high, or default (whatever the provider does)")
TRANSLATE_HELP = ("who translates replies instead of Sarvam: gemini, openai or sarvam, as vendor:model, "
                  "e.g. gemini:gemini-3.5-flash (default: Sarvam, as before)")
CAMERA_HELP = ("let Flitli take one webcam picture when you ask it to look at you (\"how many fingers?\"); "
               "off by default, never saved")
INSTRUCTIONS_HELP = ("a file with your standing instructions for every task, e.g. \"save to D:\\Work\" "
                     "(default: ~/.config/flitli/instructions.md when it exists)")
NO_TRANSLATE_HELP = "you speak English: nothing is translated, speech goes straight to the model and it answers in English"
TASK_FAST_HELP = "optional cheaper vendor:model for the first turn of short tasks (same vendor as --provider)"
ROUTE_HELP = ("auto: start each task on a small model (medium for multi-step or code writing) and move up "
              "a tier only when it fails; off (default)")
ROUTE_FLAGS = ("route", "route_max", "route_small", "route_medium", "route_strong")


def _add_route_flags(parser) -> None:
    parser.add_argument("--route", choices=("auto", "off"), help=ROUTE_HELP)
    parser.add_argument("--route-max", choices=TIERS, help="the highest tier routing may use (default strong)")
    for tier in TIERS:
        parser.add_argument(f"--route-{tier}", help=f"vendor:model for the {tier} tier")


def _route_args(args) -> dict:
    return {name: getattr(args, name, None) for name in ROUTE_FLAGS}


def _translate(args) -> str | None:
    """The translate setting from --translate / --no-translate (None: not given)."""
    if getattr(args, "no_translate", False):
        return "no"
    value = getattr(args, "translate", None)
    if value is not None and value.strip().lower() in ("no", "none", "off", "english"):
        raise ConfigError("for English only use --no-translate")
    return value


def _speak(text: str, language: str, cfg: Config, enabled: bool) -> None:
    if not enabled or not text.strip():
        return
    from .voice import tts

    try:
        if not tts.can_say(language, cfg):
            return
        tts.say(text, language, cfg)
    except Exception as exc:  # a reply that cannot be spoken is still printed
        print(f"(could not speak the reply: {exc})", file=sys.stderr)


def _hear(args, cfg: Config) -> tuple[str, str]:
    """(task text, language heard) from the microphone or a WAV file."""
    from .voice import audio, mic
    from .voice.stt import make_stt

    if args.voice_file:
        pcm, rate = audio.read_wav(args.voice_file)
        pcm, rate = audio.resample(pcm, rate), audio.RATE
    else:
        if not getattr(args, "no_screen", False):  # what the pointer is on as they start (#3)
            from .screen.pointing import read_pointed

            args.pointed = read_pointed()
        pcm, rate = mic.record_until_enter(), audio.RATE
    stt = make_stt(args.stt or cfg.stt_spec(), cfg)
    heard = asyncio.run(stt.transcribe(pcm, rate))
    return heard.text, heard.language


def cmd_do(args) -> int:
    cfg = load(args.config, provider=args.provider, task_fast=getattr(args, "task_fast", None), stt=args.stt, voice_layer=args.voice_layer, language=args.language, max_turns=args.max_turns,
               screen=args.screen, reasoning=args.reasoning, translate=_translate(args), speed=args.speed,
               camera=getattr(args, "camera", None), instructions_file=getattr(args, "instructions_file", None),
               fast_mode=getattr(args, "fast_mode", None), **_route_args(args))
    task = " ".join(args.task).strip()
    if not task and not (args.voice or args.voice_file) and sys.stdin.isatty():
        return interactive(args, cfg)
    return run_task(args, cfg, task)


def interactive(args, cfg: Config) -> int:
    """Ask for one task after another until the user enters nothing."""
    print("Flitli: tell me what to do, in any language. Press Enter on an empty line to quit.")
    while True:
        try:
            task = input("\n> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not task:
            return 0
        run_task(args, cfg, task)


def run_task(args, cfg: Config, task: str) -> int:
    from .hands.agent import DoAgent, Hooks
    from .llm import get_task_model
    from .voice import usage as voice_usage

    voice_usage.reset()  # start the per-task listening/speaking/translating tally
    language = languages.normalize(cfg.language)
    if args.voice or args.voice_file:
        try:
            task, heard = _hear(args, cfg)
        except ConfigError:
            raise
        except Exception as exc:
            print(f"error: could not understand the recording: {friendly(exc)}", file=sys.stderr)
            return 2
        language = heard or language
        print(f"You said: {task}")
    language = "en" if cfg.translate == "no" else language or languages.guess(task)
    from .hands.journal import is_undo

    if is_undo(task):  # "undo", "wapas karo": the last task's file changes (#15)
        return undo_last(cfg)
    if getattr(args, "pointed", None) is not None:
        from .screen.pointing import with_pointed

        task = with_pointed(task, args.pointed)
    if not task:
        print('Nothing to do. Example: flitli do "Desktop par hello.py banao"  (or --voice to speak)')
        return 2

    from .voice.translate import Replies

    model = get_task_model(cfg, task)
    replies = Replies(language, cfg)

    def say(text: str) -> None:
        text = replies.text(text)
        print(f"\n{text}\n", flush=True)
        _speak(text, language, cfg, args.speak)

    def confirm(question: str) -> bool:
        first = question.splitlines()[0]
        asked = replies.text(first)
        # the question as written stays on screen, so the exact command or path can be checked
        print((f"\n? {asked}" if asked != first else "") + f"\n? {question}", flush=True)
        _speak(asked, language, cfg, args.speak)
        try:
            return languages.is_yes(input("  [y/N] "))
        except EOFError:
            return False

    def log(step: str) -> None:
        if not args.quiet:
            print(f"  > {step}", flush=True)

    gui = None
    if not args.no_screen:
        from .screen.setup import make_gui

        gui = make_gui(cfg, replies.model_language, confirm, log=log, dry_run=bool(getattr(args, "dry_run", False)))
    browser_profile = bool(getattr(args, "browser_profile", False)) or os.environ.get("FLITLI_BROWSER_PROFILE", "") == "1"
    browser_cdp = (getattr(args, "browser_cdp", None) or os.environ.get("FLITLI_BROWSER_CDP", "") or "").strip()
    from .hands.checkpoint import Checkpoint, is_continue, latest
    from .hands.journal import Journal
    from .hands.names import load_words

    checkpoint = latest(cfg.data_dir) if is_continue(task) else None
    if checkpoint is not None:  # "continue": the task a dropped connection stopped (#90)
        print(f"Continuing: {checkpoint.task.splitlines()[0][:100]}", flush=True)
    standing = cfg.standing()
    if standing.warning() and not getattr(args, "_warned", False):
        print(standing.warning(), file=sys.stderr)
        args._warned = True
    agent = DoAgent(model, Hooks(confirm=confirm, say=say, log=log, gui=gui), cfg.data_dir, language=replies.model_language,
                    cwd=args.cwd or os.getcwd(), max_turns=cfg.max_turns,
                    browser_profile=browser_profile, browser_cdp=browser_cdp, camera=make_camera(cfg),
                    instructions=standing.text, checkpoint=checkpoint or Checkpoint.new(cfg.data_dir),
                    journal=Journal(cfg.data_dir), words=load_words())
    print(f"Model: {model.name}" + (f"  |  Language: {languages.name(language)}" if language else ""), flush=True)
    try:
        outcome = asyncio.run(agent.run(task))
    except KeyboardInterrupt:
        print("\nStopped.")
        return 130
    except Exception as exc:  # a failed request ends the task with a plain message, not a traceback
        print(f"error: {friendly(exc)}", file=sys.stderr)
        if agent.checkpoint is not None and agent.checkpoint.path.is_file():
            print('Progress is saved: run flitli do "continue" to pick it up.', file=sys.stderr)
        return 1
    outcome.add_voice_usage(voice_usage.read())
    if not args.quiet:
        from .llm.pricing import cost_breakdown

        tokens = f", {outcome.input_tokens:,} tokens in / {outcome.output_tokens:,} out" if outcome.input_tokens else ""
        print(f"({len(outcome.steps)} steps in {outcome.turns} turns{tokens})")
        line = cost_breakdown(outcome)
        if line:
            print(line)
    if not outcome.done:
        print(outcome.summary)
        return 1
    return 0


def make_camera(cfg: Config):
    """A camera.Camera when the camera setting is on (#129), else None."""
    if not cfg.camera:
        return None
    from .camera import Camera

    return Camera()


def friendly(exc: BaseException) -> str:
    """One plain line for an error, with what to do about the common ones."""
    from .llm.base import ModelError, scrub

    text = scrub(str(exc)) or type(exc).__name__
    if isinstance(exc, ModelError):
        if "HTTP 401" in text:
            return f"the model provider refused the key ({text}). Check the key in your .env file."
        if "HTTP 403" in text:
            if "Try one of:" in text:
                return f"the model provider refused access ({text})."
            return f"the model provider refused access ({text}). Check your key or run `flitli models`."
        if "HTTP 404" in text:
            return f"model not found ({text}). Check the model name after the colon in --provider."
        if "HTTP 429" in text:
            return f"rate limit or credit limit reached ({text}). Wait a minute or check your plan."
    return text


def cmd_live(args) -> int:
    try:
        from . import overlay
    except ImportError as exc:  # Python built without tkinter
        print(f"error: the floating bar needs tkinter ({exc})", file=sys.stderr)
        return 2
    if args.demo:  # a safe tour of the pointer: no model, no keys, nothing clicked or typed
        from .screen.control import dpi_aware
        from .ui.demo import DemoLive

        dpi_aware()
        return overlay.run(lambda post, listen: DemoLive(post, listen))
    from .live import Live

    cfg = load(args.config, provider=args.provider, task_fast=getattr(args, "task_fast", None), stt=args.stt, voice_layer=args.voice_layer, language=args.language, max_turns=args.max_turns,
               screen=args.screen, barge_in=getattr(args, "barge_in", None),
               stay_connected=getattr(args, "stay_connected", None), lanes=getattr(args, "lanes", None),
               talker=getattr(args, "talker", None), talker_voice=getattr(args, "talker_voice", None),
               show_in_recordings=args.show_in_recordings, reasoning=args.reasoning, speed=args.speed,
               translate=_translate(args), camera=getattr(args, "camera", None),
               always_listen=getattr(args, "always_listen", None), pause_ms=getattr(args, "pause_ms", None),
               early_open=getattr(args, "early_open", None), fast_mode=getattr(args, "fast_mode", None),
               instructions_file=getattr(args, "instructions_file", None), **_route_args(args))
    from .ui.setup import configure, configure_local_input, validate_bridge

    cfg.english_brain = args.english_brain
    cfg.action_speed = args.action_speed
    cfg.stream_input = args.stream_input
    cfg.controls_only = args.controls_only
    if args.setup:
        from .screen.control import dpi_aware

        dpi_aware()
        cfg = configure(cfg)
        if cfg is None:
            return 0
    configure_local_input(cfg)
    validate_bridge(cfg)
    if cfg.stream_input:
        from .voice.talker import pick_lane
        if not cfg.lanes or not pick_lane(cfg, cfg.language):
            raise ConfigError("Streaming input needs a configured live talker.")
    cfg.model_spec()  # a missing key is reported here, before the window opens
    cfg.task_fast_spec()  # setup may have changed the explicitly chosen provider
    warning = cfg.standing().warning()
    if warning:
        print(warning, file=sys.stderr)
    if cfg.stay_connected:
        cfg.session_layer()  # and a voice layer that can't stay connected
    from .screen.control import dpi_aware
    from .ui import effects

    effects.FLIGHT_SCALE = {"careful": 1.6, "normal": 1.0, "quick": 0.18}.get(
        cfg.action_speed, cfg.speed_settings().flight)
    dpi_aware()  # before any window: Flitli's windows, screenshots and clicks then share one pixel grid
    from .hands.filetree import user_folders

    # with no --cwd, new folders and documents go on the real Desktop, where they are seen (#86)
    cwd = args.cwd or str(user_folders().get("Desktop") or os.path.expanduser("~"))
    def make(post, listen):
        live = Live(cfg, post, speak=not args.mute, cwd=cwd, listen=listen, screen=not args.no_screen,
                    dry_run=bool(getattr(args, "dry_run", False)), lanes=cfg.lanes)
        live.warm_start()  # the first task should not wait for setup (#170)
        return live

    return overlay.run(make)


def undo_last(cfg: Config, yes: bool = False, ask=None) -> int:
    """flitli undo (#15): put back what the last task changed in your folders."""
    from .hands import journal

    j = journal.last(cfg.data_dir)
    if j is None:
        print("Nothing to undo: no task has changed your files since the last undo.")
        return 0
    print(f"The last task: {j.task.splitlines()[0][:100] if j.task else '(no text)'}")
    for c in j.changes:
        print(f"  - {journal.describe(c)}")
    if not yes:
        ask = ask or (lambda q: languages.is_yes(input(f"? {q} [y/N] ")))
        try:
            if not ask(f"Undo these {len(j.changes)} changes?"):
                print("Nothing was changed.")
                return 1
        except EOFError:
            print("Nothing was changed.")
            return 1
    print("Undoing, newest first:")
    for c, what, why in journal.undo(j):
        print(f"  {what}: {journal.describe(c)}" + (f" ({why})" if why else ""))
    print(f"New files and anything replaced are kept in Flitli's bin for 30 days: {j.folder / 'bin'}")
    return 0


def cmd_words(args) -> int:
    """Your own words (#86): names of people, shops and projects, spelled your way."""
    from .hands import names

    if args.action == "add" and args.word:
        added = names.add_word(" ".join(args.word))
        print(f"{'Added' if added else 'Already there'}: {' '.join(args.word)}")
    elif args.action == "remove" and args.word:
        removed = names.remove_word(" ".join(args.word))
        print(f"{'Removed' if removed else 'Not in the list'}: {' '.join(args.word)}")
    words = names.load_words()
    print(f"Your words ({names.WORDS_FILE}, stays on this computer; the model sees them to spell names your way):")
    for w in words:
        print(f"  {w}")
    if not words:
        print('  none yet. Add one: flitli words add "Rajkot Traders"')
    return 0


def cmd_undo(args) -> int:
    return undo_last(load(args.config), yes=args.yes)


def cmd_audit(args) -> int:
    """List the last task's screen steps (#56); with --undo, reverse what can be reversed."""
    from .screen import audit

    cfg = load(args.config)
    steps = audit.last_task(cfg.data_dir)
    if not steps:
        off = "" if cfg.audit_log else " (the log is off: audit_log = false)"
        print(f"No screen steps logged yet{off}.")
        return 0
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(steps[0].get("time", 0)))
    print(f"The last task's screen steps ({when}):")
    for i, entry in enumerate(steps, 1):
        print(f"  {i}. {audit.describe(entry)}")
    if not args.undo:
        if any(e.get("reversible") for e in steps):
            print("\nRun flitli audit --undo to reverse what can be reversed, newest first.")
        return 0
    if sys.platform != "win32":
        print("\nUndo works on Windows for now; nothing was changed.")
        return 1
    from .screen.control import Windows

    control = Windows()

    def confirm(question: str) -> bool:
        try:
            return languages.is_yes(input(f"? {question} [y/N] "))
        except EOFError:
            return False

    print("\nUndoing, newest first:")
    for entry, what, why in audit.undo(steps, control, confirm, focus=control.focus):
        print(f"  {what}: {audit.describe(entry)}" + (f" ({why})" if why else ""))
    return 0


def cmd_screen(args) -> int:
    """The front window as the JSON the models read; --watch prints each change."""
    if sys.platform != "win32":
        print("The live screen JSON works on Windows.")
        return 1
    from .screen.elements import Reader
    from .screen.screen_json import LiveScreen, encode, win_events

    def show(snap, ms: float) -> None:
        text = encode(snap)
        print(f"{time.strftime('%H:%M:%S')}  read in {ms:.0f} ms, {len(text)} characters", file=sys.stderr, flush=True)
        print(text, flush=True)

    if not args.watch and args.wait:
        print(f"Reading the front window in {args.wait:g} s. Switch to it now.", file=sys.stderr, flush=True)
        time.sleep(args.wait)
    live = LiveScreen(Reader, events=win_events, on_change=show if args.watch else None).start()
    try:
        if args.watch:
            while live.alive:
                time.sleep(0.5)
            return 1
        snap, _ = live.read()
        if snap is None:
            print("The front window gives no list of its controls.", file=sys.stderr)
            return 1
        show(snap, live.read_ms)
        return 0
    except KeyboardInterrupt:
        return 0
    finally:
        live.close()


def cmd_report(args) -> int:
    """What the last requests took: time, tokens and rupees, stage by stage."""
    from . import report

    done = report.load(load(args.config).data_dir, args.last)
    if not done:
        print("No requests yet. Reports are kept for flitli live.")
        return 0
    for r in done:
        print(time.strftime("%Y-%m-%d %H:%M  ", time.localtime(r.at)) + r.details())
    print("\n" + report.summary(done))
    return 0


def cmd_search(args) -> int:
    from .hands.filetree import FileTree, parse_find_query

    if args.pattern is None and not (args.type or args.modified or args.min_bytes):
        print("error: enter a pattern or metadata filter", file=sys.stderr)
        return 2
    pattern = args.pattern.strip() if args.pattern is not None else "*"
    if not pattern:
        print("error: enter a non-empty search pattern", file=sys.stderr)
        return 2
    if args.limit < 1:
        print("error: --limit must be at least 1", file=sys.stderr)
        return 2
    if args.min_bytes < 0:
        print("error: --min-bytes cannot be negative", file=sys.stderr)
        return 2

    _, parsed_kind, parsed_modified = parse_find_query(pattern, kind=args.type, modified=args.modified)
    has_filters = bool(parsed_kind or parsed_modified or args.min_bytes)
    tree = FileTree(load(args.config).data_dir)
    try:
        if args.watch:
            def show(hits: list[str]) -> None:
                print("\n".join(hits) if hits else "No matches found in the local index.", flush=True)

            try:
                tree.watch(
                    pattern,
                    limit=args.limit,
                    kind=args.type,
                    modified=args.modified,
                    min_bytes=args.min_bytes,
                    on_change=show,
                )
            except KeyboardInterrupt:
                return 0
            return 0
        if has_filters:
            matches = tree.find(
                pattern,
                limit=args.limit,
                kind=args.type,
                modified=args.modified,
                min_bytes=args.min_bytes,
                refresh=True,
            )
        else:
            if args.refresh:
                tree.sync()
            matches = tree.search(pattern, limit=args.limit)
    except OSError as exc:
        print(f"error: could not access the local index: {exc}", file=sys.stderr)
        return 1

    for path in matches:
        print(path)
    if not matches:
        print("No matches found in the local index.")
    return 0


def cmd_doctor(args) -> int:
    from .hands import apps, browser

    if getattr(args, "hear", False):  # what each talker hears in one sentence (#182)
        from .voice import live_check

        return live_check.hear_main(load(args.config))
    if getattr(args, "net", False):  # what a kept-open connection saves on this network (#211)
        from . import netcheck

        return netcheck.main(load(args.config))
    if getattr(args, "live", False):  # the live voice services, for real (#174)
        from .voice import live_check

        return live_check.main(load(args.config))
    if args.speed or args.json:
        from . import bench

        providers = args.provider or []
        cfg = load(args.config, provider=providers[0] if len(providers) == 1 else None,
                   reasoning=args.reasoning[0] if args.reasoning and len(args.reasoning) == 1 else None)
        return bench.main(cfg, use_json=args.json, providers=providers if len(providers) > 1 else None,
                          reasonings=args.reasoning if args.reasoning and len(args.reasoning) > 1 else None,
                          runs=max(1, args.runs))
    cfg = load(args.config)
    from .config import ENV_FILES

    print(f"Flitli {__version__}, Python {sys.version.split()[0]}, {sys.platform}\n")
    env_files = [str(p.expanduser().resolve()) for p in ENV_FILES if p.expanduser().is_file()]
    print("Key files read: " + (", ".join(env_files) if env_files else "none (.env in this folder or ~/.config/flitli/.env)") + "\n")
    print("Keys found (names only):")
    found = False
    for name, vendor in VENDORS.items():
        env = cfg.key_env(name) if vendor.key_envs else None
        if env:
            found = True
            print(f"  {name:<10} {env}")
    from .llm import aws

    if not cfg.key_env("bedrock") and aws.find_credentials():  # bedrock: also signs with AWS credentials (#9)
        found = True
        print(f"  {'bedrock':<10} AWS credentials, region {aws.find_region()}")
    for env in ("VERTEX_ACCESS_TOKEN", "GOOGLE_APPLICATION_CREDENTIALS"):  # vertex (#4)
        if os.environ.get(env):
            found = True
            print(f"  {'vertex':<10} {env}")
            break
    if not found:
        print("  none. Set at least one, e.g. GEMINI_API_KEY, or use a local model: --provider ollama:qwen3")
    for label, pick in (("Model (the brain)", cfg.model_spec), ("Voice layer", cfg.voice), ("Speech-to-text", cfg.stt_spec),
                        ("Screen (gui steps)", cfg.screen_spec)):
        try:
            print(f"\n{label}: {pick()}")
        except ConfigError as exc:
            print(f"\n{label}: not set. {exc}")
    pace = cfg.speed_settings()
    fast = cfg.screen_fast_spec() if cfg.speed == "fast" or cfg.screen_fast else ""
    print(f"\nSpeed: {cfg.speed} (brain and screen as above, reasoning {cfg.reasoning}, "
          f"small screen model {fast or 'off'}, settle {pace.settle_s:g} s, quiet {pace.quiet_s:g} s, "
          f"pointer x{pace.flight:g}; change it with --speed fast|balanced|smart)")
    print(f"Prompt cache: {'on' if cfg.prompt_cache else 'off'}")
    print(f"OpenAI Fast mode: {'on (about twice the price)' if cfg.fast_mode else 'off'}")
    print(f"First-turn task model: {cfg.task_fast_spec() or 'off'}" + (" (not used: routing is on)" if cfg.route else ""))
    _print_routing(cfg)
    try:
        print(f"Your instructions: {cfg.standing().summary()}")
    except ConfigError as exc:
        print(f"Your instructions: {exc}")
    print(f"Reasoning (thinking before each answer): {cfg.reasoning}")
    print("Translating: " + {"": "Sarvam (speech into English, replies for 9 languages)",
                             "no": "no (English only: nothing is translated)"}.get(
        cfg.translate, f"{cfg.translate} (replies for 9 languages)"))
    print(f"\nBrowser (agent-browser): {browser.status()}")
    have = apps.installed()
    print("App CLIs found: " + (", ".join(sorted(have)) if have else "none"))
    plugins, problems = apps.load_plugins()
    if plugins or problems:  # your own apps (#103)
        names = [a.name + ("" if a.name in have else " (not found on this computer)") for a in plugins]
        print(f"App plugins in {apps.plugin_dir()}: " + (", ".join(names) if names else "none loaded"))
        for problem in problems:
            print(f"  {problem}")
    try:
        import mss  # noqa: F401
        import PIL  # noqa: F401

        print("Screen agent support: yes")
    except ImportError:
        print('Screen agent support: no (pip install -e ".[screen]")')
    try:
        import sounddevice  # noqa: F401

        print('Microphone support: yes')
    except ImportError:
        print('Microphone support: no (pip install -e ".[voice]")')
    except OSError as exc:  # the package is there, the system's sound library is not (Linux)
        print(f'Microphone support: no ({exc}; on Linux: sudo apt install libportaudio2)')
    return 0


def _print_routing(cfg: Config) -> None:
    if not cfg.route:
        print("Model tiers: off (--route auto turns them on)")
        return
    print(f"Model tiers: auto, up to {cfg.route_max} (raise or lower it with --route-max)")
    try:
        plan = cfg.route_plan()
    except ConfigError as exc:
        print(f"  not set. {exc}")
        return
    for tier, spec, why in plan:
        print(f"  {tier:<7} {spec}" + (f"  (not used: {why})" if why else ""))


def cmd_models(args) -> int:
    import json

    from .llm import list_configured_models

    cfg = load(args.config)
    results = list_configured_models(cfg, provider=args.provider or "")
    if not results:
        if args.json:
            print("{}")
        else:
            print("No model keys configured. Set a key (e.g. OPENAI_API_KEY) or pass --provider ollama.")
        return 0
    if args.json:
        payload = {
            vendor: ({"status": status, "models": val} if status != "error" else {"status": status, "error": val})
            for vendor, status, val in results
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        for i, (vendor, status, val) in enumerate(results):
            if i:
                print()
            print(f"{vendor}:")
            if status == "ok":
                if val:
                    for name in val:
                        print(f"  {name}")
                else:
                    print("  (none returned)")
            elif status == "unknown":
                print("  unknown (no listing endpoint)")
            else:
                print(f"  error: {val}")
    return 1 if all(status == "error" for _, status, _ in results) else 0


def cmd_eval(args) -> int:
    from . import evals

    cfg = load(args.config)
    return evals.main(cfg, args.provider or [], languages=args.language, task_names=args.task, suite=args.tasks,
                      dry_run=args.dry_run, output=args.output, markdown=args.markdown, use_json=args.json)


def cmd_bench(args) -> int:
    from . import bench

    providers = args.provider or []
    levels = args.reasoning or []
    speeds = args.speed or []
    cfg = load(args.config, provider=providers[0] if len(providers) == 1 else None,
               reasoning=levels[0] if len(levels) == 1 else None, speed=speeds[0] if len(speeds) == 1 else None)
    try:
        return bench.bench_main(
            cfg,
            dry_run=args.dry_run,
            tasks_path=args.tasks,
            output_path=args.output,
            use_json=args.json,
            compare_paths=args.compare,
            providers=providers if len(providers) > 1 else None,
            reasonings=levels if len(levels) > 1 else None,
            speeds=speeds if len(speeds) > 1 else None,
        )
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def cmd_languages(args) -> int:
    from .voice.tts import VOICES

    print("Indian languages (speech-to-text with Sarvam; * = spoken replies too):")
    for code, name in languages.INDIAN.items():
        print(f"  {code:<4} {name}{' *' if code in VOICES else ''}")
    print("\nAlso: " + ", ".join(f"{n} ({c})" for c, n in languages.OTHER.items()))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="flitli", description="Speak to your computer in your language; it does the task.")
    p.add_argument("--version", action="version", version=f"flitli {__version__}")
    sub = p.add_subparsers(dest="command")

    d = sub.add_parser("do", help="do a task (type it, or speak it with --voice)")
    d.add_argument("task", nargs="*", help='what to do, e.g. "Downloads ke PDF ek folder mein daal do"')
    d.add_argument("--provider", help="vendor:model, e.g. gemini:gemini-3.5-flash, sarvam:sarvam-105b, ollama:qwen3")
    d.add_argument("--task-fast", help=TASK_FAST_HELP)
    _add_route_flags(d)
    d.add_argument("--voice", action="store_true", help="speak the task into the microphone")
    d.add_argument("--voice-file", help="read the spoken task from a 16-bit WAV file")
    d.add_argument("--stt", help="speech-to-text, e.g. sarvam:saaras:v4 (default when SARVAM_API_KEY is set)")
    d.add_argument("--voice-layer", choices=VOICE_LAYERS, help="who hears you and speaks replies (default: sarvam if its key is set, else gemini-live, else openai-live)")
    d.add_argument("--language", help="your language code (hi, ta, bn, ...) or auto (default)")
    d.add_argument("--speak", action="store_true", help="say replies aloud with the voice layer")
    d.add_argument("--screen", help="model that looks at the screen for gui steps, e.g. anthropic:claude-haiku-5-5")
    d.add_argument("--reasoning", choices=REASONING_LEVELS, help=REASONING_HELP)
    d.add_argument("--speed", choices=SPEEDS, help=SPEED_HELP)
    d.add_argument("--fast-mode", action="store_true", default=None,
                   help="OpenAI models only: ask for OpenAI's Fast mode, quicker answers at about twice the price")
    d_tr = d.add_mutually_exclusive_group()
    d_tr.add_argument("--translate", help=TRANSLATE_HELP)
    d_tr.add_argument("--no-translate", action="store_true", help=NO_TRANSLATE_HELP)
    d.add_argument("--no-screen", action="store_true", help="never use the mouse and keyboard; commands and browser only")
    d.add_argument("--camera", action="store_true", default=None, help=CAMERA_HELP)
    d.add_argument("--instructions-file", help=INSTRUCTIONS_HELP)
    d.add_argument("--dry-run", action="store_true", help="plan and highlight screen steps without clicking or typing")
    d.add_argument("--browser-profile", action="store_true", help="attach to your running signed-in Chrome (--auto-connect) after asking permission")
    d.add_argument("--browser-cdp", help="attach to a Chrome DevTools port or URL (--cdp) after asking permission")
    d.add_argument("--cwd", help="folder commands run in (default: the current folder)")
    d.add_argument("--max-turns", type=int, help="most steps before giving up (default 15)")
    d.add_argument("--quiet", action="store_true", help="hide each step")
    d.add_argument("--config", help="config file (default ~/.config/flitli/config.toml)")
    d.set_defaults(func=cmd_do)

    lv = sub.add_parser("live", help="the Flitli icon floats above every app: click it, speak, it does the task")
    lv.add_argument("--setup", action="store_true", help="choose language, voice and task model in a window")
    lv.add_argument("--controls-only", action="store_true",
                    help="give the desktop model accessibility labels without screenshots (default on macOS and X11)")
    lv.add_argument("--english-brain", action="store_true",
                    help="use English task briefs and translate replies back (select an Indian --language)")
    lv.add_argument("--provider", help="vendor:model, e.g. anthropic:claude-haiku-5-5")
    lv.add_argument("--task-fast", help=TASK_FAST_HELP)
    _add_route_flags(lv)
    lv.add_argument("--reasoning", choices=REASONING_LEVELS, help=REASONING_HELP)
    lv.add_argument("--speed", choices=SPEEDS, help=SPEED_HELP)
    lv.add_argument("--action-speed", choices=("auto", "careful", "normal", "quick"), default="auto",
                    help="adjust pointer and typing pace separately from the model")
    lv_tr = lv.add_mutually_exclusive_group()
    lv_tr.add_argument("--translate", help=TRANSLATE_HELP)
    lv_tr.add_argument("--no-translate", action="store_true", help=NO_TRANSLATE_HELP)
    lv.add_argument("--stt", help="speech-to-text, e.g. sarvam:saaras:v4")
    lv.add_argument("--voice-layer", choices=VOICE_LAYERS, help="who hears you and speaks replies (default: sarvam if its key is set, else gemini-live, else openai-live)")
    lv.add_argument("--language", help="your language code (hi, gu, ta, ...) or auto (default)")
    lv.add_argument("--cwd", help="folder new files go in (default: your Desktop)")
    lv.add_argument("--max-turns", type=int, help="most steps per task (default 15)")
    lv.add_argument("--mute", action="store_true", help="show replies without speaking them")
    lv.add_argument("--no-barge-in", dest="barge_in", action="store_false", default=None,
                    help="don't stop a spoken reply when you talk over it (for loud speakers without headphones)")
    lv.add_argument("--stay-connected", dest="stay_connected", action="store_true", default=None,
                    help="keep one Gemini Live or OpenAI Realtime session open for the whole task, so you can "
                         "ask what it is doing or say ruko/stop mid-task")
    lv.add_argument("--talker", choices=TALKERS,
                    help="who talks with you: gemini-live, openai-live or sarvam (default: picked by your language)")
    lv.add_argument("--no-talker-voice", dest="talker_voice", action="store_false", default=None,
                    help="read the live talker's replies with the text-to-speech voice instead of the talker's own "
                         "voice (slower: a second call per reply)")
    lv.add_argument("--no-lanes", dest="lanes", action="store_false", default=None,
                    help="one agent does everything, as before: no live talker answering in front while it works")
    lv.add_argument("--screen", help="model that looks at the screen, e.g. anthropic:claude-haiku-5-5 (default: Claude or Gemini)")
    lv.add_argument("--no-screen", action="store_true", help="never use the mouse and keyboard; commands and browser only")
    lv.add_argument("--camera", action="store_true", default=None, help=CAMERA_HELP)
    lv.add_argument("--always-listen", action="store_true", default=None,
                    help="keep the microphone open between tasks, so you just speak instead of clicking first; "
                         "audio stays local until the task ends unless --stream-input is enabled")
    lv.add_argument("--pause-ms", type=int, default=None, metavar="MS",
                    help="how long a pause ends what you said, in ms (default 750, 700 with --speed fast; "
                         "1000 was the old wait; 300 to 5000)")
    lv.add_argument("--fast-mode", action="store_true", default=None,
                    help="OpenAI models only: ask for OpenAI's Fast mode, quicker answers at about twice the price")
    lv.add_argument("--early-open", action="store_true", default=None,
                    help='"open Notepad and type ..." opens Notepad while you are still saying the rest (off by default)')
    lv.add_argument("--stream-input", action="store_true",
                    help="send microphone audio to the talker during speech, before the end of a request")
    lv.add_argument("--instructions-file", help=INSTRUCTIONS_HELP)
    lv.add_argument("--show-in-recordings", action="store_true", default=None, help="let the Flitli overlay appear in screen recordings; it stays out of the model's own screenshots")
    lv.add_argument("--dry-run", action="store_true", help="plan and highlight screen steps without clicking or typing")
    lv.add_argument("--demo", action="store_true", help="show the pointer on a scripted tour: no model, no keys, nothing is clicked or typed")
    lv.add_argument("--config", help="config file (default ~/.config/flitli/config.toml)")
    lv.set_defaults(func=cmd_live)

    wd = sub.add_parser("words", help="your own words (names of people, shops, projects) that Flitli spells your way")
    wd.add_argument("action", nargs="?", choices=("list", "add", "remove"), default="list")
    wd.add_argument("word", nargs="*")
    wd.set_defaults(func=cmd_words)

    und = sub.add_parser("undo", help="put back the files the last task created, moved, renamed, replaced or deleted")
    und.add_argument("--yes", action="store_true", help="don't ask first")
    und.add_argument("--config")
    und.set_defaults(func=cmd_undo)

    aud = sub.add_parser("audit", help="list the last task's screen steps; --undo reverses what it can")
    aud.add_argument("--undo", action="store_true", help="reverse the reversible steps, newest first, and say what stayed")
    aud.add_argument("--config")
    aud.set_defaults(func=cmd_audit)

    scr = sub.add_parser("screen", help="show the front window as the JSON the models read (Windows)")
    scr.add_argument("--watch", action="store_true", help="keep printing it whenever the screen changes")
    scr.add_argument("--wait", type=float, default=3, help="seconds to switch to the window you want (default 3)")
    scr.set_defaults(func=cmd_screen)

    rep = sub.add_parser("report", help="what the last requests took: time, tokens and rupees")
    rep.add_argument("--last", type=int, default=10, help="how many requests (default 10)")
    rep.add_argument("--config", help="config file (default ~/.config/flitli/config.toml)")
    rep.set_defaults(func=cmd_report)

    search = sub.add_parser("search", help="find local files and folders offline by name")
    search.add_argument("pattern", nargs="?", help='words or a quoted wildcard pattern such as "*.pdf"')
    search.add_argument("--type", default="", help="file extension or group, e.g. pdf or image")
    search.add_argument("--modified", choices=("today", "yesterday", "last-week"), default="")
    search.add_argument("--min-bytes", type=int, default=0, help="minimum file size in bytes")
    search.add_argument("--limit", type=int, default=30, help="maximum results (default 30)")
    search.add_argument("--refresh", action="store_true", help="rebuild the index before searching")
    search.add_argument("--watch", action="store_true", help="watch for folder changes until Ctrl+C")
    search.add_argument("--config", help="config file (default ~/.config/flitli/config.toml)")
    search.set_defaults(func=cmd_search)

    doc = sub.add_parser("doctor", help="show which keys, model, browser and apps Flitli can use")
    doc.add_argument("--config")
    doc.add_argument("--speed", action="store_true", help="time one short model call, a control read and a screenshot")
    doc.add_argument("--json", action="store_true", help="with --speed: print the timings as JSON")
    doc.add_argument("--provider", action="append", help="with --speed: the model to time, e.g. gemini:gemini-3.5-flash; "
                     "repeat it to compare models")
    doc.add_argument("--reasoning", action="append", choices=REASONING_LEVELS,
                     help="with --speed: how much the model thinks (default off); repeat it to compare, "
                          "e.g. --reasoning off --reasoning default")
    doc.add_argument("--runs", type=int, default=1, help="with --speed: calls per model; times are the median (default 1)")
    doc.add_argument("--net", action="store_true",
                     help="time a new connection to each service against a kept-open one (a HEAD, no key, nothing charged)")
    doc.add_argument("--live", action="store_true",
                     help="try each live voice service (Gemini Live, OpenAI Realtime, Sarvam) with one short turn")
    doc.add_argument("--hear", action="store_true",
                     help="say one sentence and see what each live voice service heard")
    doc.set_defaults(func=cmd_doctor)

    lang = sub.add_parser("languages", help="list the languages Flitli understands and speaks")
    lang.set_defaults(func=cmd_languages)

    mods = sub.add_parser("models", help="list models available for your configured keys")
    mods.add_argument("--provider", help="check a single provider, e.g. openai, anthropic, gemini, ollama")
    mods.add_argument("--json", action="store_true", help="print the model list as JSON")
    mods.add_argument("--config", help="config file (default ~/.config/flitli/config.toml)")
    mods.set_defaults(func=cmd_models)

    bn = sub.add_parser("bench", help="measure seconds per step across a benchmark task list")
    bn.add_argument("--dry-run", action="store_true", help="run offline using scripted fake replies (no API key)")
    bn.add_argument("--tasks", help="path to a JSON task list (default: bundled bench_tasks.json)")
    bn.add_argument("-o", "--output", help="save benchmark results as JSON")
    bn.add_argument("--json", action="store_true", help="print benchmark results as JSON")
    bn.add_argument("--compare", nargs=2, metavar=("BEFORE", "AFTER"), help="compare two saved benchmark JSON files")
    bn.add_argument("--provider", action="append",
                    help="model to benchmark, e.g. anthropic:claude-haiku-5-5; repeat it to compare models on the same tasks")
    bn.add_argument("--speed", action="append", choices=SPEEDS,
                    help="fast, balanced or smart; repeat it to compare, e.g. --speed fast --speed balanced --speed smart")
    bn.add_argument("--reasoning", action="append", choices=REASONING_LEVELS,
                    help="how much the model thinks (default off); repeat it to compare, e.g. --reasoning off --reasoning default")
    bn.add_argument("--config", help="config file (default ~/.config/flitli/config.toml)")
    bn.set_defaults(func=cmd_bench)

    ev = sub.add_parser("eval", help="real-world tasks in 10 languages, checked in a throwaway folder: success rate, time, cost")
    ev.add_argument("--provider", action="append",
                    help="model to test, e.g. anthropic:claude-haiku-5-5; repeat it to compare models on the same tasks")
    ev.add_argument("--language", action="append", help="only these languages, e.g. --language hi --language ta")
    ev.add_argument("--task", action="append", help="only these tasks, by name (e.g. move-pdfs)")
    ev.add_argument("--tasks", help="a JSON suite of your own (default: the bundled eval_tasks.json)")
    ev.add_argument("--dry-run", action="store_true", help="replay each task's scripted steps, no model: checks the suite itself")
    ev.add_argument("-o", "--output", help="save every result as JSON")
    ev.add_argument("--markdown", help="write the results as a Markdown page, e.g. BENCHMARKS.md")
    ev.add_argument("--json", action="store_true", help="print the results as JSON")
    ev.add_argument("--config", help="config file (default ~/.config/flitli/config.toml)")
    ev.set_defaults(func=cmd_eval)
    return p


def main(argv: list[str] | None = None) -> int:
    from .config import load_env_files

    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0].startswith("--") and argv[0] not in ("--version", "-h", "--help"):
        argv = ["do", *argv]  # plain `flitli` asks what to do
    args = build_parser().parse_args(argv)
    load_env_files()
    try:
        return int(args.func(args) or 0)
    except (ConfigError, languages.LanguageError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
