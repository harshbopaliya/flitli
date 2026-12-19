"""`flitli do`: a CLI-first agent loop.

The model writes one action per line. Each line runs, and its result goes
back to the model next turn, until it writes `done`. Actions, cheapest first:

    run "command"            a shell command (PowerShell on Windows, sh elsewhere)
    write "path" <<EOF       a whole file: its lines follow, then a line EOF
    app NAME ARGS...         an app's own CLI (LibreOffice, Godot, Blender, ...)
    browser ARGS...          agent-browser: open URL, snapshot -i, click @e1, fill @e2 "x", get url
    find "words or *.glob"   search the local file-tree index
    tree "folder"            list a folder from the index
    gui "goal"               a step only the screen can do: the screen agent looks and clicks
    ask "question"           ask the user yes/no before anything irreversible
    say "text"               tell the user something, in their language
    done "summary"           finish, with a short summary in the user's language
"""

from __future__ import annotations

import platform
import re
import shlex
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .. import languages
from ..llm.base import Message
from ..llm.pricing import cost_inr, stt_cost_inr, translate_cost_inr, tts_cost_inr
from . import apps, browser, shell
from .filetree import FileTree, user_folders

VERBS = ("run", "write", "app", "browser", "find", "tree", "gui", "ask", "say", "done")
MAX_TURNS = 15
MAX_ACTIONS_PER_TURN = 8
# Room for a whole program in one reply (a small game is ~3,000 tokens).
MAX_REPLY_TOKENS = 8000
# Older turns are cut down so long tasks stay within the model's context and
# cost less: the latest FULL_TURNS results stay whole, older ones shrink.
FULL_TURNS = 3
OLD_RESULT_CHARS = 400
REPEAT_LIMIT = 3  # the same actions this many turns in a row: stop


@dataclass
class Action:
    verb: str
    arg: str  # the rest of the line, unquoted for string verbs
    raw: str
    body: str | None = None  # the lines of a <<EOF block, when there is one
    cut_off: bool = False  # the block never reached its end line


# `write "path" <<EOF` / `run <<'END'`: the lines that follow, up to END, are the body.
HEREDOC = re.compile(r"\s*<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1\s*$")


def unquote(text: str) -> str:
    """'"a \\"b\\""' -> 'a "b"'. Text without surrounding quotes is returned stripped."""
    t = text.strip()
    if len(t) >= 2 and t[0] == t[-1] and t[0] in "\"'":
        body = t[1:-1]
        out, i = [], 0
        while i < len(body):
            c = body[i]
            if c == "\\" and i + 1 < len(body):
                nxt = body[i + 1]
                out.append({"n": "\n", "t": "\t", '"': '"', "'": "'", "\\": "\\"}.get(nxt, "\\" + nxt))
                i += 2
                continue
            out.append(c)
            i += 1
        return "".join(out)
    return t


def parse(text: str) -> list[Action]:
    """Action lines of a model reply. Prose, bullets and code fences are
    skipped; `run: cmd` and `run cmd` work as well as `run "cmd"`."""
    actions: list[Action] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].strip().lstrip("-*0123456789.) ").strip("`").strip()
        i += 1
        if not line:
            continue
        verb, _, rest = line.partition(" ")
        verb = verb.lower().rstrip(":")
        if verb not in VERBS:
            continue
        rest = rest.strip()
        if rest.startswith(":"):
            rest = rest[1:].strip()
        heredoc = HEREDOC.search(rest) if verb in ("run", "write") else None
        if heredoc:  # a block: take the following lines verbatim
            end, body, closed = heredoc.group(2), [], False
            while i < len(lines):
                body_line = lines[i]
                i += 1
                if body_line.strip() == end:
                    closed = True
                    break
                body.append(body_line)
            head = unquote(rest[:heredoc.start()])
            block = "\n".join(body)
            raw = f"{line}  ({len(body)} lines)"
            if verb == "write":
                actions.append(Action(verb, head, raw, block + "\n", cut_off=not closed))
            else:
                actions.append(Action(verb, block, raw, cut_off=not closed))
            continue
        if verb == "run" and re.search(r"@['\"]\s*$", rest):  # a PowerShell here-string
            close = rest.rstrip()[-1] + "@"
            body = [rest]
            while i < len(lines):
                body.append(lines[i])
                i += 1
                if lines[i - 1].lstrip().startswith(close):
                    break
            actions.append(Action(verb, unquote("\n".join(body)), f"{line}  ({len(body) - 1} lines)"))
            continue
        arg = rest if verb in ("app", "browser") else unquote(rest)
        actions.append(Action(verb, arg, line))
    return actions


