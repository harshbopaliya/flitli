"""Session-only controls. Never store keys or change the user's defaults."""

from dataclasses import replace
from queue import Empty, Queue
import sys
from threading import Thread

from .. import languages
from ..config import ConfigError, SPEEDS, VENDORS, VOICE_LAYERS, split_spec
from ..voice.stt import local_input


def configure_local_input(cfg):
    """An explicit local recognizer must win over saved live voice credentials."""
    if not local_input(cfg):
        return
    from ..voice.stt import make_stt
    make_stt(cfg.stt, cfg)
    if cfg.stream_input or cfg.english_brain:
        raise ConfigError("Local speech uses buffered input. Turn off streaming and English translation mode.")
    cfg.lanes = cfg.stay_connected = False
    cfg.talker = ""


def validate_bridge(cfg):
    if not cfg.english_brain:
        return
    if languages.normalize(cfg.language) not in languages.INDIAN or cfg.translate == "no":
        raise ConfigError("Choose an Indian language and enable translation for English task mode.")
    from ..voice.talker import pick_lane

    lane = pick_lane(cfg, cfg.language)
    if not cfg.lanes or not lane:
        raise ConfigError("English task mode needs a live talker with a configured key.")
    if not cfg.translate:
        cfg.translate = lane.split("-")[0]
    vendor, _ = split_spec(cfg.translate)
    if not cfg.api_key(vendor):
        raise ConfigError(f"Reply translation needs {cfg.vendor(vendor).key_envs[0]}.")


