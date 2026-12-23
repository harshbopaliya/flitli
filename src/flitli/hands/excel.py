"""Excel, directly: read the open sheet and write cells, through Excel's own
COM interface. No clicking and no screenshot, in the window the person is
looking at, so they see the cells fill in.

    excel read               the open sheet: its name, what is selected, its cells
    excel "A1" <<EOF         write rows from A1; cells in a row are separated by a tab
    excel new "A1" <<EOF     the same in a new workbook

Cells that already hold something are only replaced after the person says yes.
What was written is read back, so "done" is never said for cells Excel did
not take. Nothing is saved: saving stays the person's choice."""

from __future__ import annotations

import re
import sys
import threading
import time
from typing import Callable

from .. import languages

BUSY = (-2147418111, -2146777998, -2147417846)  # Excel refuses calls while a cell is being edited or a box is open
TRIES, RETRY_S = 8, 0.35
MAX_ROWS, MAX_COLS = 60, 20  # most cells shown by read
MAX_CELLS = 20000
MAX_NEW_ROWS = 3000
WAIT_S = 45.0
ASK_S = 95.0  # and longer when the person may be asked first
UNSAFE = re.compile(r"WEBSERVICE|FILTERXML|\bCALL\s*\(|REGISTER|\bEXEC\s*\(|HYPERLINK|\|.*!", re.I)  # formulas that reach outside
NUMBER = re.compile(r"-?(?:0|[1-9]\d{0,14})(?:\.\d+)?")


# What Flitli itself wrote: (workbook, sheet, row, column) -> value. It may change that without asking.
_ours: dict[tuple, object] = {}


class ExcelError(RuntimeError):
    """A plain sentence for the model."""


def column(n: int) -> str:
    """1 -> A, 27 -> AA."""
    out = ""
    while n:
        n, r = divmod(n - 1, 26)
        out = chr(65 + r) + out
    return out


def corner(cell: str) -> tuple[int, int]:
    """"B3" -> (3, 2): row and column."""
    m = re.fullmatch(r"\$?([A-Za-z]{1,3})\$?(\d{1,7})", (cell or "").split(":")[0].strip())
    if not m:
        raise ExcelError(f"{cell!r} is not a cell; use one like A1")
    col = 0
    for ch in m[1].upper():
        col = col * 26 + ord(ch) - 64
    if col > 16384 or not 1 <= int(m[2]) <= 1048576:
        raise ExcelError(f"{cell!r} is outside the sheet")
    return int(m[2]), col


def value(text: str):
    """What Excel is given: numbers as numbers, formulas as they are, and long
    or zero-led numbers (phones, PIN codes) as text."""
    t = text.strip()
    if not t:
        return None
    if t.startswith("="):
        if UNSAFE.search(t):
            raise ExcelError("that formula reaches outside the sheet, so it was not written")
        return t
    if NUMBER.fullmatch(t):
        return float(t) if "." in t else int(t)
    if t[0] in "+-@" or t.isdigit():
        return "'" + t
    return t


def rows_of(body: str) -> list[list]:
    rows = [[value(c) for c in line.split("\t")] for line in (body or "").strip("\n").split("\n")]
    wide = max(len(r) for r in rows)
    if not any(v is not None for r in rows for v in r):
        raise ExcelError("no cells were given")
    if wide * len(rows) > MAX_CELLS or len(rows) > MAX_NEW_ROWS:
        raise ExcelError("that is too many cells at once")
    return [r + [None] * (wide - len(r)) for r in rows]


def grid(cells) -> list[list]:
    """A range's Value2 as rows, also for one cell."""
    if isinstance(cells, (tuple, list)):
        return [list(r) if isinstance(r, (tuple, list)) else [r] for r in cells]
    return [[cells]]


