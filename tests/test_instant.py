"""Instant window actions and settings (#127): monitor helper, rectangles for
each action on made-up monitor layouts, phrases in each language, and the
rule that no instant action closes, deletes, types or sends anything."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from flitli.screen import instant, monitors, reflex
from flitli.screen.instant import Step, Win
from flitli.screen.monitors import Monitor


def mon(left, top, w, h, scale=1.0, primary=False, taskbar=48):
    return Monitor(0, left, top, w, h, (left, top, w, h - taskbar), scale, primary)


# three layouts from the issue: one screen at 100%, a 150% screen beside it,
# and a monitor to the left of the main one (negative coordinates)
ONE = [mon(0, 0, 1920, 1080, primary=True)]
MIXED = [mon(0, 0, 1920, 1080, primary=True), mon(1920, 0, 2880, 1620, scale=1.5, taskbar=72)]
LEFT = [mon(-1920, 0, 1920, 1080), mon(0, 0, 2560, 1440, primary=True)]
THREE = [mon(-1920, 0, 1920, 1080), mon(0, 0, 1920, 1080, primary=True), mon(1920, 0, 1920, 1080)]


class FakeDesk:
    def __init__(self, screens, wins, front=0):
        self._mons = monitors.order(screens)
        self.wins = list(wins)
        self.front_i = front
        self.applied: list[Step] = []

    def monitors(self):
        return self._mons

    def front(self):
        return self.wins[self.front_i] if self.wins else None

    def windows(self):
        return [w for w in self.wins if w.state != "minimized"]

    def find(self, name):
        return next((w for w in self.wins if name.lower() in w.title.lower()), None)

    def apply(self, step):
        self.applied.append(step)


def places(steps):
    return [(s.hwnd, s.rect) for s in steps if s.kind == "place"]


# ------------------------------------------------------------ the monitor helper
def test_monitors_are_numbered_left_to_right_and_found_by_point():
    ranked = monitors.order(LEFT)
    assert [(m.index, m.left) for m in ranked] == [(1, -1920), (2, 0)]
    assert monitors.primary(ranked).left == 0
    assert monitors.monitor_at(ranked, -5, 500).index == 1
    assert monitors.monitor_at(ranked, 3000, 500).index == 2  # off every screen: the nearest
    # a window mostly on the left monitor belongs to it
    assert monitors.monitor_for(ranked, (-1000, 100, 1200, 600)).index == 1


@pytest.mark.parametrize("layout,start,which,want", [
    (LEFT, 1, "next", 2), (LEFT, 2, "next", 1), (LEFT, 2, "other", 1), (LEFT, 2, "left", 1),
    (LEFT, 1, "right", 2), (LEFT, 1, "primary", 2), (THREE, 1, "centre", 2), (THREE, 3, "previous", 2),
    (THREE, 1, "3", 3), (THREE, 2, "left", 1), (THREE, 2, "right", 3),
])
def test_pick_names_the_right_monitor(layout, start, which, want):
    ranked = monitors.order(layout)
    assert monitors.pick(ranked, ranked[start - 1], which).index == want


def test_pick_says_none_when_there_is_no_such_screen():
    ranked = monitors.order(ONE)
    assert monitors.pick(ranked, ranked[0], "next") is None
    assert monitors.pick(monitors.order(LEFT), monitors.order(LEFT)[0], "left") is None
    assert monitors.pick(monitors.order(THREE), monitors.order(THREE)[1], "centre") is None  # already there
    assert monitors.pick(monitors.order(THREE), None, "9") is None


# ------------------------------------------------------------ rectangles for each action
def test_snap_and_tile_fill_the_work_area_of_the_front_windows_monitor():
    desk = FakeDesk(LEFT, [Win(1, "Notes", (-1500, 200, 800, 600)), Win(2, "Chrome", (100, 100, 900, 700)),
                           Win(3, "Mail", (300, 300, 900, 700)), Win(4, "Music", (50, 50, 400, 400))])
    steps, said = instant.plan("snap_left", None, desk)
    assert places(steps) == [(1, (-1920, 0, 960, 1032))]
    steps, _ = instant.plan("snap_right", None, desk)
    assert places(steps) == [(1, (-960, 0, 960, 1032))]
    steps, said = instant.plan("tile", "4", desk)
    assert places(steps) == [(1, (-1920, 0, 960, 516)), (2, (-960, 0, 960, 516)),
                             (3, (-1920, 516, 960, 516)), (4, (-960, 516, 960, 516))]
    assert said == "4 windows side by side"
    steps, _ = instant.plan("tile", "3", desk)
    assert places(steps) == [(1, (-1920, 0, 960, 1032)), (2, (-960, 0, 960, 516)), (3, (-960, 516, 960, 516))]


def test_tile_restores_maximized_windows_first_and_uses_what_is_open():
    desk = FakeDesk(ONE, [Win(1, "A", (0, 0, 1920, 1032), "maximized"), Win(2, "B", (10, 10, 500, 500)),
                          Win(3, "C", (0, 0, 10, 10), "minimized")])
    steps, said = instant.plan("tile", "4", desk)
    assert steps[0] == Step("show", 1, value="restore")
    assert places(steps) == [(1, (0, 0, 960, 1032)), (2, (960, 0, 960, 1032))]
    assert said == "2 windows side by side"


def test_tile_needs_two_windows_and_a_sensible_count():
    desk = FakeDesk(ONE, [Win(1, "A", (0, 0, 800, 600))])
    with pytest.raises(instant.NotNow):
        instant.plan("tile", "2", desk)
    with pytest.raises(instant.NotNow):
        instant.plan("tile", "9", FakeDesk(ONE, [Win(1, "A", (0, 0, 8, 6)), Win(2, "B", (0, 0, 8, 6))]))


def test_move_to_a_150_percent_screen_keeps_the_same_share_and_place():
    desk = FakeDesk(MIXED, [Win(1, "Doc", (100, 100, 800, 600))])
    steps, said = instant.plan("move_to_screen", "other", desk)
    # 1920x1032 work area -> 2880x1548: everything grows by 1.5
    assert places(steps) == [(1, (1920 + 150, 150, 1200, 900))]
    assert said == "Moved to screen 2"
    back = FakeDesk(MIXED, [Win(1, "Doc", (1920 + 150, 150, 1200, 900))])
    assert places(instant.plan("move_to_screen", "next", back)[0]) == [(1, (100, 100, 800, 600))]


def test_move_to_a_monitor_left_of_the_main_one():
    desk = FakeDesk(LEFT, [Win(1, "Doc", (2000, 1200, 1000, 800))])
    steps, _ = instant.plan("move_to_screen", "left", desk)
    (hwnd, (x, y, w, h)), = places(steps)
    assert (w, h) == (750, 593)  # 2560x1392 -> 1920x1032
    # kept inside the left monitor's work area, which has negative x
    assert -1920 <= x and x + w <= 0 and 0 <= y and y + h <= 1032


def test_move_keeps_a_maximized_window_maximized():
    desk = FakeDesk(MIXED, [Win(1, "Doc", (0, 0, 1920, 1032), "maximized")])
    steps, _ = instant.plan("move_to_screen", "next", desk)
    assert [s.kind for s in steps] == ["show", "place", "show"]
    assert steps[0].value == "restore" and steps[2].value == "maximize"
    assert steps[1].rect == (1920, 0, 2880, 1548)


def test_move_with_one_screen_says_so():
    r = instant.do("move_to_screen", "other", FakeDesk(ONE, [Win(1, "Doc", (0, 0, 800, 600))]))
    assert not r.ok and r.said == "There's no other screen"


def test_window_state_actions_and_switching():
    desk = FakeDesk(ONE, [Win(7, "Doc", (0, 0, 800, 600)), Win(8, "Google Chrome", (0, 0, 800, 600))])
    for action, value in (("maximize", "maximize"), ("minimize", "minimize"), ("restore", "restore")):
        assert instant.plan(action, None, desk)[0] == [Step("show", 7, value=value)]
    assert instant.plan("switch_to", "chrome", desk)[0] == [Step("focus", 8)]
    r = instant.do("switch_to", "spotify", desk)
    assert not r.ok and "isn't open" in r.said and desk.applied == []


def test_no_window_in_front():
    r = instant.do("maximize", None, FakeDesk(ONE, []))
    assert not r.ok and r.said == "No window is in front"


def test_do_applies_the_planned_steps_in_order_and_times_them():
    desk = FakeDesk(ONE, [Win(1, "A", (0, 0, 800, 600)), Win(2, "B", (0, 0, 800, 600))])
    r = instant.do("tile", "2", desk)
    assert r.ok and desk.applied == r.steps and r.ms >= 0
    assert instant.call_tool({"action": "zoom_in"}, desk) == "Zoomed in"
    assert instant.call_tool({"action": "close_window"}, desk).startswith("error")
    assert instant.call_tool({"action": "move_to_screen", "target": "other"}, desk).startswith("not done")


# ------------------------------------------------------------ nothing risky, ever
SAMPLE_TARGETS = {"tile": ["2", "3", "4"], "move_to_screen": list(monitors.WHICH) + ["1", "2", "3"],
                  "switch_to": ["doc", "mail"]}


def test_no_instant_action_closes_deletes_types_or_sends_anything():
    for layout in (ONE, MIXED, LEFT, THREE):
        for action in instant.ACTIONS:
            for target in SAMPLE_TARGETS.get(action, [None]):
                wins = [Win(1, "Doc", (100, 100, 800, 600), "maximized"), Win(2, "Mail", (50, 50, 600, 400)),
                        Win(3, "Music", (0, 0, 300, 300))]
                desk = FakeDesk(layout, wins)
                instant.do(action, target, desk)
                for step in desk.applied:
                    assert step.kind in instant.STEP_KINDS
                    if step.kind == "show":
                        assert step.value in instant.SHOW
                    if step.kind == "key":
                        assert step.value in reflex.SAFE_KEYS
                    if step.kind == "media":
                        assert step.value in instant.MEDIA
                    if step.kind == "place":  # a window is only ever moved onto a screen, never off them all
                        assert any(monitors.overlap(m.rect, step.rect) for m in desk.monitors())
    # and the Windows code has no way to close, kill or send
    src = open(instant.__file__, encoding="utf-8").read()
    for word in ("WM_CLOSE", "DestroyWindow", "TerminateProcess", "alt+f4", "ctrl+w", "SendInput", "type_text"):
        assert word not in src


def test_the_talker_tool_lists_every_action():
    assert instant.TOOL["parameters"]["properties"]["action"]["enum"] == list(instant.ACTIONS)
    json.dumps(instant.TOOL)


# ------------------------------------------------------------ phrases in each language
@pytest.mark.parametrize("said,action,target", [
    ("dusri screen pe le jao", "move_to_screen", "other"),
    ("isko dusri screen pe le jao", "move_to_screen", "other"),
    ("दूसरी स्क्रीन पर ले जाओ", "move_to_screen", "other"),
    ("બીજી સ્ક્રીન પર લઈ જાઓ", "move_to_screen", "other"),
    ("move it to the other screen", "move_to_screen", "other"),
    ("Bring it to the center display.", "move_to_screen", "centre"),
    ("move this window to the left screen", "move_to_screen", "left"),
    ("4 windows banao", "tile", "4"), ("char windows banao", "tile", "4"), ("चार विंडो बनाओ", "tile", "4"),
    ("ચાર વિન્ડો બનાવો", "tile", "4"), ("four windows side by side", "tile", "4"), ("split screen", "tile", "2"),
    ("full screen karo", "maximize", ""), ("maximize this window", "maximize", ""), ("minimize this", "minimize", ""),
    ("bada karo", "zoom_in", ""), ("make that bigger", "zoom_in", ""), ("મોટું કરો", "zoom_in", ""), ("zoom out", "zoom_out", ""),
    ("awaaz kam karo", "volume_down", ""), ("आवाज़ कम करो", "volume_down", ""), ("आवाज कम करो", "volume_down", ""),
    ("અવાજ વધારો", "volume_up", ""), ("volume up", "volume_up", ""), ("mute", "mute", ""),
    ("brightness kam karo", "brightness_down", ""), ("dark mode on karo", "dark_mode_on", ""),
    ("switch to dark mode", "dark_mode_on", ""), ("turn off dark mode", "dark_mode_off", ""),
    ("switch to chrome", "switch_to", "chrome"), ("chrome pe jao", "switch_to", "chrome"),
])
def test_phrases_in_english_hinglish_hindi_and_gujarati(said, action, target):
    r = reflex.match(said)
    assert r is not None and r.kind == "instant" and (r.action, r.target) == (action, target)


@pytest.mark.parametrize("said", [
    "go to google.com", "open notepad", "notepad kholo aur likho namaste",
    "switch to the downloads folder in my documents in file explorer", "move the report to the other folder",
    "close this window", "window band karo", "delete it",
])
def test_real_tasks_and_risky_asks_are_not_instant(said):
    assert reflex.match(said) is None


def test_every_phrase_file_loads_and_names_only_known_actions():
    files = reflex.phrase_files()
    assert {"en", "hi", "gu"} <= set(files)
    for code, data in files.items():
        assert isinstance(data.get("reviewed"), bool), code
        for action, phrases in data["actions"].items():
            assert action in instant.ACTIONS, (code, action)
            assert phrases, (code, action)
        for word, which in data.get("words", {}).get("screen", {}).items():
            assert which in monitors.WHICH or which.isdigit(), (code, word)
        for word, n in data.get("words", {}).get("number", {}).items():
            assert n in ("2", "3", "4"), (code, word)


def test_no_phrase_means_two_different_actions():
    seen: dict[str, str] = {}
    for pattern, action, target in reflex._patterns():
        key = pattern.pattern + "|" + target
        assert seen.setdefault(key, action) == action, f"{pattern.pattern!r} is both {seen[key]} and {action}"


def test_dry_run_plans_an_instant_action_without_moving_anything(monkeypatch, tmp_path):
    import sys
    from unittest.mock import Mock

    from flitli import live
    from flitli.config import load
    from flitli.live import Live

    monkeypatch.setattr(instant, "do", lambda *a, **k: pytest.fail("must not run in dry-run"))
    events = []
    lv = Live(load(None, provider="fake"), events.append, speak=False, cwd=str(tmp_path), dry_run=True)
    monkeypatch.setattr(live, "sys", Mock(wraps=sys, platform="win32"))
    lv.work(text="dusri screen pe le jao")
    plan = [e for e in events if e[0] == "show" and e[1].get("kind") == "plan"]
    assert plan and "instant move to screen other" in plan[0][1]["steps"][0]


def test_live_runs_instant_actions_and_hands_unknown_apps_to_the_agent(monkeypatch, tmp_path):
    import sys
    from unittest.mock import Mock

    from flitli import live
    from flitli.config import load
    from flitli.live import Live

    ran = []

    def fake_do(action, target=None, desk=None):
        ran.append((action, target))
        if action == "switch_to":
            return instant.Result(False, "spotify isn't open")
        return instant.Result(True, "Moved to screen 2", ms=3.0)

    monkeypatch.setattr(instant, "do", fake_do)
    monkeypatch.setattr(live, "sys", Mock(wraps=sys, platform="win32"))
    events = []
    lv = Live(load(None, provider="fake"), events.append, speak=False, cwd=str(tmp_path))
    assert lv._reflex("dusri screen pe le jao") is True
    assert events[-1][:3] == ("state", "done", "Moved to screen 2")
    assert lv._reflex("switch to spotify") is False  # not open: the agent opens it
    assert ran == [("move_to_screen", "other"), ("switch_to", "spotify")]


# ------------------------------------------------------------ the pointer and caption follow the monitor
def stage(screens):
    ranked = monitors.order(screens)
    left = min(m.left for m in ranked)
    top = min(m.top for m in ranked)
    return SimpleNamespace(left=left, top=top, width=max(m.left + m.width for m in ranked) - left,
                           height=max(m.top + m.height for m in ranked) - top, monitors=ranked)


def test_pointer_enters_on_the_monitor_of_its_target():
    from flitli.ui.pointer import entry_spot

    st = stage(LEFT)
    assert entry_spot(st, -1000, 500) == (-40.0, 1040.0)  # the left monitor's corner, not the right one's
    assert entry_spot(st, 1000, 500) == (2520.0, 1400.0)
    bare = SimpleNamespace(left=0, top=0, width=800, height=600, monitors=[])
    assert entry_spot(bare, 10, 10) == (760.0, 560.0)


def test_caption_stays_on_the_monitor_under_the_pointer():
    from flitli.ui.caption import dock_spot, pill_box

    st = stage(LEFT)  # canvas x 0..1920 is the left monitor, 1920.. the main one
    # pointer near the right edge of the left monitor: the pill flips left instead of straddling
    left, _ = pill_box(1900, 300, 200, 40, st.width, st.height, area=(0, 0, 1920, 1080))
    assert left + 200 <= 1920
    # docked at the top centre of the main monitor by default, of the pointer's monitor when known
    assert dock_spot(st, 200) == (1920 + (2560 - 200) / 2, 28)
    assert dock_spot(st, 200, (-960, 500)) == ((1920 - 200) / 2, 28)


def test_glow_frames_each_monitor():
    from flitli.ui.glow import glow_areas

    assert glow_areas(stage(LEFT)) == [(0, 0, 1920, 1080), (1920, 0, 2560, 1440)]
    assert glow_areas(SimpleNamespace(left=0, top=0, width=800, height=600)) == [(0, 0, 800, 600)]
