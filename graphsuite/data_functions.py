"""Functions for the Data sheet (no Qt here), like a simple Excel "=".

A function is a live *recipe* that writes into the table:

* ``mode="total"`` (the usual one): one value, e.g. "E8 = Average of B2:B7",
  written into a single cell (``name`` column, row ``cell``).
* ``mode="row"``: one value per row, e.g. "Mean = Average of S1..S3" for each
  row of the range, written down column ``name``.

Recipes are recomputed whenever the table changes, so editing a value updates
every result and every graph that uses it.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np
import pandas as pd

# label -> (short name used for default column names, row-wise reducer)
FUNCTIONS: dict[str, tuple[str, callable]] = {
    "Average": ("Mean", lambda v: v.mean(axis=1)),
    "Standard deviation": ("stdev", lambda v: v.std(axis=1, ddof=1)),
    "Standard error (SEM)": ("SEM", lambda v: v.std(axis=1, ddof=1) / np.sqrt(v.count(axis=1))),
    "Median": ("Median", lambda v: v.median(axis=1)),
    "Min": ("Min", lambda v: v.min(axis=1)),
    "Max": ("Max", lambda v: v.max(axis=1)),
    "Sum": ("Sum", lambda v: v.sum(axis=1, min_count=1)),
    "Count": ("Count", lambda v: v.count(axis=1)),
}


@dataclass
class ColumnFunction:
    name: str  # the column it fills
    func: str  # a key of FUNCTIONS
    columns: list[str] = field(default_factory=list)
    rows: list[int] | None = None  # [first, last] (0-based, inclusive) for a cell range; None = all rows
    mode: str = "row"  # "row": one result per row; "total": one result for the whole range
    cell: int | None = None  # "total": the row the result goes in (None: the range's first row)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "ColumnFunction":
        rows = d.get("rows")
        cell = d.get("cell")
        return cls(name=d["name"], func=d["func"], columns=list(d.get("columns", [])),
                   rows=[int(rows[0]), int(rows[1])] if rows else None, mode=d.get("mode", "row"),
                   cell=None if cell is None else int(cell))

    def result_rows(self, n_rows: int) -> list[int]:
        """The rows this function writes into."""
        if self.mode == "total":
            r = self.cell if self.cell is not None else (self.rows[0] if self.rows else 0)
            return [r] if 0 <= r < n_rows else []
        if self.rows:
            return list(range(max(0, self.rows[0]), min(n_rows - 1, self.rows[1]) + 1))
        return list(range(n_rows))

    def describe(self, all_columns: list[str] | None = None) -> str:
        if all_columns and self.columns and all(c in all_columns for c in self.columns):
            a, b = all_columns.index(self.columns[0]), all_columns.index(self.columns[-1])
            if b - a + 1 == len(self.columns):  # a contiguous block: say it the Excel way
                ref = column_letters(a) + (str(self.rows[0] + 1) if self.rows else "") + ":" + \
                    column_letters(b) + (str(self.rows[1] + 1) if self.rows else "")
                return f"{self.func}({ref})"
        text = f"{self.func} of {', '.join(self.columns)}"
        if self.rows:
            text += f", rows {self.rows[0] + 1}-{self.rows[1] + 1}"
        if self.mode == "total":
            text += " (one value)"
        return text


def compute(df: pd.DataFrame, f: ColumnFunction) -> pd.Series:
    """Evaluate ``f`` row by row. Missing source columns count as empty."""
    if f.func not in FUNCTIONS:
        raise ValueError(f"Unknown function {f.func!r}")
    cols = {c: (pd.to_numeric(df[c], errors="coerce") if c in df.columns
                else pd.Series(np.nan, index=df.index)) for c in f.columns}
    values = pd.DataFrame(cols, index=df.index)
    reducer = FUNCTIONS[f.func][1]
    if f.rows:
        lo, hi = max(0, f.rows[0]), min(len(df) - 1, f.rows[1])
        inside = np.zeros(len(df), dtype=bool)
        if hi >= lo:
            inside[lo:hi + 1] = True
    else:
        lo, inside = 0, np.ones(len(df), dtype=bool)
    out = pd.Series(np.nan, index=df.index, dtype=float)
    if not inside.any():
        return out
    if f.mode == "total":  # one value for every cell of the range, in the result cell
        flat = values[inside].to_numpy(dtype=float).ravel()
        for r in f.result_rows(len(df)):
            out.iloc[r] = float(reducer(pd.DataFrame([flat])).iloc[0])
        return out
    out[inside] = reducer(values[inside]).astype(float).to_numpy()
    return out


def column_letters(i: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA (Excel column names)."""
    out = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        out = chr(65 + r) + out
    return out


