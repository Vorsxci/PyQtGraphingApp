"""Read Excel workbooks (.xlsx / .xlsm / .xls) without Qt and without ever
writing to them.

Each sheet is turned into CSV-style text lines, so everything the app already
does for CSV files works on a sheet unchanged: plain tables load directly,
and instrument exports with notes above the data go through
:mod:`table_finder` and the import dialog. Cell values are the ones Excel last
saved (formula results, not formulas).
"""

from __future__ import annotations

import datetime as dt
import io
import math
from pathlib import Path

#: Extensions opened as workbooks. .xls (Excel 97-2003) needs xlrd.
EXCEL_EXTENSIONS = (".xlsx", ".xlsm", ".xltx", ".xltm", ".xls")

SHEET_PREFIX = "sheet:"


def is_excel_path(path: str | Path) -> bool:
    return str(path).lower().endswith(EXCEL_EXTENSIONS)


def part_for(sheet: str) -> str:
    """The ``Dataset.part`` value that remembers which sheet a table came from."""
    return SHEET_PREFIX + sheet


def sheet_of(part: str | None) -> str | None:
    if part and part.startswith(SHEET_PREFIX):
        return part[len(SHEET_PREFIX):]
    return None


def _engine(path: Path) -> str:
    return "xlrd" if path.suffix.lower() == ".xls" else "openpyxl"


def read_workbook(path: str | Path) -> dict[str, list[str]]:
    """Every sheet of the workbook as CSV text lines, in workbook order."""
    import pandas as pd

    path = Path(path)
    # read the bytes ourselves: works while Excel has the file open, and the
    # file is opened read-only so it can never be changed
    data = io.BytesIO(path.read_bytes())
    sheets = pd.read_excel(data, sheet_name=None, header=None, dtype=object,
                           engine=_engine(path), keep_default_na=False, na_filter=False)
    return {str(name): _to_lines(df) for name, df in sheets.items()}


def sheet_names(path: str | Path) -> list[str]:
    return list(read_workbook(path))


def sheet_lines(path: str | Path, sheet: str | None = None) -> list[str]:
    """The lines of one sheet (the first sheet when ``sheet`` is None)."""
    book = read_workbook(path)
    if not book:
        raise ValueError(f"{Path(path).name} has no sheets.")
    if sheet is None:
        return next(iter(book.values()))
    if sheet not in book:
        raise KeyError(f"{Path(path).name} has no sheet named {sheet!r} any more.")
    return book[sheet]


def data_sheets(book: dict[str, list[str]]) -> list[str]:
    """Sheets that hold anything (empty 'Sheet2'-style tabs are left out)."""
    return [name for name, lines in book.items() if any(ln.strip(",") for ln in lines)]


def _to_lines(df) -> list[str]:
    rows = [[_cell_text(v) for v in row] for row in df.itertuples(index=False, name=None)]
    # trim empty trailing rows and columns
    while rows and not any(rows[-1]):
        rows.pop()
    width = max((max((i + 1 for i, c in enumerate(r) if c), default=0) for r in rows), default=0)
    # every filled cell is quoted, so a ';' or tab inside a cell can never make
    # the delimiter guess (table_finder) split the sheet on anything but ','
    return [",".join(_quote(c) for c in r[:width]) for r in rows]


def _quote(cell: str) -> str:
    return '"' + cell.replace('"', '""') + '"' if cell else ""


def _cell_text(v) -> str:
    """A cell as the text a CSV export would hold, keeping full precision."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float):
        if math.isnan(v):
            return ""
        if v.is_integer() and abs(v) < 1e15:
            return str(int(v))
        return repr(v)
    if isinstance(v, int):
        return str(v)
    if isinstance(v, dt.datetime):
        if v.time() == dt.time(0):
            return v.date().isoformat()
        return v.isoformat(sep=" ", timespec="seconds" if not v.microsecond else "auto")
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, dt.time):
        return v.isoformat(timespec="seconds" if not v.microsecond else "auto")
    if isinstance(v, dt.timedelta):
        secs = v.total_seconds()
        h, rem = divmod(int(secs), 3600)
        m, s = divmod(rem, 60)
        return f"{h}:{m:02d}:{s:02d}"
    text = str(v)
    if hasattr(v, "isoformat") and text.startswith("NaT"):
        return ""
    return text.replace("\r\n", " ").replace("\n", " ").strip()