class StreamParser:
    """parse() fed a reply chunk by chunk. feed(chunk) returns the actions
    that have become complete since the last call, so the agent can run each
    one the moment its line (or its whole block) has arrived. A write or run
    block is held back until its closing line; a line still being written is
    held back until its newline. finish() flushes anything left when the
    stream ends, marking an unterminated block cut_off like parse() does."""

    def __init__(self) -> None:
        self._buf = ""
        self._block: dict | None = None

    @staticmethod
    def _clean(raw_line: str) -> str:
        return raw_line.strip().lstrip("-*0123456789.) ").strip("`").strip()

    def feed(self, chunk: str) -> list[Action]:
        self._buf += chunk
        out: list[Action] = []
        while True:
            nl = self._buf.find("\n")
            if nl == -1:
                break  # only a partial line left; wait for its newline
            raw_line, self._buf = self._buf[:nl], self._buf[nl + 1:]
            self._consume(raw_line, out)
        return out

    def finish(self) -> list[Action]:
        out: list[Action] = []
        if self._buf:  # a final line that never got a newline
            leftover, self._buf = self._buf, ""
            self._consume(leftover, out)
        if self._block is not None:  # a block whose closing line never came
            out.append(self._emit_block(closed=False))
            self._block = None
        return out

    def _consume(self, raw_line: str, out: list[Action]) -> None:
        if self._block is not None:
            b = self._block
            if b["kind"] == "heredoc":
                if raw_line.strip() == b["end"]:
                    out.append(self._emit_block(closed=True))
                    self._block = None
                else:
                    b["body"].append(raw_line)
            else:  # a PowerShell here-string
                b["body"].append(raw_line)
                if raw_line.lstrip().startswith(b["close"]):
                    out.append(self._emit_block(closed=True))
                    self._block = None
            return
        line = self._clean(raw_line)
        if not line:
            return
        verb, _, rest = line.partition(" ")
        verb = verb.lower().rstrip(":")
        if verb not in VERBS:
            return
        rest = rest.strip()
        if rest.startswith(":"):
            rest = rest[1:].strip()
        heredoc = HEREDOC.search(rest) if verb in ("run", "write") else None
        if heredoc:
            self._block = {"kind": "heredoc", "verb": verb, "line": line,
                           "head": unquote(rest[:heredoc.start()]),
                           "end": heredoc.group(2), "body": []}
            return
        if verb == "run" and re.search(r"@['\"]\s*$", rest):
            self._block = {"kind": "herestring", "verb": verb, "line": line,
                           "close": rest.rstrip()[-1] + "@", "body": [rest]}
            return
        arg = rest if verb in ("app", "browser") else unquote(rest)
        out.append(Action(verb, arg, line))

    def _emit_block(self, closed: bool) -> Action:
        b = self._block
        assert b is not None
        if b["kind"] == "herestring":
            return Action(b["verb"], unquote("\n".join(b["body"])),
                          f'{b["line"]}  ({len(b["body"]) - 1} lines)')
        block = "\n".join(b["body"])
        raw = f'{b["line"]}  ({len(b["body"])} lines)'
        if b["verb"] == "write":
            return Action(b["verb"], b["head"], raw, block + "\n", cut_off=not closed)
        return Action(b["verb"], block, raw, cut_off=not closed)


