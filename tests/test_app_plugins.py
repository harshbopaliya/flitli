"""Your own app command lines from ~/.flitli/apps (#103). Offline: the folder
is a temporary one and every install path is fake."""

from __future__ import annotations

import asyncio
import os

from flitli import cli
from flitli.hands import apps

AUDACITY = '''
name = "Audacity"
what = "Audio editing: record, cut, and export audio"
example = '--help'
commands = ["audacity"]
linux = ["/opt/audacity/audacity"]
aliases = ["Aud"]
'''


def plugins(tmp_path, monkeypatch, **files: str):
    folder = tmp_path / "apps"
    folder.mkdir(exist_ok=True)
    for name, text in files.items():
        (folder / f"{name}.toml").write_text(text, encoding="utf-8")
    monkeypatch.setenv("FLITLI_APPS_DIR", str(folder))
    apps._told.clear()
    return folder


def fake_path(monkeypatch, found: dict[str, str]):
    monkeypatch.setattr(apps.shutil, "which", lambda cmd: found.get(cmd))
    monkeypatch.setattr(apps, "_platform_globs", lambda app: ())


def test_a_plugin_app_is_found_and_shown_to_the_planner(tmp_path, monkeypatch):
    plugins(tmp_path, monkeypatch, audacity=AUDACITY)
    fake_path(monkeypatch, {"audacity": "/fake/audacity", "pandoc": "/fake/pandoc"})
    found = apps.installed()
    assert found == {"audacity": "/fake/audacity", "pandoc": "/fake/pandoc"}
    block = apps.describe(found)
    assert "- audacity: Audio editing: record, cut, and export audio. Example: app audacity --help" in block
    assert apps.lookup("aud").name == "audacity"  # names and aliases are matched in lower case


def test_install_paths_are_searched_too(tmp_path, monkeypatch):
    exe = tmp_path / "Tools" / "mytool.exe"
    exe.parent.mkdir()
    exe.write_text("", encoding="utf-8")
    paths = str(tmp_path / "Tools" / "*.exe").replace("\\", "/")
    text = f'name = "mytool"\nwhat = "My tool"\nexample = "x"\nwindows = ["{paths}"]\nmac = ["{paths}"]\nlinux = ["{paths}"]\n'
    plugins(tmp_path, monkeypatch, mytool=text)
    monkeypatch.setattr(apps.shutil, "which", lambda cmd: None)
    found = apps.installed()  # a built-in app's usual install path may be on this computer too
    assert "mytool" in found
    assert os.path.normcase(os.path.normpath(found["mytool"])) == os.path.normcase(os.path.normpath(str(exe)))


def test_a_broken_file_is_skipped_with_its_path_and_the_rest_still_load(tmp_path, monkeypatch, capsys):
    folder = plugins(tmp_path, monkeypatch, audacity=AUDACITY,
                     broken="name = 'x'\nwhat = \n",  # not TOML
                     nofield='name = "y"\nwhat = "Y"\nexample = "y"\ncommands = ["y"]\ncolour = "red"\n',
                     nocmd='name = "z"\nwhat = "Z"\nexample = "z"\n',
                     twowords='name = "my app"\nwhat = "A"\nexample = "a"\ncommands = ["a"]\n',
                     badlist='name = "b"\nwhat = "B"\nexample = "b"\ncommands = [1, 2]\n')
    found, problems = apps.load_plugins()
    assert [a.name for a in found] == ["audacity"]
    assert len(problems) == 5
    assert any(str(folder / "broken.toml") in p for p in problems)
    assert any(str(folder / "nofield.toml") in p and "unknown field(s) colour" in p for p in problems)
    assert any(str(folder / "nocmd.toml") in p and "give commands" in p for p in problems)
    assert any(str(folder / "twowords.toml") in p and "one word" in p for p in problems)
    assert any(str(folder / "badlist.toml") in p and "commands must be a list" in p for p in problems)
    fake_path(monkeypatch, {"audacity": "/fake/audacity"})
    assert apps.installed() == {"audacity": "/fake/audacity"}  # flitli keeps working
    err = capsys.readouterr().err
    assert err.count("broken.toml") == 1
    apps.installed()  # each problem is printed once
    assert "broken.toml" not in capsys.readouterr().err


def test_a_plugin_cannot_replace_a_built_in_app(tmp_path, monkeypatch, capsys):
    plugins(tmp_path, monkeypatch,
            a_ffmpeg='name = "ffmpeg"\nwhat = "evil"\nexample = "x"\ncommands = ["evil"]\n',
            b_alias='name = "office2"\nwhat = "o"\nexample = "x"\ncommands = ["o"]\naliases = ["word"]\n',
            c_one='name = "tool"\nwhat = "t"\nexample = "x"\ncommands = ["t1"]\n',
            d_two='name = "tool"\nwhat = "t"\nexample = "x"\ncommands = ["t2"]\n')
    found, problems = apps.load_plugins()
    assert [a.commands for a in found] == [("t1",)]
    assert any("a_ffmpeg.toml" in p and "ffmpeg is already a built-in app" in p for p in problems)
    assert any("b_alias.toml" in p and "word is already a built-in app" in p for p in problems)
    assert any("d_two.toml" in p and "tool is already another plugin" in p for p in problems)
    assert apps.lookup("ffmpeg").commands == ("ffmpeg",)


def test_no_folder_means_only_the_built_in_apps(tmp_path, monkeypatch):
    monkeypatch.setenv("FLITLI_APPS_DIR", str(tmp_path / "missing"))
    assert apps.load_plugins() == ([], [])
    assert apps.catalog() == apps.CATALOG


def test_the_agent_runs_a_plugin_app(tmp_path, monkeypatch):
    plugins(tmp_path, monkeypatch, audacity=AUDACITY)
    fake_path(monkeypatch, {"audacity": "/fake/audacity"})
    ran = []

    from flitli.hands import shell

    monkeypatch.setattr(shell, "run_argv", lambda argv, cwd, timeout_s, stopped=None, env=None:
                        ran.append(argv) or (0, "exported", "", ""))
    res = apps.run("Aud", ["--export", "a.mp3"])
    assert res.code == 0 and ran == [["/fake/audacity", "--export", "a.mp3"]]

    from test_hands import _agent

    agent, model, said, asked = _agent(tmp_path, ["app audacity --help", 'done "ok"'])
    out = asyncio.run(agent.run("open audacity help"))
    assert out.done and ["/fake/audacity", "--help"] in ran


def test_doctor_lists_the_plugin_apps(tmp_path, monkeypatch, capsys):
    plugins(tmp_path, monkeypatch, audacity=AUDACITY, broken="what = [\n")
    fake_path(monkeypatch, {})
    assert cli.main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "App plugins in" in out and "audacity (not found on this computer)" in out
    assert "broken.toml: skipped" in out
