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

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "ColumnFunction":
        return cls(name=d["name"], func=d["func"], columns=list(d.get("columns", [])))

    def describe(self) -> str:
        return f"{self.func} of {', '.join(self.columns)}"


def compute(df: pd.DataFrame, f: ColumnFunction) -> pd.Series:
    """Evaluate ``f`` row by row. Missing source columns count as empty."""
    if f.func not in FUNCTIONS:
        raise ValueError(f"Unknown function {f.func!r}")
    cols = {c: (pd.to_numeric(df[c], errors="coerce") if c in df.columns
                else pd.Series(np.nan, index=df.index)) for c in f.columns}
    values = pd.DataFrame(cols, index=df.index)
    return FUNCTIONS[f.func][1](values).astype(float)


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
