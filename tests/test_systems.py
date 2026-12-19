"""macOS and Linux parts of the screen agent, with recorded data: no Mac, no
Linux desktop and no display needed, so these run on every system."""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from flitli.screen import capture, control, elements, linux, mac
from flitli.screen.agent import PROMPT, SYSTEMS, parse_action
from flitli.screen.elements import pick
from flitli.screen.guard import check_rules

SHOWN = {linux.S_SHOWING, linux.S_SENSITIVE}


# --------------------------------------------------------------------- Linux
def test_linux_controls_become_the_same_list_as_on_windows():
    tree = [  # role, name, box, states, value: a GTK text editor
        ("menu", "File", (60, 60, 40, 24), SHOWN, ""),
        ("push button", "Save", (400, 60, 60, 24), SHOWN, ""),
        ("button", "Open", (340, 60, 60, 24), SHOWN, ""),  # the newer role name
        ("text", "", (60, 100, 600, 400), SHOWN | {linux.S_EDITABLE, linux.S_FOCUSED}, "नमस्ते"),
        ("push button", "Undo", (470, 60, 60, 24), {linux.S_SHOWING}, ""),
        ("push button", "Hidden", (0, 0, 60, 24), {linux.S_SENSITIVE}, ""),
        ("filler", "", (0, 0, 800, 600), SHOWN, ""),
    ]
    raw = [r for r in (linux.raw_item(*t) for t in tree) if r]
    items = pick(raw)
    assert [(e.kind, e.name) for e in items] == [
        ("MenuItem", "File"), ("Button", "Open"), ("Button", "Save"), ("Button", "Undo"), ("Edit", "")]
    assert items[2].centre == (430, 72)
    assert items[3].enabled is False
    assert items[4].focused and items[4].value == "नमस्ते"


def test_linux_never_reports_a_password():
    item = linux.raw_item("password text", "Password", (0, 0, 90, 20), SHOWN | {linux.S_EDITABLE}, "hunter2")
    assert item["password"] is True and "hunter2" not in str(item)
    assert pick([item])[0].password is True


def test_linux_read_only_text_is_text():
    item = linux.raw_item("text", "", (0, 0, 90, 20), SHOWN, "Saved")
    assert (item["kind"], item["name"], item["value"]) == ("Text", "Saved", "")


def test_linux_keys():
    assert linux.combo_syms("ctrl+s") == [0xFFE3, ord("s")]
    assert linux.combo_syms("Alt + F4") == [0xFFE9, 0xFFC1]
    assert linux.keysym("é") == 0xE9
    assert linux.keysym("न") == 0x01000928  # Unicode letters have their own range
    with pytest.raises(ValueError):
        linux.combo_syms("ctrl+banana")


def test_linux_says_why_it_cannot_run():
    assert "Wayland" in linux.problem({"XDG_SESSION_TYPE": "wayland", "DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"})
    assert "Wayland" in linux.problem({"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"})
    assert "DISPLAY" in linux.problem({})
    assert linux.problem({"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0"}) == ""


def test_linux_names_the_packages_to_install():
    assert linux.missing(lambda lib: True) == ""
    why = linux.missing(lambda lib: lib != "libatspi.so.0")
    assert "libatspi.so.0 is missing" in why and "sudo apt install at-spi2-core" in why
    assert "libX11" not in why
    why = linux.missing(lambda lib: False)
    assert "are missing" in why and "libxtst6" in why and "libXtst" in why and "libxtst" in why


def test_linux_tells_missing_libraries_before_the_screen_agent_starts(monkeypatch):
    from flitli.config import load
    from flitli.screen import setup

    monkeypatch.setitem(sys.modules, "mss", SimpleNamespace())
    monkeypatch.setattr(setup, "missing", lambda: "the system library libatspi.so.0 is missing")
    monkeypatch.setattr(control, "make_control", lambda: pytest.fail("must not touch the mouse"))
    cfg = load(None, provider="fake")
    cfg.screen = "fake:"
    assert "libatspi.so.0 is missing" in setup.make_gui(cfg, "en", lambda q: False)("click save")