def show(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return " ".join(str(v).split())[:80]


def _patient(fn: Callable, sleep: Callable[[float], None] = time.sleep):
    for left in range(TRIES - 1, -1, -1):
        try:
            return fn()
        except ExcelError:
            raise
        except Exception as exc:
            code = getattr(exc, "hresult", None) or (exc.args[0] if exc.args else None)
            if code not in BUSY:
                raise
            if not left:
                raise ExcelError("Excel is busy: a cell is being edited or a box is open. Close it, then try again.") from None
            sleep(RETRY_S)


def read(app) -> str:
    sheet = app.ActiveSheet if app is not None and app.Workbooks.Count else None
    if sheet is None:
        return "no workbook is open in Excel"
    used = sheet.UsedRange
    top, left = int(used.Row), int(used.Column)
    height, width = int(used.Rows.Count), int(used.Columns.Count)
    h, w = min(height, MAX_ROWS), min(width, MAX_COLS)
    cells = grid(sheet.Range(f"{column(left)}{top}:{column(left + w - 1)}{top + h - 1}").Value2)
    where = f'"{app.ActiveWorkbook.Name}", sheet "{sheet.Name}"'
    if not any(v is not None for r in cells for v in r) and height <= MAX_ROWS and width <= MAX_COLS:
        return f"{where}: empty"
    text = "\n".join("\t".join(show(v) for v in r) for r in cells)
    more = f"\n(only the first {h} of {height} rows and {w} of {width} columns)" if (h, w) != (height, width) else ""
    return f"{where}, cells from {column(left)}{top}:\n{text}{more}"


def write(app, cell: str, body: str, new: bool = False, confirm: Callable[[str], bool] = lambda q: False,
          language: str = "") -> str:
    rows = rows_of(body)
    top, left = corner(cell or "A1")
    if new or not app.Workbooks.Count:
        app.Workbooks.Add()
    sheet = app.ActiveSheet
    place = f"{column(left)}{top}:{column(left + len(rows[0]) - 1)}{top + len(rows) - 1}"
    target = sheet.Range(place)
    sheet_key = (app.ActiveWorkbook.Name, sheet.Name)
    old = [v for i, r in enumerate(grid(target.Value2)) for j, v in enumerate(r)
           if v is not None and _ours.get((*sheet_key, top + i, left + j)) != v]
    if old:
        kept = ", ".join(show(v) for v in old[:5])
        if not confirm(f"{languages.replace_question(place, app.ActiveWorkbook.Name, language)}\n  {kept}"):
            return f"nothing was written: {place} already holds {kept}, and the user did not say to replace it. Use empty cells."
    for i, r in enumerate(rows):  # a row at a time: COM takes a flat list, not a table
        line = sheet.Range(f"{column(left)}{top + i}:{column(left + len(r) - 1)}{top + i}")
        line.Value2 = tuple(r) if len(r) > 1 else r[0]
    target.Select()
    back = grid(sheet.Range(place).Value2)
    missing = sum(1 for r, b in zip(rows, back) for v, got in zip(r, b) if v is not None and got is None
                  and not str(v).startswith("="))
    if missing:
        raise ExcelError(f"Excel did not take {missing} of the cells in {place}")
    _ours.update({(*sheet_key, top + i, left + j): v for i, r in enumerate(back) for j, v in enumerate(r)})
    count = sum(v is not None for r in rows for v in r)
    return f'wrote {count} cells in {place} of "{app.ActiveWorkbook.Name}", sheet "{sheet.Name}", and checked them. Not saved.'


def _app(start: bool):  # pragma: no cover - needs Excel
    import comtypes.client

    try:
        app = comtypes.client.GetActiveObject("Excel.Application", dynamic=True)
    except OSError:
        if not start:
            return None
        try:
            app = comtypes.client.CreateObject("Excel.Application", dynamic=True)
        except OSError:
            raise ExcelError("Excel is not installed on this computer") from None
        app.UserControl = True  # it stays open when Flitli lets go of it
    if start:
        app.Visible = True
    return app


def run(arg: str, body: str | None, confirm: Callable[[str], bool], connect: Callable = _app,
        language: str = "") -> str:
    """One `excel` action; returns a line for the model, never raises."""
    words = arg.replace('"', " ").replace("'", " ").split()
    reading = body is None
    if reading and words and words[0].lower() != "read":
        return 'excel takes: read, or a cell and the rows to write, e.g. excel "A1" <<EOF'
    if connect is _app and sys.platform != "win32":
        return "nothing was written: excel works on Windows only; make a file instead"
    new = bool(words) and words[0].lower() == "new"
    cell = next((w for w in words if w.lower() not in ("new", "read", "write")), "A1")
    out: list[str] = []

    def work() -> None:  # COM belongs to the thread that uses it
        try:
            if connect is _app:  # pragma: no cover - needs Excel
                import comtypes

                comtypes.CoInitialize()
            app = _patient(lambda: connect(not reading))
            out.append(_patient(lambda: read(app)) if reading else _write_once(app))
        except ExcelError as exc:
            out.append(f"error: {exc}")
        except Exception as exc:
            code = getattr(exc, "hresult", None)
            out.append("error: Excel is busy: a cell is being edited or a box is open. Look with excel read before trying again."
                       if code in BUSY else f"error: Excel: {str(exc)[:200]}")

    def _write_once(app) -> str:
        _patient(lambda: app.Workbooks.Count)  # wait until it answers, so a retry never writes twice
        return write(app, cell, body or "", new, confirm, language)

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(WAIT_S if reading else WAIT_S + ASK_S)
    return out[0] if out else "error: Excel did not answer"
