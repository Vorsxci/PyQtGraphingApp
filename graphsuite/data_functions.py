"""Function columns for the Data sheet (no Qt here).

A function column is a *recipe*, e.g. "Mean = Average of S1, S2, S3 in each
row". It is recomputed whenever the table changes, so editing a replicate
updates its mean, its stdev and every graph that uses them.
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

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "ColumnFunction":
        rows = d.get("rows")
        return cls(name=d["name"], func=d["func"], columns=list(d.get("columns", [])),
                   rows=[int(rows[0]), int(rows[1])] if rows else None, mode=d.get("mode", "row"))

    def describe(self) -> str:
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
    if f.mode == "total":  # one value for every cell of the range, in its first row
        flat = values[inside].to_numpy(dtype=float).ravel()
        out.iloc[lo] = float(reducer(pd.DataFrame([flat])).iloc[0])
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
    """Fill every function column in place (in order, so one may use another)."""
    for f in functions:
        df[f.name] = compute(df, f)
    return df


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
