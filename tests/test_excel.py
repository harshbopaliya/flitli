"""Writing cells straight into Excel, and never saying "done" for work that did
not happen. A fake Excel stands in: no Office, no network."""

from __future__ import annotations

import asyncio
import re

import pytest

from flitli.hands import excel
from flitli.hands.agent import DoAgent, Hooks, parse, system_prompt
from flitli.llm.fake import Fake


class Busy(Exception):
    hresult = -2147418111


class Range:
    def __init__(self, sheet, place):
        a, _, b = place.partition(":")
        self.sheet, (self.r, self.c), (self.r2, self.c2) = sheet, excel.corner(a), excel.corner(b or a)

    @property
    def Value2(self):
        rows = tuple(tuple(self.sheet.cells.get((r, c)) for c in range(self.c, self.c2 + 1)) for r in range(self.r, self.r2 + 1))
        return rows[0][0] if len(rows) == len(rows[0]) == 1 else rows

    @Value2.setter
    def Value2(self, v):
        if self.sheet.deaf:
            return
        assert self.r == self.r2  # Excel takes a flat list for one row
        for i, x in enumerate(v if isinstance(v, tuple) else (v,)):
            self.sheet.cells[(self.r, self.c + i)] = x

    def Select(self):
        self.sheet.selected = (self.r, self.c)


class Count:
    def __init__(self, n):
        self.Count = n


class Sheet:
    Name = "Sheet1"

    def __init__(self):
        self.cells, self.deaf, self.selected = {}, False, None

    def Range(self, place):
        return Range(self, place)

    @property
    def UsedRange(self):
        used = Count(0)
        rows, cols = [r for r, _ in self.cells] or [1], [c for _, c in self.cells] or [1]
        used.Row, used.Column = min(rows), min(cols)
        used.Rows, used.Columns = Count(max(rows) - min(rows) + 1), Count(max(cols) - min(cols) + 1)
        return used


class Excel:
    def __init__(self, books=1, busy=0):
        self.ActiveSheet, self.busy, self.books = Sheet(), busy, books
        self.ActiveWorkbook = type("Book", (), {"Name": "Book1"})()

    @property
    def Workbooks(self):
        if self.busy:
            self.busy -= 1
            raise Busy()
        me = self

        class Books:
            Count = me.books

            def Add(self):
                me.books += 1
                me.ActiveSheet = Sheet()

        return Books()


ONE_TO_TEN = "\n".join(str(i) for i in range(1, 11)) + "\n"


def test_one_to_ten_goes_down_the_column_and_is_checked():
    app = Excel()
    out = excel.run('"A1"', ONE_TO_TEN, lambda q: False, connect=lambda start: app)
    assert out.startswith("wrote 10 cells in A1:A10") and "Not saved" in out
    assert [app.ActiveSheet.cells[(r, 1)] for r in range(1, 11)] == list(range(1, 11))
    assert excel.run("read", None, None, connect=lambda start: app).endswith("cells from A1:\n" + ONE_TO_TEN.strip())


def test_what_is_already_there_is_kept_unless_they_say_yes():
    app = Excel()
    app.ActiveSheet.cells[(1, 1)] = "salary"
    asked = []
    out = excel.run('"A1"', "1\n2", lambda q: asked.append(q) or False, connect=lambda start: app)
    assert out.startswith("nothing was written") and "salary" in asked[0] and app.ActiveSheet.cells == {(1, 1): "salary"}
    assert excel.run('"A1"', "1\n2", lambda q: True, connect=lambda start: app).startswith("wrote 2")


def test_cells_excel_did_not_take_are_an_error():
    app = Excel()
    app.ActiveSheet.deaf = True
    assert excel.run('"A1"', "1", lambda q: False, connect=lambda start: app).startswith("error: Excel did not take 1")


def test_a_new_workbook_leaves_the_open_one_alone():
    app = Excel()
    old = app.ActiveSheet
    assert excel.run('new "B2"', "x\ty", lambda q: False, connect=lambda start: app).startswith("wrote 2 cells in B2:C2")
    assert old.cells == {} and app.books == 2


