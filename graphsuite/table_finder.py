"""Find the data table inside "CSV" files that are not plain tables (no Qt here).

Lab instruments (plate readers, spectrophotometers, qPCR machines, loggers...)
often export a ``.csv`` that starts with instrument settings, a date, user
names, and so on, and only then the actual table, sometimes followed by more
notes or even a second table. :func:`find_tables` scans the file line by line
and returns every block that looks like a table: a header row followed by rows
that are mostly numbers and have a consistent number of columns. Everything
else is ignored.

A :class:`TableRegion` says which lines to read (0-based line numbers in the
file). It is small and JSON-friendly so a dataset can remember where its table
came from and reload the same region later.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import asdict, dataclass
from pathlib import Path

import pandas as pd

DELIMITERS = (",", ";", "\t", "|")
MIN_DATA_ROWS = 2
_TIME_RE = re.compile(r"^-?\d{1,3}(:\d{1,2}){1,2}(\.\d+)?$")  # 0:05:00, 12:30
_NUM_RE = re.compile(r"^[-+]?(\d+([.,]\d*)?|[.,]\d+)([eE][-+]?\d+)?%?$")
_MISSING = {"", "na", "n/a", "nan", "-", "--", "?", "ovrflw", "overflow", "#n/a", "null"}


@dataclass
class TableRegion:
    """Where a table sits in the file. Line numbers are 0-based."""

    header_row: int | None  # None: no header line, columns get generic names
    first_row: int  # first data line
    last_row: int  # last data line (inclusive)
    n_cols: int
    sep: str = ","

    @property
    def n_rows(self) -> int:
        return self.last_row - self.first_row + 1

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> TableRegion:
        return cls(header_row=d.get("header_row"), first_row=int(d["first_row"]),
                   last_row=int(d["last_row"]), n_cols=int(d["n_cols"]), sep=d.get("sep", ","))

    def describe(self) -> str:
        head = f"header on line {self.header_row + 1}" if self.header_row is not None else "no header"
        return (f"{self.n_rows} rows × {self.n_cols} columns, "
                f"lines {self.first_row + 1}–{self.last_row + 1} ({head})")


# -- reading -------------------------------------------------------------------


def read_lines(path: str | Path) -> list[str]:
    """The file's lines, decoded leniently (instrument files are not always UTF-8)."""
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig",):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("cp1252", errors="replace")
    return text.splitlines()


def split_lines(lines: list[str], sep: str) -> list[list[str]]:
    rows = list(csv.reader(lines, delimiter=sep))
    # csv.reader yields nothing for blank lines in some versions; keep line numbers aligned
    if len(rows) != len(lines):
        rows = [next(csv.reader([ln], delimiter=sep), []) for ln in lines]
    return [[c.strip() for c in r] for r in rows]


def guess_delimiter(lines: list[str]) -> str:
    """The delimiter that gives the longest run of lines with the same number of
    fields (2 or more). Metadata lines don't fool it the way csv.Sniffer can be."""
    best, best_score = ",", -1
    sample = lines[:2000]
    for sep in DELIMITERS:
        widths = [_width(r) for r in split_lines(sample, sep)]
        score = run = 0
        prev = None
        for w in widths:
            if w >= 2 and w == prev:
                run += 1
            else:
                run = 1 if w >= 2 else 0
            prev = w
            score = max(score, run * w)
        if score > best_score:
            best, best_score = sep, score
    return best


def _width(row: list[str]) -> int:
    """Number of fields up to the last non-empty one (trailing commas are padding)."""
    n = len(row)
    while n and not row[n - 1]:
        n -= 1
    return n


def _is_number(cell: str) -> bool:
    c = cell.replace(" ", "")
    return bool(_NUM_RE.match(c) or _TIME_RE.match(c))


def _is_missing(cell: str) -> bool:
    return cell.strip().lower() in _MISSING


def _is_data_row(row: list[str], width: int) -> bool:
    """Mostly numbers (text labels in a column or two are fine)."""
    cells = [c for c in row[:width] if not _is_missing(c)]
    if not cells:
        return False
    nums = sum(_is_number(c) for c in cells)
    return nums >= 1 and nums / len(cells) >= 0.5


