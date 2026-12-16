import threading
import time

from flitli.ui.demo import DemoLive, script

W, H = 1920, 1080
SHOW_KINDS = {"step", "click", "type", "key", "scroll", "wait"}


def test_script_is_ordered_and_valid():
    events = script(W, H)
    assert events and all(d >= 0 for d, _ in events)
    assert events[-1][1][:2] == ("state", "done")
    for _, ev in events:
        kind = ev[0]
        assert kind in ("point", "show", "state", "heard")
        if kind == "point":
            _, x, y, why, done = ev
            assert 0 <= x < W and 0 <= y < H
            assert isinstance(why, str) and isinstance(done, threading.Event)
        elif kind == "show":
            d = ev[1]
            assert d["kind"] in SHOW_KINDS
            if d["kind"] in ("click", "scroll"):
                assert 0 <= d["x"] < W and 0 <= d["y"] < H
            if d["kind"] == "type":
                assert d["text"] and d["shown"]
            if d["kind"] == "key":
                assert d["keys"]
        elif kind == "state":
            assert len(ev) == 4
        else:
            assert isinstance(ev[1], str)


def test_demo_runs_and_sets_done():
    got = []
    live = DemoLive(got.append, speed=1000)
    live.start_text("x")
    deadline = time.time() + 5
    while live.busy and time.time() < deadline:
        time.sleep(0.01)
    assert not live.busy
    assert got[-1][:2] == ("state", "done")
    assert all(e[4].is_set() for e in got if e[0] == "point")


def test_stop_halts_demo():
    got = []
    live = DemoLive(got.append, speed=1.0)
    live.start_audio(b"", 16000)
    assert live.busy
    live.stop()
    assert not live.busy
    n = len(got)
    time.sleep(0.2)
    assert len(got) == n
    assert got[-1][:2] == ("state", "idle")
