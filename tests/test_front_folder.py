"""New folders go in the folder open in front (#160): a File Explorer window's
folder or a VS Code workspace, else the Desktop. Offline: windows are faked."""

from __future__ import annotations

import json

from test_live import _live

from flitli.screen import front


def storage(*folders) -> str:
    return json.dumps({
        "windowsState": {
            "lastActiveWindow": {"folder": front_uri(folders[0])},
            "openedWindows": [{"folder": front_uri(f)} for f in folders[1:]],
        },
        "backupWorkspaces": {"folders": [{"folderUri": front_uri(f)} for f in folders]},
        "theme": "dark",
    })


def front_uri(path) -> str:
    return path.as_uri()


def test_the_workspace_name_comes_from_the_vs_code_title():
    assert front.vscode_name("main.py - site - Visual Studio Code") == "site"
    assert front.vscode_name("● main.py - site - Visual Studio Code") == "site"
    assert front.vscode_name("site - Visual Studio Code") == "site"
    assert front.vscode_name("Welcome - Demo [Administrator] - Visual Studio Code") == "Demo"
    assert front.vscode_name("Inbox - Gmail - Google Chrome") == ""


def test_the_vs_code_folder_is_found_in_its_storage(tmp_path):
    site, other = tmp_path / "Work" / "site", tmp_path / "Old" / "notes"
    site.mkdir(parents=True)
    other.mkdir(parents=True)
    text = storage(other, site)
    assert front.vscode_folder("main.py - site - Visual Studio Code", text) == str(site)
    assert front.vscode_folder("x - nowhere - Visual Studio Code", text) == ""
    twin = tmp_path / "Other" / "site"
    twin.mkdir(parents=True)
    assert front.vscode_folder("site - Visual Studio Code", storage(site, twin)) == ""  # two "site" folders: unsure
    assert front.vscode_folder("site - Visual Studio Code", "not json") == ""


def test_uri_paths_on_windows_and_elsewhere():
    assert str(front.uri_path("file:///c%3A/Users/me/My%20site")).replace("\\", "/") == "c:/Users/me/My site"
    assert str(front.uri_path("file:///home/me/site")).replace("\\", "/") == "/home/me/site"
    assert front.uri_path("vscode-remote://ssh/home/me") is None


def test_folder_of_an_explorer_window_or_none(tmp_path):
    assert front.folder_of("CabinetWClass", "Demo", explorer=lambda: str(tmp_path)) == str(tmp_path)
    assert front.folder_of("CabinetWClass", "Gone", explorer=lambda: str(tmp_path / "gone")) == ""
    assert front.folder_of("Chrome_WidgetWin_1", "Inbox - Google Chrome", storage=lambda: "{}") == ""


def test_live_makes_new_folders_in_the_folder_open_in_front(tmp_path, monkeypatch):
    here = tmp_path / "site"
    here.mkdir()
    live, events = _live(tmp_path, monkeypatch, ['run "mkdir \\"Demo 2\\""', 'done "Demo 2 bana diya"'])
    live.front_folder = lambda: str(here)
    live.work(text="Demo 2 folder banavo")
    assert (here / "Demo 2").is_dir() and not (tmp_path / "Demo 2").exists()
    assert ("state", "speaking", f'Making the folder "Demo 2" in {here}', "") in events


def test_with_nothing_open_in_front_it_stays_where_it_was(tmp_path, monkeypatch):
    live, events = _live(tmp_path, monkeypatch, ['run "mkdir \\"Demo 2\\""', 'done "ok"'])
    live.front_folder = lambda: ""
    live.work(text="Demo 2 folder banavo")
    assert (tmp_path / "Demo 2").is_dir()