def test_a_busy_excel_is_waited_for_then_explained(monkeypatch):
    monkeypatch.setattr(excel, "RETRY_S", 0)
    slow = Excel(busy=3)
    assert excel.run('"A1"', "1", lambda q: False, connect=lambda start: slow).startswith("wrote 1")
    stuck = Excel(busy=99)
    assert "Excel is busy" in excel.run('"A1"', "1", lambda q: False, connect=lambda start: stuck)


@pytest.mark.parametrize("text,want", [("5", 5), ("2.5", 2.5), ("-3", -3), ("09876543210", "'09876543210"),
                                       ("1234567890123456", "'1234567890123456"), ("=SUM(A1:A3)", "=SUM(A1:A3)"),
                                       ("+cmd", "'+cmd"), ("એક", "એક"), ("", None)])
def test_values(text, want):
    assert excel.value(text) == want


@pytest.mark.parametrize("text", ['=WEBSERVICE("http://x")', "=cmd|'/c calc'!A1", '=HYPERLINK("http://x")'])
def test_formulas_that_reach_outside_are_refused(text):
    assert excel.run('"A1"', text, lambda q: True, connect=lambda start: Excel()).startswith("error: that formula")


def test_columns_and_corners():
    assert [excel.column(n) for n in (1, 26, 27, 702, 703)] == ["A", "Z", "AA", "ZZ", "AAA"]
    assert excel.corner("$AA$10") == (10, 27)
    assert excel.run('"hello"', "1", lambda q: True, connect=lambda start: Excel()).startswith("error:")


def test_the_action_is_read_with_its_rows_and_offered_only_with_excel():
    a, = parse('excel new "A1" <<EOF\n1\ta\nEOF')
    assert (a.verb, a.arg, a.body) == ("excel", 'new "A1"', "1\ta\n")
    assert parse("excel read")[0].body is None
    assert "excel read" not in system_prompt("en", {}, False, "", ".")


# ------------------------------------------------------------ no false "done"
def work(tmp_path, *replies, confirm=lambda q: False):
    said, model = [], Fake(replies=list(replies))
    agent = DoAgent(model, Hooks(confirm=confirm, say=said.append), str(tmp_path / "data"), "en", cwd=str(tmp_path))
    return asyncio.run(agent.run("do it")), said, model


def test_giving_up_without_trying_is_sent_back_once(tmp_path):
    out, said, model = work(tmp_path, "I can't access the sheet.", 'done "I can\'t access the sheet."',
                            'write "a.txt" <<EOF\nx\nEOF\ndone "Made a.txt."')
    assert out.done and out.summary == "Made a.txt." and (tmp_path / "a.txt").exists()
    assert not any("can't" in s for s in said)
    assert "Nothing was done yet" in model.seen[2][-1].content


def test_cannot_is_not_reported_as_done(tmp_path):
    out, said, _ = work(tmp_path, 'cannot "No sheet is open."', 'cannot "No sheet is open."')
    assert not out.done and out.summary == "No sheet is open." and said == ["No sheet is open."]


def test_done_beside_a_failed_action_is_held_back(tmp_path):
    out, said, model = work(tmp_path, 'excel "nowhere" <<EOF\n1\nEOF\ndone "Written."', 'cannot "That is not a cell."')
    assert not out.done and "Written." not in said
    assert re.search(r"^\[2\] done was not said", model.seen[1][-1].content, re.M)


def test_off_windows_nothing_is_said_to_be_written(monkeypatch):
    monkeypatch.setattr(excel.sys, "platform", "linux")
    out = excel.run('"A1"', "1", lambda q: False)
    assert out.startswith("nothing was written: excel works on Windows only")


def test_a_plain_answer_needs_no_action(tmp_path):
    out, said, model = work(tmp_path, 'done "Gandhinagar."')
    assert out.done and said == ["Gandhinagar."] and len(model.seen) == 1
