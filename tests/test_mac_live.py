"""Live checks on a real Mac: they open TextEdit, click and type for real.

They are skipped everywhere else, and on a Mac too unless you ask for them,
because they move your mouse and type into a window:

    FLITLI_MAC_LIVE=1 python -m pytest tests/test_mac_live.py -v

Give Accessibility (and Screen Recording) to the app you run them from first,
as docs/testing-on-macos.md says. Leave the mouse and keyboard alone while
they run (about 20 seconds). TextEdit's new document is closed without saving
at the end.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or os.environ.get("FLITLI_MAC_LIVE") != "1",
    reason="live Mac checks: run on a Mac with FLITLI_MAC_LIVE=1",
)

TEXT = "Flitli test नमस्ते"


def _osa(*lines: str) -> str:
    args = ["osascript"]
    for line in lines:
        args += ["-e", line]
    done = subprocess.run(args, capture_output=True, text=True, timeout=20, check=False)
    return done.stdout.strip()


@pytest.fixture()
def textedit():
    """A new, empty TextEdit document in front; closed without saving after."""
    _osa('tell application "TextEdit" to activate', 'tell application "TextEdit" to make new document')
    time.sleep(1.5)
    yield
    _osa('tell application "TextEdit" to close every document saving no')


def _mac():
    from flitli.screen import mac

    why = mac.problem()
    if why:
        pytest.skip(why)
    return mac


def _edit(snapshot):
    return next((e for e in snapshot.items if e.kind == "Edit"), None)


def test_permission_is_given():
    from flitli.screen import mac

    assert mac.problem() == "", "Give Accessibility to the app you run the tests from, then try again"


def test_reads_textedit_controls(textedit):
    mac = _mac()
    shot = mac.Reader().snapshot()
    assert "TextEdit" in shot.title
    assert _edit(shot) is not None, f"no text area in the controls list: {[(e.kind, e.name) for e in shot.items][:20]}"


def test_click_and_type_including_hindi(textedit):
    mac = _mac()
    hands = mac.Mac()
    edit = _edit(mac.Reader().snapshot())
    assert edit is not None
    x, y, w, h = edit.box
    hands.click(x + w // 2, y + min(h // 2, 40))
    time.sleep(0.3)
    for ch in TEXT:
        hands._type_char(ch)
        time.sleep(0.02)
    time.sleep(0.5)
    typed = _osa('tell application "TextEdit" to get text of front document')
    assert TEXT in typed, f"TextEdit has {typed!r}"


def test_cmd_shortcut_selects_all(textedit):
    mac = _mac()
    hands = mac.Mac()
    _osa('tell application "TextEdit" to set text of front document to "one two three"')
    time.sleep(0.5)
    hands.press(mac.Mac.shortcut("ctrl+a"))  # people say ctrl; on a Mac it is Cmd
    time.sleep(0.3)
    hands.press("backspace")
    time.sleep(0.5)
    assert _osa('tell application "TextEdit" to get text of front document') == ""


def test_window_list_and_bring_to_front(textedit):
    mac = _mac()
    titles = [t for _, t in mac.open_windows()]
    assert any("TextEdit" in t for t in titles), titles
    _osa('tell application "Finder" to activate')
    time.sleep(1.0)
    assert mac.bring_to_front("TextEdit")
    time.sleep(1.0)
    assert "TextEdit" in mac.foreground_title()


def test_password_field_value_is_hidden():
    from flitli.screen import mac

    item = mac.raw_item({"AXRole": "AXTextField", "AXSubrole": "AXSecureTextField", "AXValue": "secret",
                         "AXTitle": "Password"}, (0, 0, 10, 10))
    assert item["password"] and item["value"] == ""
