"""Requires a desktop. Exercise live widgets without a microphone, keys or actions."""
import tkinter as tk
from types import SimpleNamespace
from unittest.mock import patch

from flitli.config import Config
from flitli.overlay import Overlay
from flitli.ui.annotations import AnnotationBoard
from flitli.ui.notes import Note
from flitli.ui.setup import configure


def check(root):
    root.withdraw()
    finished = False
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
        board = AnnotationBoard(root)
        board.win.geometry("480x300+10+10")
        board.show()
        root.update()
        for mode in ("pen", "arrow", "highlight"):
            board.select(mode)
            board.start(SimpleNamespace(x=12, y=15))
            board.finish(SimpleNamespace(x=130, y=40))
        assert len(board.canvas.find_all()) == 3
        board.undo()
        assert len(board.canvas.find_all()) == 2
        board.clear()
        board.win.event_generate("<Escape>")
        root.update()
        assert not board.win.winfo_viewable()
        combos[1].set("Local")
        launch = next(w for w in root.winfo_children() if w.winfo_class() == "Button"
                      and w.cget("text") == "Start live session")
        launch.invoke()
        finished = True
    finally:
        if not finished:
            root.destroy()


if __name__ == "__main__":
    with patch.object(tk.Tk, "mainloop", check):
        chosen = configure(Config(language="gu", provider="ollama:qwen3"))
        assert chosen and chosen.stt == "local:whisper-1" and not chosen.lanes
        print("Setup, local speech selection, Note, Guide and annotations passed")
