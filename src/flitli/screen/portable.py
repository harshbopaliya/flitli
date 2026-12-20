"""Native accessibility controls on macOS and X11. No screen pixels or clipboard."""

import json
import os
import subprocess
import sys
import time
from collections import deque

from .elements import Element, MAX_ITEMS, NAME_CHARS, Snapshot


def check_session():
    if sys.platform == "linux":
        if os.getenv("XDG_SESSION_TYPE", "").lower() == "wayland" or os.getenv("WAYLAND_DISPLAY"):
            raise RuntimeError("Desktop control requires X11. Use browser or shell tasks on Wayland.")
        if not os.getenv("DISPLAY"):
            raise RuntimeError("No X11 display is available.")
    elif sys.platform != "darwin":
        raise RuntimeError("Unsupported desktop session")


class Input:
    def __init__(self):
        check_session()
        from pynput import keyboard, mouse

        self.mouse = mouse.Controller()
        self.keyboard = keyboard.Controller()
        self.keys, self.buttons = keyboard.Key, mouse.Button

    def cursor(self):
        return tuple(map(round, self.mouse.position))

    def glide(self, x, y):
        self.mouse.position = (x, y)

    def click(self, x, y, button="left", times=1):
        self.glide(x, y)
        self.mouse.click(self.buttons[button], times)

    def button(self, down, which="left"):
        (self.mouse.press if down else self.mouse.release)(self.buttons[which])

    def scroll(self, x, y, amount):
        self.glide(x, y)
        self.mouse.scroll(0, amount)

    def type_text(self, text, on_progress=None, cps=45, stopped=None):
        for index, char in enumerate(text, 1):
            if stopped and stopped():
                break
            self.keyboard.type(char)
            if on_progress:
                on_progress(index)
            if cps:
                time.sleep(1 / cps)

    def press(self, combo):
        aliases = {"return": "enter", "escape": "esc", "del": "delete", "control": "ctrl",
                   "pageup": "page_up", "pagedown": "page_down", "win": "cmd", "windows": "cmd",
                   "command": "cmd", "option": "alt", "plus": "=", "minus": "-"}
        keys = []
        for token in combo.lower().strip().split("+"):
            token = aliases.get(token, token)
            if not token or (len(token) > 1 and token not in self.keys.__members__):
                raise ValueError(f"Unsupported key {token!r}")
            keys.append(token if len(token) == 1 else self.keys[token])
        held = []
        try:
            for key in keys:
                self.keyboard.press(key)
                held.append(key)
        finally:
            for key in reversed(held):
                self.keyboard.release(key)


ROLES = {"button": "Button", "push button": "Button", "check box": "CheckBox",
         "combo box": "ComboBox", "entry": "Edit", "text field": "Edit", "text area": "Edit",
         "link": "Link", "menu item": "MenuItem", "list item": "ListItem", "radio button": "RadioButton",
         "page tab": "TabItem", "slider": "Slider", "label": "Text", "static text": "Text", "text": "Text"}


def snapshot(title, rows):
    items = []
    for role, name, box in rows:
        kind = ROLES.get(role)
        if not kind or len(box) != 4 or min(box[2:]) <= 0:
            continue
        label = " ".join((name or "").split())[:NAME_CHARS]
        items.append(Element(len(items) + 1, kind, label, tuple(map(round, box))))
        if len(items) == MAX_ITEMS:
            break
    return Snapshot(title, items)


class LinuxReader:
    def snapshot(self):
        import pyatspi as at

        for app in at.Registry.getDesktop(0):
            for window in app:
                if window and window.getState().contains(at.STATE_ACTIVE):
                    return snapshot(f"{app.name} — {window.name}", self.rows(window, at))
        raise RuntimeError("No active AT-SPI window")

    @staticmethod
    def rows(window, at):
        queue = deque([window])
        remaining = 700
        while queue:
            node = queue.popleft()
            try:
                role = node.getRoleName()
                if role == "password text":
                    continue
                if role in ROLES and node.getState().contains(at.STATE_SHOWING):
                    rect = node.queryComponent().getExtents(at.DESKTOP_COORDS)
                    yield role, node.name, (rect.x, rect.y, rect.width, rect.height)
                count = min(remaining, node.childCount)
                remaining -= count
                queue.extend(node.getChildAtIndex(i) for i in range(count))
            except (AttributeError, LookupError, RuntimeError, NotImplementedError):
                continue


# Fixed program, no user or model input. Read labels and geometry, never field values.
MAC_READ = """
const p = Application('System Events').applicationProcesses.whose({frontmost:true})[0];
const w = p.windows[0], rows = [], queue = [w];
const roles = {AXButton:'button', AXTextField:'text field', AXTextArea:'text area',
    AXStaticText:'static text', AXLink:'link', AXCheckBox:'check box', AXSlider:'slider',
    AXRadioButton:'radio button', AXMenuItem:'menu item', AXComboBox:'combo box'};
for (let i=0; i<queue.length && rows.length<150; i++) {
    try {
        const e=queue[i], role=roles[e.role()];
        if (role) {
            if (role==='text field' && e.subrole()==='AXSecureTextField') continue;
            rows.push([role, String(e.title() || e.description() || ''), e.position().concat(e.size())]);
        }
        if (queue.length<700) queue.push(...e.uiElements().slice(0,700-queue.length));
    } catch (_) {}
}
JSON.stringify([p.name()+' — '+(w.name() || ''),rows]);
"""


class MacReader:
    def snapshot(self):
        raw = subprocess.check_output(["/usr/bin/osascript", "-l", "JavaScript", "-e", MAC_READ],
                                      timeout=2.8, stderr=subprocess.DEVNULL)
        return snapshot(*json.loads(raw))


def desktop():
    check_session()
    if sys.platform == "linux":
        import pyatspi  # noqa: F401

        return Input(), LinuxReader
    return Input(), MacReader