def split_args(rest: str) -> list[str]:
    try:
        return shlex.split(rest, posix=True)
    except ValueError:
        return rest.split()


def _app_needs_confirmation(app_name: str, args: list[str], raw_arg: str) -> str | None:
    """Confirm risky shell patterns or file-downloading app invocations before running."""
    why = shell.needs_confirmation(raw_arg)
    if why:
        return why
    low = app_name.lower()
    if low == "curl" and any(
        a in ("-o", "--output", "-O", "--remote-name", "-T", "--upload-file")
        or a.startswith(("-o", "--output=", "--upload-file="))
        for a in args
    ):
        return "downloads or overwrites a file"
    if low in ("yt-dlp", "ytdlp") and not ({"-s", "--simulate", "-j", "--dump-json", "-F", "--list-formats"} & set(args)):
        return "downloads media files from a URL"
    return None


@dataclass
class Hooks:
    confirm: Callable[[str], bool]  # question -> the user's yes
    say: Callable[[str], None]  # text for the user (printed and maybe spoken)
    log: Callable[[str], None] = lambda s: None  # step-by-step trace
    gui: Callable[[str], str] | None = None  # goal -> result text
    stopped: Callable[[], bool] = lambda: False  # True once the user stopped the task (no more steps run)
    # Called before each step: waits while the user is talking mid-task (the onset lock,
    # voice/session.py) and returns what they said as a correction ("" for none).
    interject: Callable[[], str] = lambda: ""
    note: Callable[[str], None] = lambda s: None  # a step finished: what came of it (for the live voice session)


@dataclass
class Outcome:
    done: bool = False
    summary: str = ""
    turns: int = 0
    steps: list[str] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    # screen agent's own model usage, summed over this task's gui steps
    screen_input_tokens: int = 0
    screen_output_tokens: int = 0
    # voice usage this task (filled by the voice layer after the agent runs)
    stt_seconds: float = 0.0
    session_seconds: list[float] = field(default_factory=list)  # audio sent to each live voice session
    tts_chars: int = 0
    translate_chars: int = 0
    # cost of each part in INR; None means the price for that part is not known
    model_cost_inr: float | None = None
    screen_cost_inr: float | None = None
    listen_cost_inr: float | None = None
    speak_cost_inr: float | None = None
    translate_cost_inr: float | None = None
    session_cost_inr: float | None = None
    cost_missing: list[str] = field(default_factory=list)  # parts that ran but have no price
    cost_inr: float | None = None  # total of the known parts, None when none is known

    def recompute_cost(self) -> None:
        """Set cost_inr (sum of known parts) and cost_missing (parts that ran
        but have no price) from the per-part costs. A part counts only when it
        actually ran, so a task with no voice or screen use still totals to the
        model cost alone, and an unknown price is listed, never shown as zero."""
        model_ran = bool(self.input_tokens or self.output_tokens or self.model_cost_inr is not None)
        parts = {
            "model": (self.model_cost_inr, model_ran),
            "screen": (self.screen_cost_inr, self.screen_input_tokens or self.screen_output_tokens),
            "listening": (self.listen_cost_inr, self.stt_seconds),
            "speaking": (self.speak_cost_inr, self.tts_chars),
            "translating": (self.translate_cost_inr, self.translate_chars),
            "voice session": (self.session_cost_inr, sum(self.session_seconds)),
        }
        known = [cost for cost, used in parts.values() if used and cost is not None]
        self.cost_missing = [name for name, (cost, used) in parts.items() if used and cost is None]
        self.cost_inr = sum(known) if known else None

    def add_voice_usage(self, usage) -> None:
        """Fold a voice.usage.VoiceUsage tally (listening, speaking, translating)
        into the cost, then recompute the total. Call once after the agent runs."""
        self.stt_seconds = usage.stt_seconds
        self.tts_chars = usage.tts_chars
        self.translate_chars = usage.translate_chars
        if usage.stt_seconds:
            self.listen_cost_inr = stt_cost_inr(usage.stt_vendor, usage.stt_seconds)
        if usage.tts_chars:
            self.speak_cost_inr = tts_cost_inr(usage.tts_vendor, usage.tts_chars)
        if usage.translate_chars:
            self.translate_cost_inr = _translate_cost(usage)
        self.session_seconds = [s for s in getattr(usage, "sessions", {}).values() if s > 0]
        if self.session_seconds:
            self.session_cost_inr = stt_cost_inr(usage.session_vendor, sum(self.session_seconds))
        self.recompute_cost()