def configure(cfg):
    import tkinter as tk
    from tkinter import ttk
    from ..llm import get_model, list_configured_models
    from ..voice.talker import lane_ready
    from ..voice.tts import can_say

    result = None
    root = tk.Tk()
    root.title("Flitli  •  Live")
    root.resizable(False, False)
    dark, ink, muted, accent = "#141521", "#FAF9FF", "#B9B9D2", "#91F1D1"
    root.configure(bg=dark, padx=22, pady=12)
    family = "Nirmala UI" if root.tk.call("tk", "windowingsystem") == "win32" else "Noto Sans"
    font = (family, 10)
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure("TCombobox", padding=4, arrowsize=14)

    def label(text, color=ink, size=10):
        item = tk.Label(root, text=text, bg=dark, fg=color, font=(family, size, "bold"),
                        anchor="w", justify="left", wraplength=390)
        item.pack(fill="x")
        return item

    def choice(title, options, current, editable=False):
        label(title, muted, 9)
        box = ttk.Combobox(root, values=list(options), width=40, font=font,
                           state="normal" if editable else "readonly")
        box.set(current)
        box.pack(fill="x", pady=(2, 5))
        return box

    def toggle(title, initial):
        var = tk.BooleanVar(root, value=initial)
        tk.Checkbutton(root, text=title, variable=var, bg=dark, fg=ink, selectcolor="#313449",
                       activebackground=dark, activeforeground=accent, font=font,
                       anchor="w").pack(fill="x")
        return var

    label("FLITLI    /    LIVE", accent, 9)
    label("Speak your language", ink, 17).pack_configure(pady=(0, 6))
    labels = {f"{name}   ·   {languages.NATIVE_NAMES[code]}": code
              for code, name in languages.INDIAN.items()}
    current = languages.normalize(cfg.language)
    lang = choice("Conversation language", ["Auto", *labels, "English"],
                  next((label for label, code in labels.items() if code == current),
                       languages.name(current) or "Auto"))
    voice = choice("Voice service", ["Auto", *VOICE_LAYERS, "Local"],
                   "Local" if local_input(cfg) else cfg.talker or cfg.voice_layer or "Auto")
    models = [f"{name}:{cfg.speed_model(name)}" for name in VENDORS if name != "fake"]
    brain = choice("Task model   /   type vendor:model", ["Auto", *models], cfg.provider or "Auto", True)
    lookup = tk.Button(root, text="Find models for selected provider", bg="#313449", fg=accent,
                       font=font, relief="flat", cursor="hand2")
    lookup.pack(fill="x", pady=(0, 5))
    speed = choice("Model speed", SPEEDS, cfg.speed)
    actions = choice("Pointer and typing speed", ("auto", "careful", "normal", "quick"), cfg.action_speed)
    bridge = toggle("Translate through English for the task model", cfg.english_brain)
    listen = toggle("Keep listening between tasks", cfg.always_listen)
    stream = toggle("Send audio while I speak (lower latency)", cfg.stream_input)
    controls = (toggle("Use control labels without screenshots", cfg.controls_only)
                if sys.platform == "win32" else None)
    status = label("", muted, 9)
    status.pack_configure(pady=5)

    def selected():
        layer = "" if voice.get() in ("Auto", "Local") else voice.get()
        stt = cfg.stt
        if voice.get() == "Local":
            stt = cfg.stt if local_input(cfg) else "local:whisper-1"
        elif local_input(cfg):
            stt = ""
        spec = brain.get().strip()
        return replace(cfg.with_speed(speed.get()), language=languages.normalize(labels.get(lang.get(), lang.get())),
                       stt=stt, voice_layer=layer, talker=layer, always_listen=listen.get(), action_speed=actions.get(),
                       provider="" if spec == "Auto" else spec, english_brain=bridge.get(), stream_input=stream.get(),
                       controls_only=controls.get() if controls is not None else True)

    def preview(event=None):
        option = selected()
        from ..voice import indic
        caption = option.language and not can_say(option.language, option)
        note = "Audio goes to the selected cloud service."
        if local_input(option):
            note = "Local audio · the task model receives the transcript."
        if option.controls_only:
            note += "\nThe desktop model can read control labels."
        if caption:
            note += "\nReplies appear as captions for this language."
        elif indic.enabled(option.language) and option.language in indic.PREVIEW:
            note += "\nLocal speech for this language is in preview."
        status.configure(text=note, fg=muted)

    def discover():
        option = selected()
        try:
            vendor, _ = split_spec(option.model_spec())
            option.vendor(vendor)
        except ValueError as exc:
            status.configure(text=str(exc), fg="#FFADB9")
            return
        answers = Queue()
        lookup.configure(state="disabled")
        status.configure(text=f"Looking up {vendor} models…", fg=muted)

        def fetch():
            try:
                _, state, ids = list_configured_models(option, vendor)[0]
                answers.put(sorted(set(ids)) if state == "ok" else [])
            except Exception:
                answers.put([])

        def show():
            try:
                ids = answers.get_nowait()
            except Empty:
                root.after(100, show)
                return
            lookup.configure(state="normal")
            if ids:
                brain.configure(values=list(dict.fromkeys([*(f"{vendor}:{name}" for name in ids), "Auto", *models])))
                status.configure(text=f"Found {len(ids)} models for {vendor}. Choose a chat model above.", fg=accent)
                brain.focus_set()
            else:
                status.configure(text=f"No list available. Check {vendor} settings or type {vendor}:model-id.", fg=muted)

        Thread(target=fetch, daemon=True).start()
        show()

    lookup.configure(command=discover)

    def start():
        nonlocal result
        try:
            option = selected()
            option.task_fast_spec()
            spec = option.model_spec()
            vendor, _ = split_spec(spec)
            get_model(spec, option)
            if vendor != "bedrock" and option.vendor(vendor).needs_key and not option.api_key(vendor):
                raise ConfigError(f"Set {option.vendor(vendor).key_envs[0]} for this model.")
            configure_local_input(option)
            if not local_input(option) and not lane_ready(option, option.voice()):
                raise ConfigError("Set the API key for your voice service first.")
            validate_bridge(option)
        except ValueError as exc:
            status.configure(text=str(exc), fg="#FFADB9")
            return
        result = option
        root.destroy()

    for box in (lang, voice):
        box.bind("<<ComboboxSelected>>", preview)
    if controls is not None:
        controls.trace_add("write", lambda *_: preview())
    preview()
    tk.Button(root, text="Start live session", command=start, bg=accent, fg=dark, relief="flat",
              font=(family, 11, "bold"), cursor="hand2", pady=8).pack(fill="x")
    root.bind("<Escape>", lambda event: root.destroy())
    root.mainloop()
    return result
