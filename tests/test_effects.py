import math

from flitli.ui import effects as fx


def test_ease():
    assert fx.ease_in_out(0) == 0 and fx.ease_in_out(1) == 1
    assert fx.ease_in_out(-5) == 0 and fx.ease_in_out(9) == 1
    assert abs(fx.ease_in_out(0.3) + fx.ease_in_out(0.7) - 1) < 1e-9
    vals = [fx.ease_in_out(i / 20) for i in range(21)]
    assert vals == sorted(vals)


def test_flight_endpoints_and_arc():
    s, e = (10.0, 300.0), (410.0, 300.0)
    assert fx.flight_point(s, e, 0) == s
    assert fx.flight_point(s, e, 1) == e
    assert fx.flight_point(s, e, 0.5)[1] < 300
    assert fx.flight_point(s, e, 0.5, lift=0)[1] == 300
    assert fx.flight_point(s, s, 0.5) == s


def test_heading():
    assert abs(fx.heading((0, 0), (100, 0), 0.5)) < 90
    assert abs(fx.heading((0, 0), (100, 0), 0.5, ) ) < 90
    assert fx.heading((5, 5), (5, 5), 0.5) == 0
    assert abs(fx.heading((0, 0), (0, 100), 0.5) - 90) < 60


def test_heading_straight_mid():
    h = fx.heading((0, 0), (1000, 0), 0.5)
    assert abs(h) < 1e-6
    assert fx.heading((0, 0), (0, 1000), 0.5) > 0


def test_flight_ms():
    assert fx.flight_ms((0, 0), (0, 0)) == 260
    assert fx.flight_ms((0, 0), (100, 0)) < fx.flight_ms((0, 0), (500, 0))
    assert fx.flight_ms((0, 0), (9999, 0)) == 700


def test_bob_and_wings():
    assert fx.bob(0) == 0
    assert all(abs(fx.bob(i / 10)) <= 3.0 for i in range(30))
    frames = {fx.wing_frame(i / 100) for i in range(100)}
    assert frames <= set(range(8)) and len(frames) > 1


def test_trail():
    tr = fx.Trail(life=1.0, most=3)
    tr.add(0, 0, 0.0)
    tr.add(2, 0, 0.1)
    assert len(tr.points(0.1)) == 1
    tr.add(10, 0, 0.2)
    pts = tr.points(0.5)
    assert pts[0][2] < pts[1][2] <= 1.0
    assert tr.points(1.1) == [(10, 0, 1.0 - 0.9)] or len(tr.points(1.1)) == 1
    assert tr.points(2.0) == []
    for i in range(10):
        tr.add(i * 10, 0, 3.0)
    assert len(tr.points(3.0)) == 3
    tr.clear()
    assert tr.points(3.0) == []


def test_ripple():
    assert fx.ripple(0) == (6, 1.0)
    r, a = fx.ripple(1)
    assert r == 28 and a == 0
    assert fx.ripple(0.5)[0] > 17
    assert fx.ripple(5) == fx.ripple(1)


def test_blend():
    assert fx.blend("#000000", "#ffffff", 0) == "#000000"
    assert fx.blend("#000000", "#ffffff", 1) == "#ffffff"
    assert fx.blend("#000000", "#ffffff", 0.5) in ("#7f7f7f", "#808080")
    assert fx.blend("#102030", "#ffffff", -3) == "#102030"


def test_glow_and_typing():
    vals = [fx.glow_alpha(i / 50) for i in range(100)]
    assert min(vals) >= 0.35 - 1e-9 and max(vals) <= 1.0 + 1e-9
    assert fx.typing_reveal("hello", 0) == ""
    assert fx.typing_reveal("hello", 0.05) == "he"
    assert fx.typing_reveal("hello", 99) == "hello"
    assert fx.typing_reveal("hello", -1) == ""
    assert math.isfinite(fx.glow_alpha(0))


def test_gem_is_a_diamond_around_its_centre():
    pts = fx.gem_points(50, 40, 4)
    xs, ys = pts[0::2], pts[1::2]
    assert len(pts) == 8
    assert abs(sum(xs) / 4 - 50) < 1e-6 and abs(sum(ys) / 4 - 40) < 1e-6
    assert max(ys) - min(ys) > max(xs) - min(xs)  # taller than wide, like a cut gem


def test_gem_colours_cycle_and_start_with_the_arrows_pink():
    assert fx.gem_color(0) == fx.GEM_COLORS[0] == "#ef5c8f"
    assert fx.gem_color(len(fx.GEM_COLORS)) == fx.gem_color(0)
    assert all(0.55 <= fx.twinkle(t / 10, i) <= 1.0 for t in range(20) for i in range(6))


def test_burst_flies_out_and_shrinks():
    start, mid, end = fx.burst(0.0), fx.burst(0.5), fx.burst(1.0)
    assert len(start) == 6 and all(abs(dx) < 1e-9 and abs(dy) < 1e-9 for dx, dy, _ in start)
    assert all(m[2] > e[2] for m, e in zip(mid, end)) and end[0][2] == 0
    assert max(abs(dy) for _, dy, _ in end) == 26.0


def test_park_spot_sits_in_the_upper_middle_of_a_window():
    x, y = fx.park_spot((100, 50, 800, 600))
    assert x == 500 and y == 50 + 210
    assert fx.park_spot((0, 0, 1920, 1080)) == (960, 220.0)  # capped on tall windows


def test_working_sparkles_stay_near_and_keep_twinkling():
    sizes = []
    for k in range(60):
        dust = fx.sparkles(k / 20)
        assert len(dust) == 10
        assert all(math.hypot(dx, dy) < 62 and 0 <= size <= 8 for dx, dy, size in dust)
        assert any(size > 5 for _, _, size in dust)  # never all gone at once
        sizes.append(dust[0][2])
    assert min(sizes) < 1 and max(sizes) > 7
    assert len(fx.star_points(0, 0, 5)) == 16