def _translate_cost(usage) -> float | None:
    """Translating in INR: Sarvam by characters, a chat model by its tokens;
    None when either part ran and has no known price."""
    model_chars = getattr(usage, "translate_model_chars", 0)
    api_chars = usage.translate_chars - model_chars
    total = 0.0
    if api_chars:
        part = translate_cost_inr(usage.translate_vendor, api_chars)
        if part is None:
            return None
        total += part
    if model_chars:
        part = cost_inr(getattr(usage, "translate_model", ""), getattr(usage, "translate_input_tokens", 0),
                        getattr(usage, "translate_output_tokens", 0))
        if part is None:
            return None
        total += part
    return total


def said_note(said: str) -> str:
    """How words the user said mid-task reach the model."""
    return (f'While you were working, the user said: "{said}". Treat it as a correction to the task: '
            "change your plan to follow it, and do not undo their earlier work unless they asked.")


def compact(messages: list[Message], full_turns: int = FULL_TURNS, keep_chars: int = OLD_RESULT_CHARS) -> list[Message]:
    """The conversation to send: the system prompt and the task as they are,
    the last `full_turns` result messages whole, older results shortened."""
    results = [i for i, m in enumerate(messages) if m.role == "user" and m.content.startswith("Results:")]
    old = set(results[:-full_turns]) if full_turns else set(results)
    out = []
    for i, m in enumerate(messages):
        if i in old and len(m.content) > keep_chars:
            out.append(Message(m.role, m.content[:keep_chars] + "\n[older output shortened]"))
        else:
            out.append(m)
    return out


GUI_ON = """a screen agent looks at the screen and uses mouse and keyboard in ANY app, like a person.
                           Use it for apps with no command line, and for what only shows on screen (typing into an
                           open window, clicking a button). One clear goal per gui, e.g.
                           gui "Open Notepad, make a new tab and type: I am Flitli"
                           Do not start the app with run first: the screen agent reuses an app that is already
                           open, asks the person once before opening one, and never touches their open work.
                           The result says what happened."""
GUI_OFF = """only when nothing above can do it. No screen agent is running now: tell the user what to click."""