def _is_header_row(row: list[str], width: int) -> bool:
    cells = [c for c in row[:width] if c]
    if len(cells) < max(1, (width + 1) // 2):
        return False
    return sum(not _is_number(c) for c in cells) / len(cells) >= 0.5


# -- finding tables ------------------------------------------------------------


def find_tables(lines: list[str], sep: str | None = None) -> list[TableRegion]:
    """Every table-like block in ``lines``, largest first."""
    sep = sep or guess_delimiter(lines)
    rows = split_lines(lines, sep)
    widths = [_width(r) for r in rows]
    found: list[TableRegion] = []
    i, n = 0, len(rows)
    while i < n:
        w = widths[i]
        if w < 2 or not _is_data_row(rows[i], w):
            i += 1
            continue
        # a run of data rows; rows may be a little shorter (missing trailing values)
        start, width = i, w
        j = i + 1
        while j < n and widths[j] >= 1 and widths[j] <= width and _is_data_row(rows[j], width) \
                and widths[j] >= max(1, width // 2):
            j += 1
        # a slightly wider row right at the start means we picked a short first row
        end = j - 1
        if end - start + 1 >= MIN_DATA_ROWS:
            width = max(widths[start:end + 1])
            header = start - 1 if start > 0 and widths[start - 1] >= 2 \
                and widths[start - 1] <= width + 1 and _is_header_row(rows[start - 1], width) else None
            if header is not None:
                width = max(width, widths[header])
            found.append(TableRegion(header, start, end, width, sep))
        i = j
    found.sort(key=lambda r: (r.n_rows * r.n_cols, r.header_row is not None), reverse=True)
    return found


def is_plain_table(lines: list[str], region: TableRegion) -> bool:
    """True if the file is just this table (header on the first line, nothing
    but blank lines after it), i.e. an ordinary CSV."""
    if region.header_row != 0 or region.first_row != 1:
        return False
    rest = lines[region.last_row + 1:]
    return all(not ln.strip(" \t,;|") for ln in rest)


def extend_region(lines: list[str], header_row: int | None, first_row: int,
                  sep: str | None = None) -> TableRegion:
    """The table that starts at ``first_row`` (used when the user picks the rows
    by hand, and to reload a dataset whose file gained or lost rows)."""
    sep = sep or guess_delimiter(lines)
    rows = split_lines(lines, sep)
    if not 0 <= first_row < len(rows):
        raise ValueError(f"Line {first_row + 1} is past the end of the file.")
    width = _width(rows[header_row]) if header_row is not None else 0
    width = max(width, _width(rows[first_row]))
    if width < 1:
        raise ValueError(f"Line {first_row + 1} is empty.")
    end = first_row
    while end + 1 < len(rows) and 1 <= _width(rows[end + 1]) <= width \
            and _is_data_row(rows[end + 1], width):
        end += 1
    return TableRegion(header_row, first_row, end, width, sep)


def read_region(lines: list[str], region: TableRegion) -> pd.DataFrame:
    """Load the lines of ``region`` into a DataFrame with pandas' usual type
    inference (numbers become numbers, ``#N/A``-style gaps become NaN)."""
    rows = split_lines(lines, region.sep)
    w = region.n_cols
    if region.header_row is not None:
        names = (rows[region.header_row] + [""] * w)[:w]
    else:
        names = [""] * w
    seen: dict[str, int] = {}
    header = []
    for k, name in enumerate(names):
        name = name or f"Column {k + 1}"
        if name in seen:
            seen[name] += 1
            name = f"{name} ({seen[name]})"
        else:
            seen[name] = 1
        header.append(name)
    body = [(r + [""] * w)[:w] for r in rows[region.first_row:region.last_row + 1]]
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    writer.writerows(body)
    buf.seek(0)
    df = pd.read_csv(buf, na_values=["OVRFLW", "Overflow", "?", "-", "--", "n/a", "N/A"])
    # decimal commas ("1,5") from European-locale instruments with ';' delimiters
    if region.sep != ",":
        for col in df.columns:
            if not pd.api.types.is_numeric_dtype(df[col]):
                conv = pd.to_numeric(df[col].astype(str).str.replace(",", ".", regex=False)
                                     .where(df[col].notna()), errors="coerce")
                if conv.notna().sum() and conv.notna().sum() == df[col].notna().sum():
                    df[col] = conv
    df = _times_to_minutes(df)
    # drop fully empty padding columns that have no name
    for col in list(df.columns):
        if str(col).startswith("Column ") and df[col].isna().all():
            df = df.drop(columns=col)
    df.columns = [str(c).strip() for c in df.columns]
    return df


_HMS_RE = re.compile(r"^\d{1,3}:\d{2}:\d{2}(\.\d+)?$")


def _times_to_minutes(df: pd.DataFrame) -> pd.DataFrame:
    """Kinetic reads label rows "0:10:00" (h:mm:ss). Turn such a column into
    minutes so it can be an X axis; the name says so, e.g. "Time (min)"."""
    renames = {}
    for col in df.columns:
        if pd.api.types.is_numeric_dtype(df[col]):
            continue
        vals = df[col].dropna().astype(str).str.strip()
        if vals.empty or not vals.map(lambda v: bool(_HMS_RE.match(v))).all():
            continue
        parts = df[col].astype(str).str.strip().str.split(":", expand=True)
        minutes = (pd.to_numeric(parts[0], errors="coerce") * 60
                   + pd.to_numeric(parts[1], errors="coerce")
                   + pd.to_numeric(parts[2], errors="coerce") / 60)
        df[col] = minutes.where(df[col].notna()).round(6)
        renames[col] = f"{col} (min)"
    return df.rename(columns=renames)


def best_region(lines: list[str]) -> TableRegion | None:
    tables = find_tables(lines)
    return tables[0] if tables else None
