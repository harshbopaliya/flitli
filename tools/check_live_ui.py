"""Requires a desktop. Exercise live widgets without a microphone, keys or actions."""
import tkinter as tk
from types import SimpleNamespace
from unittest.mock import patch

from flitli.config import Config
from flitli.overlay import Overlay
from flitli.ui.notes import Note
from flitli.ui.setup import configure


def check(root):
    root.withdraw()
    try:
        root.update_idletasks()
        combos = [w for w in root.winfo_children() if w.winfo_class() == "TCombobox"]
        assert "ગુજરાતી" in combos[0].get() and len(combos[0].cget("values")) == 24
        tasks = []
        live = SimpleNamespace(busy=False, start_text=tasks.append)
        app = SimpleNamespace(root=root, live=live, entry_win=None, kind="idle", recorder=None,
                              bar_position=None, draft="", mute_var=tk.BooleanVar(root),
                              _mute_input=lambda: None, _show_in_recordings=False,
                              note=Note(root, False), _set=lambda _: None)
        for action in ["Note", "Guide"]:
            app.draft = "ગુજરાતી"
            Overlay._type(app)
            buttons = [w for frame in app.entry_win.winfo_children() for w in frame.winfo_children()
                       if w.winfo_class() == "Button"]
            next(b for b in buttons if b.cget("text") == action).invoke()
            assert app.entry_win is None
        assert app.note.text == "ગુજરાતી"
        assert tasks == ["/guide ગુજરાતી"]
        print("Setup, Note and Guide passed")
    finally:
        root.destroy()


if __name__ == "__main__":
    with patch.object(tk.Tk, "mainloop", check):
        configure(Config(language="gu", provider="ollama:qwen3"))