def system_prompt(language: str, found_apps: dict[str, str], has_browser: bool, tree_summary: str, cwd: str,
                  has_screen: bool = False) -> str:
    lang = languages.name(language) if language else (
        "the same language and the same script as the user's own message (first work out which language it is; "
        "English when it is in English; an Indian language typed in Latin letters is answered in that language, "
        "in Latin letters)")
    places = "\n".join(f"  {name}: {path}" for name, path in user_folders().items())
    os_name = f"{platform.system()} {platform.release()}"
    return f"""You are Flitli, an agent that does tasks on the user's computer for people who are not technical.
They only see the result. Do the task with as few steps as possible.

Computer: {os_name}. Shell: {shell.shell_name()}. Home: {Path.home()}. Working folder: {cwd}. Date: {time.strftime('%Y-%m-%d')}.
The user's own folders. When they say Desktop, Documents and so on, use exactly these, even if a folder with
the same name exists elsewhere:
{places}

Write actions, one per line, and nothing else. Use the first one that can do the job:
  run "command"            one {shell.shell_name()} command. Its output comes back to you.
  run <<EOF                a script of several lines: the lines follow, then a line EOF.
  write "path" <<EOF       create a file with exactly the lines that follow, then a line EOF.
                           Use this for every code or text file; a path without a folder goes in the working folder.
  app NAME ARGS...         an installed app's own command line (list below).
  browser ARGS...          the web browser through agent-browser{'' if has_browser else ' (NOT installed: avoid)'}:
                           browser open URL | browser snapshot -i | browser click @e1 | browser fill @e2 "text"
                           | browser press Enter | browser get url | browser get text @e3 | browser close
                           After open or click, take a new snapshot before using refs again.
  find "words or *.ext"    search by name, or use "photos from yesterday" or "PDFs from last week".
  tree "folder"            list a folder from the index.
  gui "goal"               {GUI_ON if has_screen else GUI_OFF}
  ask "question"           a yes/no question to the user. Ask BEFORE anything that sends, posts, buys, pays,
                           deletes, overwrites or installs, unless the user already asked for exactly that.
  say "text"               a short message to the user.
  done "summary"           finish. One or two plain sentences: what you did and where the result is.

Rules:
- Write every say, ask and done text in {lang}. Commands, paths and code stay as they are.
- Begin your first reply with one short say that tells the user what you are about to do, e.g. that you are
  opening VS Code and writing the game, then the actions in the same reply. Do not wait for an answer.
- When the user asks for a program, script or game: write the file, open it in VS Code so they see the code
  (app vscode "path"; Notepad if VS Code is not installed, even when they named Notepad), then start it so they
  see it running.
- Prefer run and app over browser, and browser over gui. Never use gui for files, folders, documents or settings.
- Write files with write, in the folder the user named; if none, use the working folder.
- Start programs that keep running (a game, an app window, a server) without waiting for them:
  {'Start-Process' if shell.shell_name() == 'PowerShell' else 'nohup ... &'}. A run that waits more than {int(shell.TIMEOUT_S)} s is stopped.
- Up to {MAX_ACTIONS_PER_TURN} actions a turn; you see all their results next turn. When one fails, read the error and fix it.
- Never guess a result you did not see. Never print passwords or keys.
- Never enter passwords, OTPs, or payment details into forms; if a site needs login, use ask or say so the user can sign in themselves.
- When the task is done, write done. When it cannot be done, write done and say why.

Apps with a CLI on this computer:
{apps.describe(found_apps)}

The user's folders (find and tree search these):
{tree_summary}
"""


