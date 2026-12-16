"""`opendive do`: a CLI-first agent loop.

The model writes one action per line. Each line runs, and its result goes
back to the model next turn, until it writes `done`. Actions, cheapest first:

    run "command"            a shell command (PowerShell on Windows, sh elsewhere)
    app NAME ARGS...         an app's own CLI (LibreOffice, Godot, Blender, ...)
    browser ARGS...          agent-browser: open URL, snapshot -i, click @e1, fill @e2 "x", get url
    find "words or *.glob"   search the local file-tree index
    tree "folder"            list a folder from the index
    gui "goal"               last resort: a step only the screen can do (screen agent: roadmap)
    ask "question"           ask the user yes/no before anything irreversible
    say "text"               tell the user something, in their language
    done "summary"           finish, with a short summary in the user's language
"""

from __future__ import annotations

import platform
import shlex
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .. import languages
from ..llm.base import Message
from . import apps, browser, shell
from .filetree import FileTree

VERBS = ("run", "app", "browser", "find", "tree", "gui", "ask", "say", "done")
MAX_TURNS = 15
MAX_ACTIONS_PER_TURN = 8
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
    for raw in text.splitlines():
        line = raw.strip().lstrip("-*0123456789.) ").strip("`").strip()
        if not line:
            continue
        verb, _, rest = line.partition(" ")
        verb = verb.lower().rstrip(":")
        if verb not in VERBS:
            continue
        rest = rest.strip()
        if rest.startswith(":"):
            rest = rest[1:].strip()
        arg = rest if verb in ("app", "browser") else unquote(rest)
        actions.append(Action(verb, arg, line))
    return actions


def split_args(rest: str) -> list[str]:
    try:
        return shlex.split(rest, posix=True)
    except ValueError:
        return rest.split()


@dataclass
class Hooks:
    confirm: Callable[[str], bool]  # question -> the user's yes
    say: Callable[[str], None]  # text for the user (printed and maybe spoken)
    log: Callable[[str], None] = lambda s: None  # step-by-step trace
    gui: Callable[[str], str] | None = None  # goal -> result text


@dataclass
class Outcome:
    done: bool = False
    summary: str = ""
    turns: int = 0
    steps: list[str] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0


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


def system_prompt(language: str, found_apps: dict[str, str], has_browser: bool, tree_summary: str, cwd: str) -> str:
    lang = languages.name(language) if language else "the language the user writes in"
    os_name = f"{platform.system()} {platform.release()}"
    return f"""You are Opendive, an agent that does tasks on the user's computer for people who are not technical.
They only see the result. Do the task with as few steps as possible.

Computer: {os_name}. Shell: {shell.shell_name()}. Home: {Path.home()}. Working folder: {cwd}. Date: {time.strftime('%Y-%m-%d')}.

Write actions, one per line, and nothing else. Use the first one that can do the job:
  run "command"            one {shell.shell_name()} command. Its output comes back to you.
  app NAME ARGS...         an installed app's own command line (list below).
  browser ARGS...          the web browser through agent-browser{'' if has_browser else ' (NOT installed: avoid)'}:
                           browser open URL | browser snapshot -i | browser click @e1 | browser fill @e2 "text"
                           | browser press Enter | browser get url | browser get text @e3 | browser close
                           After open or click, take a new snapshot before using refs again.
  find "words or *.ext"    search the user's folders (index below) by name.
  tree "folder"            list a folder from the index.
  gui "goal"               only when nothing above can do it (an app with no CLI, content only visible on screen).
                           Say what you need done on screen; if no screen agent is available, tell the user.
  ask "question"           a yes/no question to the user. Ask BEFORE anything that sends, posts, buys, pays,
                           deletes, overwrites or installs, unless the user already asked for exactly that.
  say "text"               a short message to the user.
  done "summary"           finish. One or two plain sentences: what you did and where the result is.

Rules:
- Write every say, ask and done text in {lang}. Commands, paths and code stay as they are.
- Prefer run and app over browser, and browser over gui. Never use gui for files, folders, documents or settings.
- Write files with run (for example Set-Content or a here-string on Windows, cat <<'EOF' elsewhere) in the folder the user named;
  if none, use Desktop or Documents.
- Up to {MAX_ACTIONS_PER_TURN} actions a turn; you see all their results next turn. When one fails, read the error and fix it.
- Never guess a result you did not see. Never print passwords or keys.
- When the task is done, write done. When it cannot be done, write done and say why.

Apps with a CLI on this computer:
{apps.describe(found_apps)}

The user's folders (find and tree search these):
{tree_summary}
"""


