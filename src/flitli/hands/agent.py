"""`flitli do`: a CLI-first agent loop.

The model writes one action per line. Each line runs, and its result goes
back to the model next turn, until it writes `done`. Actions, cheapest first:

    run "command"            a shell command (PowerShell on Windows, sh elsewhere)
    write "path" <<EOF       a whole file: its lines follow, then a line EOF
    start "path"             run a Python file or web page and show it (program.py)
    window read|front|side   the open windows (screen/windows.py)
    app NAME ARGS...         an app's own CLI (LibreOffice, Godot, Blender, ...)
    browser ARGS...          agent-browser: open URL, snapshot -i, click @e1, fill @e2 "x", get url
    find "words or *.glob"   search the local file-tree index
    tree "folder"            list a folder from the index
    gui "goal"               a step only the screen can do: the screen agent looks and clicks
    camera "what to look at" one webcam frame, when the camera is on and the person asked (#129)
    wait "what for"          the next step needs a slow app: wait for its window to change (#131)
    trash "path"             delete a file or folder into Flitli's bin, so flitli undo can bring it back (#15)
    ask "question"           ask the user yes/no before anything irreversible
    say "text"               tell the user something, in their language
    done "summary"           finish, with a short summary in the user's language
"""

from __future__ import annotations

import os
import platform
import re
import shlex
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .. import languages
from ..llm.base import CONTEXT_MARK, Message
from ..llm.pricing import cost_inr, reported_cost_inr, stt_cost_inr, translate_cost_inr, tts_cost_inr
from . import apps, browser, shell
from .filetree import FileTree, user_folders
from .program import PRINTED

VERBS = ("run", "write", "app", "browser", "find", "tree", "gui", "camera", "wait", "trash", "excel", "start", "window", "draw", "ask", "say", "done",
         "cannot")
# A result that says the action did not do its job, so a "done" written with it is not true.
FAILED = re.compile(r"^(?:exit -?[1-9]\d*$|error: |nothing was written|could not |the screen agent (?:could not|can't|stopped)"
                    r"|stopped after \d+ screen steps|the user said no|refused: |unknown action |this block had no end line)", re.M)
# an action that only looks something up: what it found is the answer, so nothing is reported before it is read
LOOKUP = re.compile(r"""^(?:tree|find|window\s+["']?read|browser\s+(?:snapshot|get)"""
                    r"""|run\s+["'(]*(?:get-(?:child|content|item|process|volume|date)|dir|ls|cat|type|gci)\b)""", re.I)
# what a screen step returns when it did not plainly finish: a done after it in the same reply waits (#207)
GUI_UNSURE = re.compile(r"(?:could not|can't|cannot|blocked by safety guard|the user (?:said no|moved the mouse|started talking)"
                        r"|outcome could not be verified|Desktop control stopped|No screenshot available|Guidance"
                        r"|stopped by the user|^Stopped|the screen agent stopped|stopped after \d+ screen steps)", re.I | re.M)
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
        heredoc = HEREDOC.search(rest) if verb in ("run", "write", "excel", "draw") else None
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
            if verb in ("write", "excel", "draw"):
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
    """parse() fed a reply chunk by chunk, so the agent can run each action the
    moment its line (or its whole block) has arrived instead of waiting for the
    end of the answer (#82). feed(chunk) returns the actions completed since the
    last call; a block waits for its closing line and a line waits for its
    newline. finish() flushes anything left when the stream ends, marking an
    unterminated block cut_off as parse() does. The actions it yields, start to
    end, are exactly parse() of the whole text."""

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
        heredoc = HEREDOC.search(rest) if verb in ("run", "write", "excel", "draw") else None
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
        if b["verb"] in ("write", "excel", "draw"):
            return Action(b["verb"], b["head"], raw, block + "\n", cut_off=not closed)
        return Action(b["verb"], block, raw, cut_off=not closed)


