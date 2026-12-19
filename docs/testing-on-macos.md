# Testing Flitli on a Mac

The macOS screen agent ([#57](https://github.com/harshbopaliya/flitli/issues/57), PR [#114](https://github.com/harshbopaliya/flitli/pull/114)) has not been tried on a real Mac yet. If you have one, these steps take about 15 minutes. Thank you!

## 1. Get the branch

You need Python 3.11 or later and git.

```
git clone https://github.com/harshbopaliya/flitli.git
cd flitli
git checkout wip/local-changes
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[screen,dev]"
```

## 2. Give the permissions

Open System Settings > Privacy & Security and turn on the app you run Flitli from (Terminal, iTerm or VS Code) under:

- **Accessibility**: to click, type and read the buttons of other apps.
- **Screen Recording**: for screenshots.

Then quit that app and open it again, because macOS only applies the change after a restart.

## 3. Run the tests

The offline tests run anywhere and must all pass:

```
python -m pytest tests
```

The live Mac tests open TextEdit, click and type for real, then close the document without saving. They take about 20 seconds. Don't touch the mouse or keyboard while they run:

```
FLITLI_MAC_LIVE=1 python -m pytest tests/test_mac_live.py -v
```

They check that the permission is given, that TextEdit's text area is in the controls list, that clicking and typing work (Hindi too), that Cmd+A works when you say "ctrl a", and that the window list and bring-to-front work.

## 4. Try it by hand

Run `flitli doctor` first and note anything it says is missing. Then start `flitli live` (you need an API key in `.env`, see the README) and try:

| Try | What should happen |
|---|---|
| "Open TextEdit and type hello" | TextEdit opens and the text appears |
| "Notes kholo aur namaste likho" | Notes opens and नमस्ते is typed |
| "ctrl s dabao" in TextEdit | The Save dialog opens (Cmd+S) |
| Click the butterfly icon | It starts listening |
| Control+Option+O from any app | Same as clicking the icon |
| Press Esc twice during a task | The task stops |
| Move the mouse during a task | The screen steps stop and you take control |
| Open a password field and ask it to read the screen | The password value is never shown |

## 5. Tell us what happened

Comment on [PR #114](https://github.com/harshbopaliya/flitli/pull/114) with:

- Your Mac model, macOS version and Python version
- The output of `python -m pytest tests` and of the live tests
- What worked and what didn't in step 4, with a screenshot or the error text

Please leave out API keys and anything private from screenshots and logs.
