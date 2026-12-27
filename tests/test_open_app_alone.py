"""'Open VS Code' opens VS Code alone, not the Desktop as a folder (#159).
Offline: the app run is faked."""

from __future__ import annotations

import asyncio

from test_hands import _agent

from flitli.hands import apps


def run_app(tmp_path, monkeypatch, task: str, reply: str):
    ran = []
    monkeypatch.setattr(apps, "run", lambda name, args, cwd=None, **kw: ran.append((name, args)) or apps.ShellResult(name, 0, "ok"))
    agent, model, said, asked = _agent(tmp_path, [reply, 'done "VS Code khul gaya"'])
    out = asyncio.run(agent.run(task))
    return ran, out, model


def test_open_vs_code_with_no_folder_named_opens_it_alone(tmp_path, monkeypatch):
    ran, out, model = run_app(tmp_path, monkeypatch, "VS Code ખોલો", f'app vscode "{tmp_path}"')
    assert out.done and ran == [("vscode", [])]
    told = model.seen[1][-1].content
    assert "left out" in told and "named no folder" in told


def test_a_dot_for_the_working_folder_is_left_out_too(tmp_path, monkeypatch):
    ran, _, _ = run_app(tmp_path, monkeypatch, "open vs code", 'app vscode .')
    assert ran == [("vscode", [])]


def test_a_folder_the_user_named_is_kept(tmp_path, monkeypatch):
    ran, _, _ = run_app(tmp_path, monkeypatch, f"open {tmp_path.name} in VS Code", f'app vscode "{tmp_path}"')
    assert ran == [("vscode", [str(tmp_path)])]


def test_the_desktop_named_in_gujarati_is_kept(tmp_path, monkeypatch):
    desk = tmp_path / "Desktop"
    desk.mkdir()
    monkeypatch.setattr("flitli.hands.filetree.user_folders", lambda: {"Desktop": desk})
    ran, _, _ = run_app(tmp_path, monkeypatch, "ડેસ્કટોપ VS Code માં ખોલો", f'app vscode "{desk}"')
    assert ran == [("vscode", [str(desk)])]
    ran, _, _ = run_app(tmp_path, monkeypatch, "VS Code ખોલો", f'app vscode "{desk}"')
    assert ran == [("vscode", [])]


def test_files_and_other_folders_are_untouched(tmp_path, monkeypatch):
    project = tmp_path / "site"
    project.mkdir()
    (project / "main.py").write_text("print(1)\n", encoding="utf-8")
    ran, _, _ = run_app(tmp_path, monkeypatch, "hello game banao", f'app vscode "{project / "main.py"}"')
    assert ran == [("vscode", [str(project / "main.py")])]
    ran, _, _ = run_app(tmp_path, monkeypatch, "open vs code", f'app vscode "{project}" --new-window')
    assert ran == [("vscode", [str(project), "--new-window"])]


def test_the_rules_say_to_open_an_app_alone():
    from flitli.hands.agent import system_prompt

    prompt = system_prompt("hi", {}, False, "", "C:/Users/me/Desktop")
    assert "open the app alone" in prompt
    assert apps.lookup("vscode").example.endswith('main.py"')
