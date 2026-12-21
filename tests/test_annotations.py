from types import SimpleNamespace

from flitli.ui.annotations import AnnotationBoard


def test_drawing_rejects_queued_audio_and_hotkey_only_closes_board():
    from flitli.overlay import Overlay
    events = []
    board = SimpleNamespace(win=SimpleNamespace(winfo_viewable=lambda: True),
                            close=lambda: events.append("closed"))
    app = SimpleNamespace(annotation=board, live=SimpleNamespace(busy=False), always_listen=True)
    stream = SimpleNamespace(cancel=lambda: events.append("cancelled"))
    Overlay._ear_heard(app, bytes(1600), stream)
    Overlay._activate(app)
    assert events == ["cancelled", "closed"]


class Canvas:
    def __init__(self):
        self.lines = {}
        self.deleted = []
    def create_line(self, *points, **options):
        item = len(self.lines) + 1
        self.lines[item] = (points, options)
        return item
    def coords(self, item, *points):
        self.lines[item] = (points, self.lines[item][1])
    def delete(self, item):
        self.deleted.append(item)


def test_marks_undo_clear_and_arrow_geometry():
    board = AnnotationBoard.__new__(AnnotationBoard)
    board.canvas = Canvas()
    board.items = []
    board.current = None
    a, b, c = (SimpleNamespace(x=x, y=y) for x, y in ((1, 2), (3, 4), (5, 6)))
    board.mode = 'arrow'
    board.start(a); board.move(b); board.finish(c)
    assert board.canvas.lines[1][0] == (1, 2, 5, 6)
    assert board.canvas.lines[1][1]['arrow'] == 'last'
    board.mode = 'pen'
    board.start(a); board.finish(b)
    board.undo()
    assert board.canvas.deleted == [2]
    board.clear()
    assert board.canvas.deleted == [2, 1]
    assert board.items == []