def test_linux_window_box_leaves_out_the_gtk_shadow():
    assert linux.frame_box((100, 50), (800, 600), None) == (100, 50, 800, 600)
    assert linux.frame_box((100, 50), (852, 652), [26, 26, 23, 29]) == (126, 73, 800, 600)
    assert linux.frame_box((0, 0), (10, 10), [26, 26, 23, 29]) == (26, 23, 0, 0)


def test_linux_finds_an_app_by_its_menu_name(tmp_path, monkeypatch):
    monkeypatch.setattr(linux.shutil, "which", lambda name: "/usr/bin/gedit" if name == "gedit" else None)
    (tmp_path / "a.desktop").write_text("[Desktop Entry]\nName=Text Editor Settings\n", encoding="utf-8")
    (tmp_path / "b.desktop").write_text("[Desktop Entry]\nName=Text Editor\n\n[Desktop Action new]\nName=New\n", encoding="utf-8")
    (tmp_path / "c.desktop").write_text("[Desktop Entry]\nName=Secret Tool\nNoDisplay=true\n", encoding="utf-8")
    assert linux.launch_command("gedit", [tmp_path]) == ["/usr/bin/gedit"]
    assert linux.launch_command("text editor", [tmp_path]) == ["gtk-launch", "b.desktop"]
    assert linux.launch_command("settings", [tmp_path]) == ["gtk-launch", "a.desktop"]
    assert linux.launch_command("secret tool", [tmp_path]) is None


# --------------------------------------------------------------------- macOS
def test_mac_controls_become_the_same_list_as_on_windows():
    tree = [  # attributes and box: TextEdit's window
        ({"AXRole": "AXButton", "AXTitle": "Save", "AXEnabled": True}, (400, 60, 60, 24)),
        ({"AXRole": "AXButton", "AXDescription": "bold", "AXEnabled": False}, (340, 60, 24, 24)),
        ({"AXRole": "AXTextArea", "AXValue": "નમસ્તે", "AXFocused": True}, (60, 100, 600, 400)),
        ({"AXRole": "AXRadioButton", "AXSubrole": "AXTabButton", "AXTitle": "Notes"}, (60, 60, 90, 24)),
        ({"AXRole": "AXStaticText", "AXValue": "Untitled"}, (200, 60, 60, 20)),
        ({"AXRole": "AXGroup"}, (0, 0, 800, 600)),
        ({}, (0, 0, 10, 10)),
    ]
    items = pick([r for r in (mac.raw_item(*t) for t in tree) if r])
    assert [(e.kind, e.name) for e in items] == [
        ("TabItem", "Notes"), ("Text", "Untitled"), ("Button", "bold"), ("Button", "Save"), ("Edit", "")]
    assert items[2].enabled is False and items[3].enabled is True
    assert items[4].focused and items[4].value == "નમસ્તે"


def test_mac_never_reports_a_password():
    item = mac.raw_item({"AXRole": "AXTextField", "AXSubrole": "AXSecureTextField", "AXValue": "hunter2"}, (0, 0, 90, 20))
    assert item["password"] is True and "hunter2" not in str(item)


def test_mac_windows_front_first_without_menus_and_flitli():
    def window(number, pid, owner, name="", layer=0, width=800):
        return {"kCGWindowNumber": number, "kCGWindowOwnerPID": pid, "kCGWindowOwnerName": owner, "kCGWindowName": name,
                "kCGWindowLayer": layer, "kCGWindowBounds": {"X": 10, "Y": 20, "Width": width, "Height": 600}}

    found = mac.app_windows([window(1, 5, "Dock", layer=20), window(2, 99, "Python", "Flitli"), window(3, 7, "Notes", "Shopping"),
                             window(4, 8, "Mail", width=10), window(5, 9, "Safari")], mine=99)
    assert [(w["id"], w["app"]) for w in found] == [(3, "Notes"), (5, "Safari")]
    assert found[0]["box"] == (10, 20, 800, 600)
    assert mac.app_windows(None, mine=1) == []