def column_index(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def parse_range(text: str, columns: list[str], n_rows: int) -> tuple[list[str], list[int] | None]:
    """Parse an Excel-style range like "B2:D7", "B:D" or "C5" into column names and rows."""
    import re

    m = re.fullmatch(r"\s*([A-Za-z]+)(\d*)\s*(?::\s*([A-Za-z]+)(\d*))?\s*", text or "")
    if not m:
        raise ValueError('Type a range like "B2:D7" (columns B to D, rows 2 to 7)')
    c1, r1, c2, r2 = m.group(1), m.group(2), m.group(3) or m.group(1), m.group(4) if m.group(3) else m.group(2)
    a, b = sorted((column_index(c1), column_index(c2)))
    if b >= len(columns):
        raise ValueError(f"Column {column_letters(b)} is past the last column ({column_letters(len(columns) - 1)})")
    cols = columns[a:b + 1]
    if not r1 and not r2:
        return cols, None
    if not (r1 and r2):
        raise ValueError("Give a row number on both sides, like B2:D7, or none, like B:D")
    lo, hi = sorted((int(r1) - 1, int(r2) - 1))
    if lo < 0 or hi >= n_rows:
        raise ValueError(f"Rows go from 1 to {n_rows}")
    return cols, [lo, hi]


def apply_functions(df: pd.DataFrame, functions: list[ColumnFunction]) -> pd.DataFrame:
    """Write every function's results in place (in order, so one may use another).

    Only the result cells are written; the rest of the column is left alone.
    """
    for f in functions:
        values = compute(df, f)
        if f.name not in df.columns:
            df[f.name] = pd.Series(np.nan, index=df.index, dtype=float)
        col = df[f.name]
        if pd.api.types.is_integer_dtype(col) or pd.api.types.is_bool_dtype(col) or \
                (col.dtype == object and col.isna().all()):
            df[f.name] = col.astype(float)
        j = df.columns.get_loc(f.name)
        for r in f.result_rows(len(df)):
            df.iat[r, j] = values.iloc[r]
    return df


def formula_cells(functions: list[ColumnFunction], n_rows: int) -> dict[tuple[int, str], ColumnFunction]:
    """(row, column) -> the function that fills that cell."""
    out = {}
    for f in functions:
        for r in f.result_rows(n_rows):
            out[(r, f.name)] = f
    return out


def rows_inserted(functions: list[ColumnFunction], at: int, count: int) -> None:
    """Keep references pointing at the same data after inserting rows (like Excel)."""
    for f in functions:
        if f.rows:
            lo, hi = f.rows
            f.rows = [lo + count if lo >= at else lo, hi + count if hi >= at else hi]
        if f.cell is not None and f.cell >= at:
            f.cell += count


def rows_deleted(functions: list[ColumnFunction], deleted: list[int]) -> list[ColumnFunction]:
    """Adjust references after deleting rows; drops functions whose result cell went."""
    gone = sorted(set(deleted))

    def moved(r: int) -> int:
        return r - sum(1 for d in gone if d < r)

    kept = []
    for f in functions:
        if f.cell is not None:
            if f.cell in gone:
                continue
            f.cell = moved(f.cell)
        if f.rows:
            alive = [r for r in range(f.rows[0], f.rows[1] + 1) if r not in gone]
            if not alive:
                continue
            f.rows = [moved(alive[0]), moved(alive[-1])]
        kept.append(f)
    return kept


def default_name(func: str, columns: list[str], existing: list[str]) -> str:
    """A readable unique name, e.g. "Mean" or "Mean (S1-S3)"."""
    short = FUNCTIONS[func][0]
    base = short if func != "Standard deviation" else "Stdev"
    name = base
    if name in existing and columns:
        name = f"{base} ({columns[0]}-{columns[-1]})" if len(columns) > 1 else f"{base} ({columns[0]})"
    n = 2
    candidate = name
    while candidate in existing:
        candidate = f"{name} {n}"
        n += 1
    return candidate


def rename_in_functions(functions: list[ColumnFunction], old: str, new: str) -> None:
    for f in functions:
        if f.name == old:
            f.name = new
        f.columns = [new if c == old else c for c in f.columns]