class DoAgent:
    def __init__(self, provider, hooks: Hooks, data_dir: str, language: str = "", cwd: str | None = None,
                 max_turns: int = MAX_TURNS, tree: FileTree | None = None):
        self.provider = provider
        self.hooks = hooks
        self.language = language
        self.cwd = cwd or str(Path.home())
        self.max_turns = max_turns
        self.tree = tree or FileTree(data_dir)
        self.found_apps = apps.installed()
        self.has_browser = browser.available()

    def execute(self, action: Action) -> str | None:
        """Run one action. Returns its result text for the model, or None for
        done (the loop ends)."""
        verb, arg = action.verb, action.arg
        if verb == "run":
            why = shell.needs_confirmation(arg)
            if why and not self.hooks.confirm(f"This command {why}:\n  {arg}\nRun it?"):
                return "the user said no; do not run it. Find another way or ask what they want."
            return shell.run(arg, cwd=self.cwd).text()
        if verb == "app":
            parts = split_args(arg)
            if not parts:
                return "app needs a name, e.g. app libreoffice --headless --convert-to pdf file.docx"
            return apps.run(parts[0], parts[1:], cwd=self.cwd).text()
        if verb == "browser":
            args = split_args(arg)
            if args and args[0] == "eval" and not self.hooks.confirm(f"Run this script in the web page?\n  {arg}"):
                return "the user said no."
            return browser.run(args).text()
        if verb == "find":
            hits = self.tree.search(arg)
            return "\n".join(hits) if hits else f"nothing named like {arg!r} in the index"
        if verb == "tree":
            return self.tree.listing(arg or str(Path.home()))
        if verb == "gui":
            if self.hooks.gui is None:
                return "the screen agent is not available yet; find a CLI or browser way, or tell the user what to click."
            return self.hooks.gui(arg)
        if verb == "ask":
            return "the user said yes" if self.hooks.confirm(arg) else "the user said no"
        if verb == "say":
            self.hooks.say(arg)
            return "said"
        if verb == "done":
            return None
        return f"unknown action {verb}"

    async def run(self, task: str) -> Outcome:
        out = Outcome()
        system = system_prompt(self.language, self.found_apps, self.has_browser, self.tree.summary(), self.cwd)
        messages = [Message("system", system), Message("user", task)]
        recent: list[tuple[str, ...]] = []
        for turn in range(1, self.max_turns + 1):
            out.turns = turn
            reply = ""
            usage = getattr(self.provider, "usage", None)
            if usage is not None:  # count this request only
                usage.input_tokens = usage.output_tokens = 0
            async for chunk in self.provider.stream(compact(messages), max_tokens=1500):
                reply += chunk
            if usage is not None:
                out.input_tokens += usage.input_tokens
                out.output_tokens += usage.output_tokens
            actions = parse(reply)[:MAX_ACTIONS_PER_TURN]
            messages.append(Message("assistant", reply))
            signature = tuple(a.raw for a in actions)
            recent = (recent + [signature])[-REPEAT_LIMIT:]
            if actions and len(recent) == REPEAT_LIMIT and len(set(recent)) == 1:
                out.summary = "Stopped: the same steps kept repeating without progress."
                return out
            if not actions:
                messages.append(Message("user", "Write actions only, one per line (run, app, browser, find, tree, gui, ask, say, done)."))
                continue
            results: list[str] = []
            for i, action in enumerate(actions, 1):
                self.hooks.log(action.raw)
                out.steps.append(action.raw)
                result = self.execute(action)
                if result is None:
                    out.done = True
                    out.summary = action.arg
                    self.hooks.say(action.arg)
                    return out
                results.append(f"[{i}] {action.raw}\n{result}")
            messages.append(Message("user", "Results:\n\n" + "\n\n".join(results)))
        out.summary = "Stopped: the turn limit was reached before the task was done."
        return out