def test_mac_titles_name_the_app():
    # the private-app check reads the title, so the app's name must be in it
    assert mac.label("1Password", "All Items") == "1Password - All Items"
    assert mac.label("Safari", "") == "Safari"
    assert mac.label("Notes", "Notes") == "Notes"


def test_mac_keys():
    assert mac.combo("cmd+shift+s") == ([55, 56], 0x120000, [1])
    assert mac.combo("enter") == ([], 0, [36])
    assert mac.Mac.shortcut("ctrl+s") == "cmd+s" and mac.Mac.shortcut("enter") == "enter"
    with pytest.raises(ValueError):
        mac.combo("cmd+banana")


def test_mac_rows_scrolled_out_of_sight_are_left_out():
    window = (100, 100, 400, 300)
    assert mac.inside((120, 120, 50, 20), window)
    assert not mac.inside((120, 900, 50, 20), window)


# --------------------------------------------------------------------- shared
@pytest.mark.parametrize("platform, module", [("darwin", "mac"), ("linux", "linux")])
def test_each_system_uses_its_own_part(monkeypatch, platform, module):
    part = {"mac": mac, "linux": linux}[module]
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(part, "Reader", lambda: "reader")
    monkeypatch.setattr(part, "Mac" if module == "mac" else "Linux", lambda: "control")
    monkeypatch.setattr(part, "foreground", lambda: 42)
    monkeypatch.setattr(part, "foreground_title", lambda: "Notes")
    monkeypatch.setattr(part, "bring_to_front", lambda name: name.upper())
    monkeypatch.setattr(part, "open_windows", lambda: [(7, "Notes")])
    assert elements.make_reader() == "reader" and control.make_control() == "control"
    assert elements.foreground() == 42 and elements.foreground_title() == "Notes"
    assert elements.bring_to_front("a") == "A" and elements.open_windows() == [(7, "Notes")]


def test_a_missing_permission_is_a_plain_reason(monkeypatch):
    from flitli.config import load
    from flitli.screen.setup import make_gui

    def no() -> None:
        raise RuntimeError("macOS has not allowed it yet")

    from flitli.screen import setup

    monkeypatch.setitem(sys.modules, "mss", SimpleNamespace())
    monkeypatch.setattr(setup, "missing", lambda: "")
    monkeypatch.setattr(control, "make_control", no)
    cfg = load(None, provider="fake")
    cfg.screen = "fake:"
    said = make_gui(cfg, "en", lambda q: False)("click save")
    assert said == "the screen agent can't run: macOS has not allowed it yet"


def test_the_prompt_names_this_system():
    for name, programs, keys, new_file in SYSTEMS.values():
        text = PROMPT.format(goal="g", language="Hindi", batch=6, system=name, programs=programs, keys=keys, new_file=new_file)
        assert f"You operate a {name} computer" in text and programs in text and keys in text


@pytest.mark.parametrize("keys, decision", [
    ("cmd+q", "ask"), ("cmd+w", "ask"), ("cmd+backspace", "ask"), ("ctrl+q", "ask"),
    ("cmd+shift+backspace", "block"), ("cmd+alt+backspace", "block"), ("cmd+s", "allow"), ("ctrl+s", "allow")])
def test_guard_knows_mac_and_linux_shortcuts(keys, decision):
    assert check_rules(parse_action(f'{{"action": "key", "keys": "{keys}"}}')).decision == decision


def test_pictures_are_in_click_units_and_without_flitli(monkeypatch):
    Image = pytest.importorskip("PIL.Image")
    monkeypatch.setattr(capture, "own_windows", [(10, 10, 20, 20)])
    retina = Image.new("RGB", (400, 200), (255, 255, 255))  # two pixels for each point
    img = capture.tidy(retina, {"left": 0, "top": 0, "width": 200, "height": 100})
    assert img.size == (200, 100)
    assert img.getpixel((15, 15)) == (0, 0, 0) and img.getpixel((50, 50)) == (255, 255, 255)