class DoAgent:
    def __init__(self, provider, hooks: Hooks, data_dir: str, language: str = "", cwd: str | None = None,
                 max_turns: int = MAX_TURNS, tree: FileTree | None = None,
                 browser_profile: bool = False, browser_cdp: str = ""):
        self.provider = provider
        self.hooks = hooks
        self.language = language
        self.cwd = cwd or str(Path.home())
        self.max_turns = max_turns
        self.tree = tree or FileTree(data_dir)
        self.browser_profile = browser_profile
        self.browser_cdp = browser_cdp
        self._browser_approved: bool | None = None
        self.found_apps = apps.installed()
        self.has_browser = browser.available()

    def execute(self, action: Action) -> str | None:
        """Run one action. Returns its result text for the model, or None for
        done (the loop ends)."""
        verb, arg = action.verb, action.arg
        if action.cut_off:
            return "this block had no end line (your reply may have been cut off), so nothing ran. Send it again, shorter if needed."
        if verb == "run":
            why = shell.needs_confirmation(arg)
            if why and not self.hooks.confirm(f"This command {why}:\n  {arg}\nRun it?"):
                return "the user said no; do not run it. Find another way or ask what they want."
            return shell.run(arg, cwd=self.cwd).text()
        if verb == "write":
            return self.write(arg, action.body or "")
        if verb == "app":
            parts = split_args(arg)
            if not parts:
                return "app needs a name, e.g. app libreoffice --headless --convert-to pdf file.docx"
            why = _app_needs_confirmation(parts[0], parts[1:], arg)
            if why and not self.hooks.confirm(f"This app command {why}:\n  app {arg}\nRun it?"):
                return "the user said no; do not run it. Find another way or ask what they want."
            return apps.run(parts[0], parts[1:], cwd=self.cwd).text()
        if verb == "browser":
            args = split_args(arg)
            if (self.browser_profile or self.browser_cdp) and self._browser_approved is None:
                self._browser_approved = self.hooks.confirm(browser.PROFILE_WARNING)
            if (self.browser_profile or self.browser_cdp) and not self._browser_approved:
                return "the user said no; do not attach to their signed-in browser."
            if browser.contains_secret(args):
                return "refused: never enter API keys or secrets into a web form; ask the user to sign in themselves."
            if args and args[0] == "eval" and not self.hooks.confirm(f"Run this script in the web page?\n  {arg}"):
                return "the user said no."
            return browser.run(args, auto_connect=self.browser_profile, cdp=self.browser_cdp).text()
        if verb == "find":
            hits = self.tree.find(arg)
            return "\n".join(hits) if hits else f"nothing named like {arg!r} in the index"
        if verb == "tree":
            return self.tree.listing(arg or str(Path.home()))
        if verb == "gui":
            if self.hooks.gui is None:
                return "the screen agent is not available yet; find a CLI or browser way, or tell the user what to click."
            result = self.hooks.gui(arg)
            self.hooks.log(f"screen: {result}")
            return result
        if verb == "ask":
            return "the user said yes" if self.hooks.confirm(arg) else "the user said no"
        if verb == "say":
            self.hooks.say(arg)
            return "said"
        if verb == "done":
            return None
        return f"unknown action {verb}"

    def _is_failure(self, action: Action, result: str) -> bool:
        """True when a step failed, so later steps that needed it are skipped.
        A cut-off block ran nothing; a run or app step failed on a non-zero
        exit. Other verbs carry no clear failure signal, so they don't stop
        the turn."""
        if action.cut_off:
            return True
        if action.verb in ("run", "app"):
            m = re.match(r"exit (-?\d+)", result)
            return bool(m) and m.group(1) != "0"
        return False

    def write(self, path: str, content: str) -> str:
        if not path:
            return 'write needs a path: write "folder/file.py" <<EOF'
        target = Path(path).expanduser()
        if not target.is_absolute():
            target = Path(self.cwd) / target
        if target.is_dir():
            return f"{target} is a folder, not a file"
        if target.exists() and not self.hooks.confirm(f"Replace the file {target}?"):
            return "the user said no; the file was not changed."
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8", newline="")
        except OSError as exc:
            return f"could not write {target}: {exc}"
        return f"wrote {target} ({content.count(chr(10))} lines)"

    def _finalize(self, out: Outcome) -> None:
        """Fold the screen model's tokens into the cost, then recompute the total.
        make_gui returns ScreenAgent.run (a bound method), so its __self__ is the
        screen agent that holds the token counts; a plain fallback gui has none."""
        screen = getattr(self.hooks.gui, "__self__", None)
        if screen is not None and hasattr(screen, "screen_input_tokens"):
            out.screen_input_tokens = screen.screen_input_tokens
            out.screen_output_tokens = screen.screen_output_tokens
            if screen.screen_input_tokens or screen.screen_output_tokens:
                out.screen_cost_inr = cost_inr(
                    screen.screen_model_name, screen.screen_input_tokens, screen.screen_output_tokens)
        out.recompute_cost()

    async def run(self, task: str) -> Outcome:
        out = Outcome()
        system = system_prompt(self.language, self.found_apps, self.has_browser, self.tree.summary(), self.cwd,
                               has_screen=self.hooks.gui is not None)
        messages = [Message("system", system), Message("user", task)]
        recent: list[tuple[str, ...]] = []
        cost_known = True
        total_cost = 0.0
        for turn in range(1, self.max_turns + 1):
            if self.hooks.stopped():
                out.summary = "Stopped by the user."
                self._finalize(out)
                return out
            said = self.hooks.interject()  # said while the model was thinking
            if self.hooks.stopped():
                out.summary = "Stopped by the user."
                self._finalize(out)
                return out
            if said:
                last = messages[-1]
                messages[-1] = Message(last.role, last.content + "\n\n" + said_note(said))
            out.turns = turn
            reply = ""
            usage = getattr(self.provider, "usage", None)
            if usage is not None:  # count this request only
                usage.input_tokens = usage.output_tokens = 0
                if hasattr(usage, "cached_tokens"):
                    usage.cached_tokens = 0

            # Act while the model is still writing: parse the reply as it
            # streams and run each action the moment it is complete, so the
            # first step (often a spoken line) starts before the answer ends.
            # A write or run block waits for its closing line, a half-written
            # line or block never runs, and the cost is tallied once the whole
            # answer is in.
            stream = StreamParser()
            turn_actions: list[Action] = []
            results: list[str] = []
            state: dict = {"stop": False, "user_stopped": False, "done": None}

            def dispatch(action: Action) -> None:
                turn_actions.append(action)
                if state["stop"] or len(turn_actions) > MAX_ACTIONS_PER_TURN:
                    return
                if self.hooks.stopped():
                    state["user_stopped"] = state["stop"] = True
                    return
                said_now = self.hooks.interject()  # the onset lock: wait while they talk
                if self.hooks.stopped():
                    state["user_stopped"] = state["stop"] = True
                    return
                if said_now:
                    results.append(f"[{len(results) + 1}] and the actions after it did not run. " + said_note(said_now))
                    state["stop"] = True
                    return
                self.hooks.log(action.raw)
                out.steps.append(action.raw)
                result = self.execute(action)
                if result is None:  # done: end once the whole answer and its cost are in
                    state["done"] = action
                    state["stop"] = True
                    return
                results.append(f"[{len(results) + 1}] {action.raw}\n{result}")
                self.hooks.note(f"{action.raw} -> {result.strip().splitlines()[0][:120] if result.strip() else 'done'}")
                if self._is_failure(action, result):  # don't run later steps that needed it
                    state["stop"] = True

            async for chunk in self.provider.stream(compact(messages), max_tokens=MAX_REPLY_TOKENS):
                reply += chunk
                for action in stream.feed(chunk):
                    dispatch(action)
            for action in stream.finish():  # a block the reply left open
                dispatch(action)

            usage = getattr(self.provider, "usage", None)
            if usage is not None:
                turn_in = usage.input_tokens
                turn_out = usage.output_tokens
                turn_cached = getattr(usage, "cached_tokens", 0)
                out.input_tokens += turn_in
                out.output_tokens += turn_out
                out.cached_tokens += turn_cached
                active = getattr(self.provider, "last", None) or self.provider
                turn_cost = cost_inr(getattr(active, "name", ""), turn_in, turn_out, turn_cached)
                if turn_cost is None:
                    cost_known = False
                else:
                    total_cost += turn_cost
                out.model_cost_inr = total_cost if cost_known else None
            messages.append(Message("assistant", reply))
            signature = tuple(a.raw for a in turn_actions[:MAX_ACTIONS_PER_TURN])
            recent = (recent + [signature])[-REPEAT_LIMIT:]
            if turn_actions and len(recent) == REPEAT_LIMIT and len(set(recent)) == 1:
                out.summary = "Stopped: the same steps kept repeating without progress."
                self._finalize(out)
                return out
            if state["user_stopped"]:
                out.summary = "Stopped by the user."
                self._finalize(out)
                return out
            if state["done"] is not None:
                out.done = True
                out.summary = state["done"].arg
                self.hooks.say(state["done"].arg)
                self._finalize(out)
                return out
            if not turn_actions:
                messages.append(Message("user", "Write actions only, one per line (run, write, app, browser, find, tree, gui, ask, say, done)."))
                continue
            messages.append(Message("user", "Results:\n\n" + "\n\n".join(results)))
            messages.append(Message("user", "Results:\n\n" + "\n\n".join(results)))
        out.summary = "Stopped: the turn limit was reached before the task was done."
        self._finalize(out)
        return out