def _norm(path: Path) -> str:
    """A path to compare by: resolved, and in one case on Windows."""
    try:
        path = path.resolve()
    except OSError:
        pass
    return os.path.normcase(str(path))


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
    # The next step depends on something slow outside Flitli (#131): wait for the window to change,
    # with no model call, while other tasks work. "what for" -> what came of it. None: no waiting here.
    wait: Callable[[str], str] | None = None
    # The open windows (screen/windows.py): "read w2" -> what came of it. None: not on this computer.
    window: Callable[[str], str] | None = None
    draw: Callable[[str, bool], str] | None = None  # draw.py: (shapes, on the open drawing) -> what came of it
    # The status pill (#42): before each step, wait while paused; False when stopping, so no step starts.
    gate: Callable[[], bool] = lambda: True
    progress: Callable[[int, int], None] = lambda step, total: None  # "Step 3 of 6"
    # the language to write in now, when the person may change it while the task runs ("": as at the start)
    language: Callable[[], str] = lambda: ""
    # the task's last line is about to be said: a change said from now on needs a new task
    closing: Callable[[], None] = lambda: None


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
    talker_cost_inr: float | None = None
    talker_calls: int = 0
    cost_missing: list[str] = field(default_factory=list)  # parts that ran but have no price
    cost_inr: float | None = None  # total of the known parts, None when none is known
    # where the time went (#170), in milliseconds: the model's replies (and the first
    # one alone), the actions, and of those the screen agent's gui steps
    model_ms: float = 0.0
    first_model_ms: float = 0.0
    model_calls: int = 0
    act_ms: float = 0.0
    screen_ms: float = 0.0
    model_name: str = ""
    models: list | None = None  # llm.tiers.ModelStats per model, when model tiers are on

    def recompute_cost(self) -> None:
        """Set cost_inr (sum of known parts) and cost_missing (parts that ran
        but have no price) from the per-part costs. A part counts only when it
        actually ran, so a task with no voice or screen use still totals to the
        model cost alone, and an unknown price is listed, never shown as zero."""
        model_ran = bool(self.model_calls or self.input_tokens or self.output_tokens or self.model_cost_inr is not None)
        parts = {
            "model": (self.model_cost_inr, model_ran),
            "screen": (self.screen_cost_inr, self.screen_input_tokens or self.screen_output_tokens),
            "listening": (self.listen_cost_inr, self.stt_seconds),
            "speaking": (self.speak_cost_inr, self.tts_chars),
            "translating": (self.translate_cost_inr, self.translate_chars),
            "voice session": (self.session_cost_inr, sum(self.session_seconds)),
            "talker": (self.talker_cost_inr, self.talker_calls),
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
        calls = getattr(usage, "talker_calls", [])
        self.talker_calls = len(calls)
        if calls:
            costs = [cost_inr(name, inp, out, cached) if inp or out else None
                     for name, inp, out, cached in calls]
            self.talker_cost_inr = sum(costs) if None not in costs else None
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


SAID_HEAD = 'While you were working, the user said: "'
SAID_TAIL = "If they ask for nothing new, go on with the task as it was."
SAID_NOTE = re.compile(re.escape(SAID_HEAD) + ".*?" + re.escape(SAID_TAIL), re.DOTALL)


def said_note(said: str) -> str:
    """How words the user said mid-task reach the model."""
    return (f'{SAID_HEAD}{said}". If these words ask for a change, treat them as a correction to the task: '
            f"change your plan to follow them, and do not undo their earlier work unless they asked. {SAID_TAIL}")


def compact(messages: list[Message], full_turns: int = FULL_TURNS, keep_chars: int = OLD_RESULT_CHARS) -> list[Message]:
    """The conversation to send: the system prompt and the task as they are,
    the last `full_turns` result messages whole, older results shortened."""
    results = [i for i, m in enumerate(messages) if m.role == "user" and m.content.startswith("Results:")]
    old = set(results[:-full_turns]) if full_turns else set(results)
    out = []
    for i, m in enumerate(messages):
        if i in old and len(m.content) > keep_chars:
            said = "".join("\n" + n.group(0) for n in SAID_NOTE.finditer(m.content) if n.end() > keep_chars)
            out.append(Message(m.role, m.content[:keep_chars] + "\n[older output shortened]" + said))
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
WAIT_ON = """  wait "what for"          when the next step depends on something slow outside you (an image being generated, a
                           download, an app or a page loading): wait once for its window to change instead of
                           checking again and again. Other tasks may work meanwhile. The result says if it changed.
"""
CAMERA_ON = """  camera "what to look at" one picture from the user's webcam, only when the user asked you to look at them or
                           through the camera ("how many fingers am I holding up?"). It comes with the next results,
                           once; answer from it with say or done. Never use it to look at the screen.
"""


WINDOW_ON = """  window read w2           what an open window shows, as JSON, without bringing it to the front or touching it.
                           window front w2 brings it to the front; window side w1 w2 puts them side by side.
"""
DRAW_ON = """  draw <<EOF               draw a picture in Paint while the user watches, then a line EOF. Use it for every "draw
                           ...", never gui. The page is x 0 to 150, y 0 to 100 (0 0 is the top left). One shape a line:
                           color red | line x y x y | path x y x y ... | rect x y w h fill blue | circle x y r fill red
                           | shape x y x y ... fill green (closed) | text x y height WORDS (A-Z, 0-9)
                           | chess 25 0 100 (x y size: a whole chess board with its pieces).
                           Big, simple shapes that fill the page. A fill stops at every line, so shapes may
                           touch or lie wholly inside another, but never cross its edge. It opens Paint itself; draw here <<EOF adds to the
                           drawing already open.
"""
EXCEL_ON = """  excel read               the sheet open in Excel now: its name and cells.
  excel "A1" <<EOF         write cells into the open sheet from A1: one row per line, a tab between columns, then a
                           line EOF. Write every value out, one to ten as ten lines. excel new "A1" <<EOF does
                           it in a new workbook. It starts Excel when needed; use it for cells, never gui or a file.
"""


def system_prompt(language: str, found_apps: dict[str, str], has_browser: bool, tree_summary: str, cwd: str,
                  has_screen: bool = False, has_camera: bool = False, has_wait: bool = False,
                  instructions: str = "", new_place: str = "", words: list[str] | None = None,
                  told: bool = False, has_windows: bool = False,
                  has_draw: bool = False) -> str:
    """The doer's whole system prompt: fixed text first, then CONTEXT_MARK and
    what changes from task to task (folders, date, language, the file tree).
    Providers reuse a repeated prompt start from cache, so the fixed part is
    byte-identical for every task in a session and only the tail is new."""
    fixed = fixed_prompt(found_apps, has_browser, has_screen=has_screen, has_camera=has_camera,
                         has_wait=has_wait, has_windows=has_windows, has_draw=has_draw)
    return fixed + CONTEXT_MARK + task_context(language, tree_summary, cwd, instructions=instructions,
                                               new_place=new_place, words=words, told=told)


def fixed_prompt(found_apps: dict[str, str], has_browser: bool, has_screen: bool = False, has_camera: bool = False,
                 has_wait: bool = False, has_windows: bool = False, has_draw: bool = False) -> str:
    """The part of the prompt that is the same for every task: what Flitli is, its actions and rules."""
    return f"""You are Flitli. You run on the user's computer: every action line you write is carried out there at once, and you
get its result. The user is not technical and only sees the result. Do the task with as few steps as possible.
Your whole reply is action lines, never a sentence. For example, "make a folder called Bills on the Desktop":
  run "mkdir 'Desktop path\\Bills'"
  done "The folder Bills is on your Desktop."

Write actions, one per line, and nothing else. Use the first one that can do the job:
  run "command"            one {shell.shell_name()} command. Its output comes back to you.
  run <<EOF                a script of several lines: the lines follow, then a line EOF.
  write "path" <<EOF       create a file with exactly the lines that follow, then a line EOF.
                           Use this for every code or text file; a path without a folder goes in the working folder.
  start "path"             run a Python file (.py) or web page (.html) and show it to the user: its window comes to
                           the front. The result says whether it really runs, its error, or what it printed.
  app NAME ARGS...         an installed app's own command line (list below).
  browser ARGS...          the web browser through agent-browser{'' if has_browser else ' (NOT installed: avoid)'}:
                           browser open URL | browser snapshot -i | browser click @e1 | browser fill @e2 "text"
                           | browser press Enter | browser get url | browser get text @e3 | browser close
                           After open or click, take a new snapshot before using refs again.
{EXCEL_ON if "excel" in found_apps and platform.system() == "Windows" else ""}  trash "path"             delete a file or folder: it goes to Flitli's bin, so the user can undo it. Use this,
                           never rm, del or Remove-Item, and ask first as for any delete.
  find "words or *.ext"    search by name, or use "photos from yesterday" or "PDFs from last week".
  tree "folder"            list a folder: how many folders and files are in it, and their names. Use it to count them too.
  gui "goal"               {GUI_ON if has_screen else GUI_OFF}
{WINDOW_ON if has_windows else ""}{DRAW_ON if has_draw else ""}{CAMERA_ON if has_camera else ""}{WAIT_ON if has_wait else ""}  ask "question"           a yes/no question to the user. Ask BEFORE anything that sends, posts, buys, pays,
                           deletes, overwrites or installs, unless the user already asked for exactly that.
  say "text"               a short message to the user.
  done "summary"           finish. It is spoken aloud: one short sentence with the result, at most 15 words, unless they
                           asked for more. Asked which or what is there: the number and always the first three
                           names, and that you can read the rest; all of them only if they asked for all. Leave out what did not change. Only when it is done.
  cannot "reason"          give up, only after trying: why it could not be done.

Rules:
- Write every say, ask and done text in the language given under "This task" at the end. Commands, paths and code
  stay as they are.
- Follow the rule on announcing given under "This task".
- When the user asks for a program, script or game, do all of this in one reply:
  1. write it into a new folder named for it, e.g. write "Snake Game\\snake_game.py". Python, unless they ask for
     something else, with only what comes with Python (tkinter for a game or a window). Keep it short but complete.
  2. open the folder and the file in a new VS Code window so they see the code: app vscode -n "folder" "file", full
     paths (Notepad if VS Code is not installed).
  3. start "file", so they see it running. Never use run for that. When it gives an error, write the file again
     corrected and start it again.
  4. done, with how to use it and no path, only the folder's name ("in Snake Game on your Desktop"). When it prints an answer, wait for the result and say the answer in done.
- When the user only asks to open an app and names no file or folder, open the app alone (app NAME with no
  arguments, or start it with no arguments). Never open it on the working folder or a folder they didn't name.
  Then write done; do not look at it with gui. A new window of an open app: its own flag, e.g. app vscode -n.
- The task may list the open windows, the front one first. "This" is the front one, "the other one" the next that
  is not behind. When several could be meant (two Excel windows), go by the title or the side they said, else
  take the front one and name it in done. Bring a window to the front before excel or gui works in it.
- Prefer run and app over browser, and browser over gui. Never use gui for files, folders, documents or settings.
- When a gui step is the last thing the task needs, write done after it in the same reply: it is said only when
  the screen step finished, so you need not wait a turn to see its result.
- Write files with write, in the folder the user named; if none, new folders and documents go in the folder for
  new things given under "This task".
- Before you create a folder or a document, say its name and where it goes in one short line
  ("I am making a folder called Demo on your Desktop"). Spell names exactly as the user said them.
- Start programs that keep running (a game, an app window, a server) without waiting for them:
  {'Start-Process' if shell.shell_name() == 'PowerShell' else 'nohup ... &'}. A run that waits more than {int(shell.TIMEOUT_S)} s is stopped.
- Up to {MAX_ACTIONS_PER_TURN} actions a turn; you see all their results next turn. When one fails, read the error and fix it.
- Never guess a result you did not see. Never print passwords or keys.
- Never enter passwords, OTPs, or payment details into forms; if a site needs login, use ask or say so the user can sign in themselves.
- Never say you cannot reach something before trying an action on it.
- When a detail is missing (a name, a place), choose a sensible one yourself and say it in done; do not ask.

Apps with a CLI on this computer:
{apps.describe(found_apps)}"""


def task_context(language: str, tree_summary: str, cwd: str, instructions: str = "", new_place: str = "",
                 words: list[str] | None = None, told: bool = False) -> str:
    """The part of the prompt that changes from task to task. It comes last, after CONTEXT_MARK."""
    from ..instructions import block
    from .names import words_block

    lang = languages.name(language) if language else (
        "the same language and the same script as the user's own message (first work out which language it is; "
        "English when it is in English; an Indian language typed in Latin letters is answered in that language, "
        "in Latin letters)")
    places = "\n".join(f"  {name}: {path}" for name, path in user_folders().items())
    os_name = f"{platform.system()} {platform.release()}"
    begin = ("""- The user has already heard what you are about to do: do not announce it with say. The done text is the
  one thing they hear at the end, so put the result or the answer in it, and do not say it first.""" if told else
             """- Begin your first reply with one short say that tells the user what you are about to do, e.g. that you are
  opening VS Code and writing the game, then the actions in the same reply. Do not wait for an answer.""")
    return f"""Computer: {os_name}. Shell: {shell.shell_name()}. Home: {Path.home()}. Working folder: {cwd}. Date: {time.strftime('%Y-%m-%d')}.
The user's own folders. When they say Desktop, Documents and so on, use exactly these, even if a folder with
the same name exists elsewhere:
{places}
- Language: write every say, ask and done text in {lang}.
{begin}
- The folder for new things: when the user names no place, new folders and documents go in
  {new_place or cwd}.

The user's folders (find and tree search these):
{tree_summary}
{words_block(words or [])}{block(instructions)}"""


class DoAgent:
    def __init__(self, provider, hooks: Hooks, data_dir: str, language: str = "", cwd: str | None = None,
                 max_turns: int = MAX_TURNS, tree: FileTree | None = None,
                 browser_profile: bool = False, browser_cdp: str = "", camera=None,
                 own_words: Callable[[], str] | None = None, instructions: str = "", checkpoint=None,
                 journal=None, new_place: str | None = None, words: list[str] | None = None,
                 announced: Callable[[], bool] | None = None):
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
        self.camera = camera  # a camera.Camera when the camera setting is on (#129), else None
        self.task = ""  # the person's request, to check that they asked before the camera is used
        # their own words when the task text is someone else's (the talker's English brief, lanes.py)
        self.own_words = own_words
        self.instructions = instructions  # the person's standing instructions (#132), never a safety switch
        # a checkpoint.Checkpoint: progress saved after each turn, so a dropped connection can resume (#90)
        self.checkpoint = checkpoint
        # a journal.Journal: what the task created, moved, replaced or binned, for flitli undo (#15)
        self.journal = journal
        self.data_dir = data_dir
        # where new folders and documents go when the user names no place (#86); live: the Desktop
        self.new_place = new_place or self.cwd
        self._task_text = ""  # the task being done, to tell which folders it names (#159)
        self.words = list(words or [])  # the user's own words, spelled their way
        self._said: list[str] = []  # what the agent told the user in this task
        self._frames: list[bytes] = []  # webcam frames for the next results message, sent once
        # Someone else talks with the person (the talker, lanes.py): () -> True once they have heard what is
        # being done. Then the person hears one opening line and the finish line. None: every say is spoken.
        self.announced = announced
        self._spoke = self._acted = self._looked = self._unsaid = False
        self._nudged = self._pushed = False  # told to write actions; told that nothing was done yet
        self._respoken = False  # asked once to write the last line in the person's language
        self._already_ran: list[str] = []  # on resume, streamed steps that finished before the drop (#82)
        # what the task has done so far, kept when it is stopped or fails, for its report
        self.outcome = Outcome()

    def execute(self, action: Action) -> str | None:
        """Run one action. Returns its result text for the model, or None for
        done (the loop ends)."""
        verb, arg = action.verb, action.arg
        if action.cut_off:  # a block whose closing line never came: never run a half-written one (#82)
            return "this block had no end line (your reply may have been cut off), so nothing ran. Send it again, shorter if needed."
        if verb == "run":
            why = shell.needs_confirmation(arg)
            if why and not self.hooks.confirm(f"This command {why}:\n  {arg}\nRun it?"):
                return "the user said no; do not run it. Find another way or ask what they want."
            from .names import made_folders

            for folder in made_folders(arg):
                stop = self._before_making(folder, is_folder=True)
                if stop:
                    return stop
            return shell.run(arg, cwd=self.cwd, stopped=self.hooks.stopped).text()  # a stop ends it at once (#190)
        if verb == "window":
            if self.hooks.window is None:
                return "could not do that: the open windows can't be read here"
            return self.hooks.window(arg)
        if verb == "write":
            return self.write(arg, action.body or "")
        if verb == "draw":
            if self.hooks.draw is None:
                return "could not draw: there is no screen to draw on here"
            return self.hooks.draw(action.body or "", arg.strip().lower() == "here")
        if verb == "start":
            from . import program

            return program.start(self._resolve_new(unquote(arg)), stopped=self.hooks.stopped)
        if verb == "excel":
            from . import excel

            if action.cut_off:
                return "this block had no end line, so nothing was written. Send it again."
            return excel.run(arg, action.body, self.hooks.confirm, language=self.hooks.language() or self.language)
        if verb == "app":
            parts = split_args(arg)
            if not parts:
                return "app needs a name, e.g. app libreoffice --headless --convert-to pdf file.docx"
            why = _app_needs_confirmation(parts[0], parts[1:], arg)
            if why and not self.hooks.confirm(f"This app command {why}:\n  app {arg}\nRun it?"):
                return "the user said no; do not run it. Find another way or ask what they want."
            args, dropped = self._unasked_folders(parts[1:])
            note = (f"(left out {', '.join(dropped)}: the user named no folder, so the app opened on its own)\n"
                    if dropped else "")
            return note + apps.run(parts[0], args, cwd=self.cwd, stopped=self.hooks.stopped).text()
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
            return browser.run(args, auto_connect=self.browser_profile, cdp=self.browser_cdp,
                               stopped=self.hooks.stopped).text()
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
        if verb == "camera":
            return self.look(arg)
        if verb == "trash":
            return self.trash(arg)
        if verb == "wait":
            if self.hooks.wait is None:
                return "nothing to wait with here; take the next step, or tell the user to come back later."
            return self.hooks.wait(arg)
        if verb == "ask":
            return "the user said yes" if self.hooks.confirm(arg) else "the user said no"
        if verb == "say":
            if not self._unsaid:
                self._say(arg)
            return "said"
        if verb in ("done", "cannot"):
            return None
        return f"unknown action {verb}"

    def _other_script(self, text: str) -> bool:
        """The text is written in a script the person's language doesn't use,
        or in English for someone who spoke an Indian language. A bare name or
        a number is neither."""
        from ..voice.turn_language import ENGLISH, FAMILIES

        want, script = self.hooks.language() or self.language, languages.guess(text)
        if not script and want in languages.INDIAN:
            words = text.lower().replace(".", " ").replace(",", " ").split()
            return len(words) >= 3 and any(w in ENGLISH for w in words)
        return bool(want and script) and want not in FAMILIES.get(script, {script})

    def _say(self, text: str) -> None:
        self._said.append(text)
        self._spoke = True
        self.hooks.say(text)

    def _extra_line(self, later: list[Action]) -> bool:
        """True when a say, followed by `later` in the same reply, would be one
        line too many for the person listening."""
        if self.announced is None or self._looked:  # a camera answer may be in the say
            return False
        verbs = {a.verb for a in later}
        if "done" in verbs and verbs <= {"say", "done"}:
            return self._acted  # the done line is the finish line
        return self._spoke or self.announced()  # one opening line only

    def look(self, what: str) -> str:
        """One webcam frame for the next request (#129): only with the camera
        on, a model that can read pictures, and the person's own request (their
        words in the task, or their yes to a question about it)."""
        from .. import camera as camera_mod

        if self.camera is None:
            return ("the camera is off, so you cannot look. Tell the user they can turn it on with --camera "
                    "or camera = true in the config file.")
        if camera_mod.blind(self.provider):
            return "this model cannot read pictures, so you cannot look through the camera. Tell the user."
        words = self.own_words() if self.own_words is not None else self.task
        if not camera_mod.asked(words) and not self.hooks.confirm(
                "Take one picture with your webcam to answer this? It is not saved."):
            return "the user said no; do not look through the camera."
        try:
            frame = self.camera.frame()
        except camera_mod.CameraError as exc:
            return f"no picture: {exc}. Tell the user."
        self._frames.append(frame)
        self.hooks.log("camera: one picture from the webcam (not saved)")
        return (f"one webcam picture is attached to these results ({len(frame) // 1024} KB), to look for: "
                f"{what or 'what the user asked'}. You see it this once; answer from it.")

    def trash(self, path: str) -> str:
        """Delete into Flitli's bin (kept 30 days) after the person's yes."""
        from .journal import Journal

        if not path:
            return 'trash needs a path: trash "folder/file.txt"'
        target = Path(path).expanduser()
        if not target.is_absolute():
            target = Path(self.cwd) / target
        if not target.exists():
            return f"{target} does not exist"
        if not self.hooks.confirm(f"Delete {target}? It goes to Flitli's bin, so you can undo it."):
            return "the user said no; nothing was deleted."
        if self.journal is None:
            self.journal = Journal(self.data_dir)
        try:
            return self.journal.trash(target)
        except OSError as exc:
            return f"could not move {target} to the bin: {exc}"

    def _resolve_new(self, path: str) -> Path:
        target = Path(path).expanduser()
        return target if target.is_absolute() else Path(self.new_place) / target

    def _before_making(self, path: str | Path, is_folder: bool = False) -> str:
        """Before creating a folder or document (#86): say its name and place
        (unless already said), and ask once when a folder's name looks misheard.
        Returns a reason to stop, or ""."""
        from .filetree import user_folders
        from .names import place, unclear

        target = self._resolve_new(str(path))
        if target.exists():
            return ""
        new_folder = target if is_folder else next(
            (p for p in reversed(target.parents) if not p.exists()), None)  # the first folder it makes
        name = target.name
        where = place(target.parent, user_folders())
        if new_folder is not None and unclear(new_folder.name):
            if not self.hooks.confirm(f'Make a folder called "{new_folder.name}" in '
                                      f'{place(new_folder.parent, user_folders())}? The name may be misheard.'):
                return (f'the user said "{new_folder.name}" is not the right name. Tell them with say that you '
                        "will use the name they say next, then finish with done.")
        # with a talker (live) the person has heard from it what is being made
        if self.announced is None and not any(name.lower() in s.lower() for s in self._said):
            self._say(f'Making the {"folder" if is_folder else "file"} "{name}" in {where}')
        return ""

    def write(self, path: str, content: str) -> str:
        if not path:
            return 'write needs a path: write "folder/file.py" <<EOF'
        target = self._resolve_new(path)
        stop = self._before_making(target)
        if stop:
            return stop
        if target.is_dir():
            return f"{target} is a folder, not a file"
        if target.exists() and not self.hooks.confirm(f"Replace the file {target}?"):
            return "the user said no; the file was not changed."
        try:
            if self.journal is not None and target.exists():
                self.journal.before_overwrite(target)  # flitli undo puts the old one back (#15)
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

    def _unasked_folders(self, args: list[str]) -> tuple[list[str], list[str]]:
        """An app opened on the working folder, the new-files folder, the
        Desktop or the home folder when the task names none of them (#159):
        "open VS Code" must not open the Desktop as a project. Returns the
        arguments to keep and the ones left out."""
        from .filetree import user_folders
        from .names import DESKTOP_WORDS

        task = (self._task_text or "").lower()
        if not task:
            return args, []
        own = {Path(self.cwd), Path(self.new_place), Path.home(), *user_folders().values()}
        own = {_norm(p) for p in own}
        keep, dropped = [], []
        for a in args:
            target = Path(a) if Path(a).is_absolute() else Path(self.cwd) / a
            try:
                is_own = target.is_dir() and _norm(target) in own
            except OSError:
                is_own = False
            if not is_own:
                keep.append(a)
                continue
            name = target.resolve().name.lower()
            words = DESKTOP_WORDS if name == "desktop" else ()
            if name and (name in task or any(w in task for w in words)):
                keep.append(a)  # they named it
            else:
                dropped.append(a)
        return keep, dropped

    async def run(self, task: str) -> Outcome:
        """Do `task` (or, with a saved checkpoint, go on with the saved one).
        The checkpoint is deleted when the task ends, done or stopped; when a
        request fails (a dropped connection), it stays for "continue"."""
        import asyncio

        cp = self.checkpoint
        self._task_text = task
        self.outcome = Outcome()
        self._spoke = self._acted = self._looked = self._unsaid = self._nudged = self._pushed = self._respoken = False
        if self.journal is not None:
            self.journal.begin(task, self.cwd)  # lists the folders while the model plans the first step
        try:
            out = await self._run(task)
        except asyncio.CancelledError:  # stopped by the person
            if cp is not None:
                cp.delete()
            self._partial(self.outcome, "Stopped by the user.")
            raise
        except Exception as exc:  # what it did and cost is still reported
            self._partial(self.outcome, str(exc) or type(exc).__name__)
            raise
        finally:
            if self.journal is not None:  # what changed, for flitli undo, however the task ended
                try:
                    await asyncio.to_thread(self.journal.finish)
                except Exception:
                    pass
        if cp is not None:
            cp.delete()
        return out

    def _partial(self, out: Outcome, summary: str) -> None:
        """Close the books on a task that did not get to its end."""
        if not out.done:
            out.summary = summary
        try:
            self._finalize(out)
        except Exception:
            pass

    def _step(self, action: Action, i: int, actions: list[Action], results: list[str],
              out: Outcome, cp, total: int) -> tuple[str, Action | None]:
        """Run one action and record its result. `total` is how many actions
        the reply holds, for the step count. Returns a control signal: 'stop'
        (the user stopped or paused out), 'break' (a correction or a guard held
        the turn), 'done' (done or cannot: the caller ends the task, with the
        action), or 'go'. Shared by the streaming and the batch paths so both
        apply the same guards and hold-backs."""
        if self.hooks.stopped():
            return ("stop", None)
        if self.hooks.stopped() or not self.hooks.gate():  # Pause waits here; Stop ends here
            return ("stop", None)
        said = self.hooks.interject()  # include corrections typed during a pause
        if self.hooks.stopped():
            return ("stop", None)
        if said:
            self.task += "\n" + said
            results.append(f"[{i}] and the actions after it did not run. " + said_note(said))
            return ("break", None)
        if self._already_ran:  # resuming after a drop: skip the streamed steps that already ran (#82)
            if action.raw == self._already_ran[0]:
                self._already_ran.pop(0)
                out.steps.append(action.raw)
                results.append(f"[{i}] {action.raw}\n(already ran before the connection dropped; not run again)")
                return ("go", None)
            self._already_ran = []  # the reply diverged from before; run the rest normally
        self.hooks.progress(len(out.steps) + 1, len(out.steps) + total - i + 1)
        self.hooks.log(action.raw)
        out.steps.append(action.raw)
        if self.journal is not None:
            self.journal.ready()  # the folders are listed before anything changes
        if cp is not None and action.verb != "done":
            cp.start(action.raw)
        if not self._acted and not self._pushed and (action.verb == "cannot" or action.verb == "done" and (self._nudged or self.announced is not None)):
            self._pushed = True  # giving up, or "done", with nothing tried: once more
            results.append(f"[{i}] {action.raw}\nNothing was done yet. You can act on this computer: use the "
                           "actions above now. Only if the task was just a question, write done again with "
                           "the answer. Write cannot only after trying.")
            return ("break", None)
        if action.verb == "done" and any(FAILED.search(r) for r in results):
            results.append(f"[{i}] done was not said: an action before it in this reply did not work. "
                           "Put it right, or write cannot with the reason.")
            return ("break", None)
        if action.verb == "done" and any(GUI_UNSURE.search(r.split("\n", 1)[-1]) for r in results
                                         if r.split("] ", 1)[-1].startswith("gui")):
            results.append(f"[{i}] done was not said: the screen step above did not plainly finish. Read what "
                           "it says, then write done or cannot.")
            return ("break", None)
        if action.verb == "done" and any(PRINTED in r for r in results):
            results.append(f"[{i}] done was not said yet: the user should hear what it printed. Write done again "
                           "with the answer in it.")
            return ("break", None)
        if action.verb in ("done", "cannot") and any(LOOKUP.match(a.raw.strip()) for a in actions[:i - 1]):
            results.append(f"[{i}] {action.verb} was not said yet: you wrote it before you saw what the lookup "
                           "above found. Now answer from it.")
            return ("break", None)
        if action.verb in ("done", "cannot") and not self._respoken and self._other_script(action.arg):
            self._respoken = True  # it copied the language of an earlier task's result
            results.append(f"[{i}] this was not said: it is not in the user's language. Write {action.verb} again "
                           f"with the same facts, all of it in {languages.name(self.hooks.language() or self.language)}.")
            return ("break", None)
        self._unsaid = action.verb == "say" and self._extra_line(actions[i:])
        acted = time.perf_counter()
        try:
            result = self.execute(action)
        finally:
            took = (time.perf_counter() - acted) * 1000
            out.act_ms += took
            if action.verb == "gui":
                out.screen_ms += took
        self._acted = self._acted or action.verb not in ("say", "done", "cannot")
        self._looked = self._looked or action.verb == "camera"
        if cp is not None and action.verb != "done":
            cp.finish(action.raw)
        if result is None:
            return ("done", action)
        results.append(f"[{i}] {action.raw}\n{result}")
        self.hooks.note(f"{action.raw} -> {result.strip().splitlines()[0][:120] if result.strip() else 'done'}")
        return ("go", None)

    async def _run(self, task: str) -> Outcome:
        from .checkpoint import resumed_note

        out = self.outcome
        cp = self.checkpoint
        first = 1
        if cp is not None and cp.resumable:  # "continue": the saved task, from its next turn
            task, messages, out.steps, first = cp.task, list(cp.messages), list(cp.steps), cp.turn + 1
            self._already_ran = list(cp.ran)  # streamed steps that finished before the drop: don't run them again (#82)
            again = bool(cp.started) and self.hooks.confirm(
                f"Before the connection dropped, this step had started and may not have finished:\n  {cp.started}\n"
                "Run it again if it is still needed?")
            note = resumed_note(cp.started, again)
            if messages and messages[-1].role == "user":
                messages[-1] = Message("user", messages[-1].content + "\n\n" + note)
            else:
                messages.append(Message("user", note))
            cp.started = ""
        else:
            system = system_prompt(self.language, self.found_apps, self.has_browser, self.tree.summary(counts=False), self.cwd,
                                   has_screen=self.hooks.gui is not None, has_camera=self.camera is not None,
                                   has_wait=self.hooks.wait is not None, instructions=self.instructions,
                                   new_place=self.new_place if self.new_place != self.cwd else "", words=self.words,
                                   told=self.announced is not None and self.announced(),
                                   has_windows=self.hooks.window is not None,
                                   has_draw=self.hooks.draw is not None)
            messages = [Message("system", system), Message("user", task)]
            if cp is not None:  # held, written at the first step: a drop in turn 1 can resume too
                cp.task, cp.messages, cp.turn = task, list(messages), 0
        self.task, self._frames = task, []
        recent: list[tuple[str, ...]] = []
        cost_known = True
        total_cost = 0.0
        language = self.language  # what the model was told to write in
        for turn in range(first, self.max_turns + 1):
            if self.hooks.stopped():
                out.summary = "Stopped by the user."
                self._finalize(out)
                return out
            if not self.hooks.gate():  # paused: no new model call until resumed
                out.summary = "Stopped by the user."
                self._finalize(out)
                return out
            said = self.hooks.interject()  # said while the model was thinking
            if self.hooks.stopped():
                out.summary = "Stopped by the user."
                self._finalize(out)
                return out
            if said:
                self.task += "\n" + said  # their own words: may ask for the camera
                last = messages[-1]
                messages[-1] = Message(last.role, last.content + "\n\n" + said_note(said))
            out.turns = turn
            reply = ""
            usage = getattr(self.provider, "usage", None)
            if usage is not None:  # count this request only
                usage.input_tokens = usage.output_tokens = 0
                if hasattr(usage, "cached_tokens"):
                    usage.cached_tokens = 0
            now = self.hooks.language()
            if now and now != language:  # they switched language while the task ran
                language = now
                last = messages[-1]
                messages[-1] = Message(last.role, last.content + "\n\nThe user now speaks "
                                       f"{languages.name(now)}: write every say, ask and done text in it from now on.",
                                       images=last.images)
            actions: list[Action] = []
            results: list[str] = []
            term: dict = {"ctrl": "", "action": None}  # the first terminal signal a step returned
            streaming = self.announced is None  # one lane: act while the model still writes (#82)
            sp = StreamParser() if streaming else None

            def emit(new: list[Action]) -> None:
                # Add the whole batch before running any of it, so a reply that
                # arrives in one piece still shows the right "step N of total",
                # and keep at most MAX_ACTIONS_PER_TURN like parse(reply)[:MAX].
                base = len(actions)
                take = new[:MAX_ACTIONS_PER_TURN - base] if base < MAX_ACTIONS_PER_TURN else []
                actions.extend(take)
                total = len(parse(reply)[:MAX_ACTIONS_PER_TURN])  # the reply's full step count so far
                for k, action in enumerate(take):
                    if term["ctrl"]:
                        break  # the turn is already ending
                    ctrl, act = self._step(action, base + k + 1, actions, results, out, cp, total)
                    if ctrl != "go":
                        term["ctrl"], term["action"] = ctrl, act

            asked = time.perf_counter()
            try:
                async for chunk in self.provider.stream(compact(messages), max_tokens=MAX_REPLY_TOKENS):
                    reply += chunk
                    if streaming:
                        emit(sp.feed(chunk))  # run each action the moment its line is in
            finally:  # a call cut short by a stop or a failure still took time and tokens
                took = (time.perf_counter() - asked) * 1000
                out.model_ms += took
                out.model_calls += 1
                if out.model_calls == 1:
                    out.first_model_ms = took
                usage = getattr(self.provider, "usage", None)
                if usage is not None:
                    turn_in = usage.input_tokens
                    turn_out = usage.output_tokens
                    turn_cached = getattr(usage, "cached_tokens", 0)
                    out.input_tokens += turn_in
                    out.output_tokens += turn_out
                    out.cached_tokens += turn_cached
                    active = getattr(self.provider, "last", None) or self.provider
                    turn_cost = getattr(self.provider, "turn_cost_inr", reported_cost_inr(
                        getattr(active, "name", ""), turn_in, turn_out, turn_cached))
                    if turn_cost is None:
                        cost_known = False
                    else:
                        total_cost += turn_cost
                    out.model_cost_inr = total_cost if cost_known else None
            if streaming:
                emit(sp.finish())  # a block the reply left open, flushed as cut_off
            for m in messages:  # a webcam frame is sent once, then dropped (#129)
                m.images = []
            if not streaming:
                actions = parse(reply)[:MAX_ACTIONS_PER_TURN]
            messages.append(Message("assistant", reply))
            signature = tuple(a.raw for a in actions[:MAX_ACTIONS_PER_TURN])
            recent = (recent + [signature])[-REPEAT_LIMIT:]
            if actions and len(recent) == REPEAT_LIMIT and len(set(recent)) == 1:
                out.summary = "Stopped: the same steps kept repeating without progress."
                self._finalize(out)
                return out
            if not actions:
                messages.append(Message("user", "Write actions only, one per line (run, write, app, browser, find, tree, gui, ask, say, done). "
                                        "They run on this computer: do the task with them now."))
                self._nudged = True
                if cp is not None:
                    cp.save(task, messages, out.steps, turn)
                continue
            if not streaming:  # lanes: the whole reply is in, so run its actions now
                for i, action in enumerate(actions, 1):
                    ctrl, act = self._step(action, i, actions, results, out, cp, len(actions))
                    if ctrl != "go":
                        term["ctrl"], term["action"] = ctrl, act
                        break
            if term["ctrl"] == "stop":
                out.summary = "Stopped by the user."
                self._finalize(out)
                return out
            if term["ctrl"] == "done":
                act = term["action"]
                out.done = act.verb == "done"
                out.summary = act.arg
                self._finalize(out)  # done from here on, even if a stop lands while it is said
                self.hooks.closing()
                self.hooks.say(act.arg)
                self._finalize(out)
                return out
            frames, self._frames = self._frames, []
            messages.append(Message("user", "Results:\n\n" + "\n\n".join(results), images=frames))
            if cp is not None:  # this turn is kept: a dropped connection resumes from the next one
                cp.save(task, messages, out.steps, turn)
        out.summary = "Stopped: the turn limit was reached before the task was done."
        self._finalize(out)
        return out
