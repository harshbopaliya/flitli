from flitli.ui import pointer as p


def test_arrow_tip_and_height():
    pts = p.arrow_points(100, 50)
    assert pts[0] == 100 and pts[1] == 50  # the tip is the target point
    ys = pts[1::2]
    assert 20 <= max(ys) - min(ys) <= 24
    assert len(pts) % 2 == 0 and len(pts) >= 14


def test_arrow_scale_keeps_tip():
    big, small = p.arrow_points(10, 20, 1.0), p.arrow_points(10, 20, 0.85)
    assert small[:2] == [10, 20]
    assert (max(small[1::2]) - 20) < (max(big[1::2]) - 20)


def test_keycap_and_bubble_grow_with_text():
    assert p.keycap_size("Ctrl + Shift + S")[0] > p.keycap_size("Ctrl + S")[0]
    assert p.bubble_size("hello world")[0] > p.bubble_size("hi")[0]
    assert p.bubble_size("x" * 500)[0] == p.bubble_size("x" * 41)[0]  # only the tail is shown


def test_rounded_rect_inside_bounds():
    pts = p.rounded_rect_points(5, 5, 55, 25)
    xs, ys = pts[0::2], pts[1::2]
    assert min(xs) == 5 and max(xs) == 55 and min(ys) == 5 and max(ys) == 25


def test_chevron_direction():
    up, down = p.chevron_points(0, 0, True), p.chevron_points(0, 0, False)
    assert up[3] < up[1]  # apex above the ends
    assert down[3] > down[1]  # apex below the ends
