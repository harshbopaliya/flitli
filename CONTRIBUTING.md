# Contributing

Thanks for helping build Flitli. This page says how to pick work, how to send it, and the rules that keep Flitli safe to run on people's computers.

## How to contribute, step by step

### 1. Pick an issue

Browse the [open issues](https://github.com/harshbopaliya/flitli/issues). New here? Start with one labeled [`good first issue`](https://github.com/harshbopaliya/flitli/issues?q=is%3Aopen+label%3A%22good+first+issue%22).

- **Check that nobody has it.** If someone already commented "I'm picking this" in the last 7 days, or the issue has an assignee, pick another one.
- **Claim it** with a comment on the issue, so two people do not build the same thing:

  > I'm picking this. My plan: (one or two lines on how you will do it). I expect a PR by (date).

- The maintainer assigns the issue to you. If there is no PR or update from you within **7 days**, the issue becomes free again; a short "still working on it" comment keeps it yours.
- **One issue at a time.** Finish or drop your current issue before claiming the next.
- **Have an idea that has no issue?** Open an issue first and wait for a 👍 from the maintainer before writing code. Typo and small doc fixes can go straight to a PR.

### 2. Fork and create a feature branch

Never work on `main`. Fork the repo on GitHub, then:

```bash
git clone https://github.com/<your-username>/flitli.git
cd flitli
git remote add upstream https://github.com/harshbopaliya/flitli.git
git fetch upstream
git switch -c feat/12-indian-number-format upstream/main
```

Branch names are `<type>/<issue number>-<short-description>`, in lowercase with hyphens:

| Type | For | Example |
|---|---|---|
| `feat/` | a new feature | `feat/4-vertex-ai-provider` |
| `fix/` | a bug fix | `fix/31-sarvam-timeout` |
| `docs/` | documentation only | `docs/40-hindi-readme` |
| `test/` | tests only | `test/22-task-benchmark` |
| `refactor/` | code changes with no new behaviour | `refactor/50-split-agent-loop` |
| `chore/` | tooling, CI, dependencies | `chore/6-github-actions` |

### Keep pulling from `main`

`main` moves while you work. Pull its latest changes into your branch:

- **when you start** a new branch (always branch from the latest `upstream/main`),
- **at least once a day** while you work on it,
- **right before you open or update a pull request**,
- and whenever the maintainer asks, or GitHub says your branch is out of date or has conflicts.

```bash
git fetch upstream
git rebase upstream/main        # replay your commits on top of the latest main
# fix any conflicts, then: git add <files> && git rebase --continue
python -m pytest                # make sure everything still passes
git push --force-with-lease     # update your PR branch (only your own branch, never main)
```

Keep your fork's `main` in step too: on GitHub, open your fork and click **Sync fork**, or run `git switch main && git pull upstream main && git push origin main`.

A branch that is many days behind `main` is hard to review and often cannot be merged; small, frequently synced branches get merged fastest.

> **History reset on 17 December 2026.** `main` was replaced with a fresh codebase and new history. If your fork or branch was made before that date, it cannot be rebased: delete the fork (or run `git fetch upstream && git switch -c <new-branch> upstream/main`), fork again, and re-apply your change on the new code.

### 3. Make the change

- Keep the PR to **one issue**. Small PRs are reviewed faster.
- Add or update **tests** for what you changed (see [Rules](#rules): tests stay offline).
- Update the **README** or docs when users would notice the change.
- Run the tests before you push:

  ```bash
  python -m pytest tests
  ```

- **Commit messages** use [Conventional Commits](https://www.conventionalcommits.org/) and name the issue:

  ```
  feat(stt): add Indian number formats to replies (#12)
  fix(hands): stop asking twice before Remove-Item (#31)
  docs: explain Sarvam keys in Hindi (#40)
  ```

### 4. Open a pull request

```bash
git push -u origin feat/12-indian-number-format
```

Sync with `main` one last time (see [Keep pulling from `main`](#keep-pulling-from-main)), then open a pull request from your branch to `harshbopaliya/flitli:main`. The PR template asks for:

- **Title** in the same style as commits: `feat(stt): add Indian number formats to replies`.
- **`Closes #12`** in the description, so the issue closes when the PR is merged.
- **What changed and why**, in a few lines.
- **How you tested it**: the commands you ran and what you saw. For voice or language changes, name the languages you tried.
- **Screenshots or a short recording** for anything a user sees.

Open it as a **draft PR** early if you want feedback before it is finished.

### 5. Review and merge

- The maintainer reviews within a few days. Reply to every comment, push fixes to the same branch, and mark threads resolved when done.
- Do not force-push after review has started, except to rebase on `main` when asked.
- PRs are merged with **squash and merge**, so the final commit uses your PR title.
- After the merge, delete your branch and sync your fork:

  ```bash
  git switch main && git pull upstream main && git push origin main
  ```

### Be kind

Be respectful in issues, PRs and reviews. Everyone is welcome, whatever their language, experience or background. Write in English or Hindi in issues; code, comments and commit messages stay in English.

## Setup

Python 3.11 or later:

```bash
python -m venv .venv
source .venv/bin/activate           # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -e ".[dev,voice]"
python -m pytest
flitli do --provider fake "hi"    # scripted demo, no key needed
```

Before you open a PR, run `python -m pytest` and make sure every test passes. GitHub Actions runs the test suite on Linux, macOS, and Windows for every pull request.

## Rules

1. **Tests stay offline.** No network and no real commands against the user's files. Use `httpx.MockTransport` for HTTP, the `fake` model (`FLITLI_FAKE_REPLIES`) for the agent loop, and `tmp_path` for files.
2. **Ask before anything risky.** New ways to act (commands, app CLIs, browser actions) must go through the confirmation hook when they can delete, overwrite, install, send, post, buy or pay.
3. **No vendor SDKs.** Model and speech adapters call the HTTP APIs directly with `httpx`, following the provider's public documentation.
4. **Keys never touch disk or logs.** Read them from environment variables; pass provider errors through `scrub()` in `src/flitli/llm/base.py`.
5. **No telemetry,** ever.
6. **New dependencies need a reason** in the PR and an exact version pin. Fewer is better.
7. **Write your own code.** Do not copy code from other projects unless its license allows it; if it does, add it to `THIRD_PARTY_NOTICES.md` in the same PR.

## Adding a model provider

- **An OpenAI-compatible API** (most are): add one line to `VENDORS` in `src/flitli/config.py` with `kind="openai"`, its base URL and the environment variable for its key. Add the vendor to `test_vendor_urls` in `tests/test_core.py`.
- **A different API format:** add `src/flitli/llm/<name>.py` with a class based on `HTTPModel` that implements `stream(messages, max_tokens)`, register it in `ADAPTERS` in `src/flitli/llm/__init__.py`, and add a streaming test with a mock transport.

## Adding an app CLI

Add an `AppCLI` entry to `CATALOG` in `src/flitli/hands/apps.py`: the name, one line on what its command line is good for, one example, the command names on PATH and the usual install paths per OS. Add its name to `test_app_catalog_lookup` in `tests/test_hands.py`.

To add an app only on your own computer, or to share one as a single file, you don't need to change Flitli at all: put a TOML file with the same fields in `~/.flitli/apps/` (`FLITLI_APPS_DIR` changes the folder), for example `~/.flitli/apps/audacity.toml`:

```toml
name = "audacity"
what = "Audio editing: record, cut and export audio"
example = '--help'
commands = ["audacity"]
windows = ['%ProgramFiles%\Audacity\Audacity.exe']
mac = ["/Applications/Audacity.app/Contents/MacOS/Audacity"]
linux = ["/usr/bin/audacity"]
aliases = ["audio-editor"]
```

`name`, `what`, `example` and either `commands` or an install path are needed. Install paths may use `%VARIABLES%` (Windows), `$HOME` and `~`. A file with a problem is skipped with a message that names it, and a plugin can't replace a built-in app. `flitli doctor` lists your plugin apps.

## Adding a language feature

Language codes live in `src/flitli/languages.py`. Inside Flitli use ISO codes (`hi`, `ta`, `kok`); convert at the edge (`to_sarvam`, `from_sarvam`). Test with real text in the script of each language you touch.

## Style

Python 3.11+, type hints, small modules, docstrings that say why. Keep user-facing text short and plain: Flitli's users are not technical.
