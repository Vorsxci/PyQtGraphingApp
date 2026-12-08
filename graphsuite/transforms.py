"""Data shaping before plotting (pandas/numpy only, no Qt, no matplotlib).

:func:`prepare` turns a raw DataFrame plus a :class:`ChartSpec` into a
:class:`PlotData`: a wide table indexed by X with one column per series,
plus optional error values. Every chart variant draws from that one shape,
so the plotter never has to know how the data was grouped or aggregated.

Rolling statistics and outlier handling arrive in a later step; the
``transforms`` dict on the spec is where their settings will live.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .chart_spec import ChartSpec

INDEX_LABEL = "Row"


@dataclass
class PlotData:
    """Series ready to plot: ``values`` is indexed by X, one column per series."""

    values: pd.DataFrame
    errors: pd.DataFrame | None
    x_label: str
    x_is_numeric: bool
    dropped_rows: int = 0


def aggregate(df: pd.DataFrame, by: list[str], columns: list[str], how: str) -> pd.DataFrame:
    """Group ``df`` by ``by`` and reduce ``columns`` with ``how``.

    Groups keep first-seen order (so months stay Jan, Feb, ...), unless the
    keys are numeric, in which case they are sorted.
    """
    if how == "none":
        return df[by + columns]
    sort = all(pd.api.types.is_numeric_dtype(df[b]) for b in by)
    grouped = df.groupby(by, sort=sort, dropna=True)[columns]
    if how == "sem":
        out = grouped.sem()
    else:
        out = grouped.agg(how)
    return out.reset_index()


def prepare(df: pd.DataFrame, spec: ChartSpec) -> PlotData:
    """Shape ``df`` according to ``spec`` into a :class:`PlotData`."""
    if not spec.y:
        raise ValueError("Choose at least one Y column.")

    how = spec.transforms.get("aggregate", "none")
    err_kind = spec.transforms.get("error_bars", "none")
    dropna = spec.transforms.get("dropna", True)

    work = df.copy()
    x_col = spec.x
    if x_col is None:
        x_col = INDEX_LABEL
        work[x_col] = np.arange(1, len(work) + 1)
    x_label = x_col

    needed = [x_col, *spec.y] + ([spec.group] if spec.group else [])
    work = work[list(dict.fromkeys(needed))]
    before = len(work)
    if dropna:
        work = work.dropna(subset=[x_col, *spec.y])
    dropped = before - len(work)

    keys = [x_col] + ([spec.group] if spec.group else [])
    if how != "none":
        values_long = aggregate(work, keys, list(spec.y), how)
        errors_long = None
        if err_kind != "none":
            errors_long = aggregate(work, keys, list(spec.y), err_kind)
    else:
        values_long, errors_long = work, None

    values = _to_wide(values_long, x_col, spec)
    errors = _to_wide(errors_long, x_col, spec) if errors_long is not None else None
    if errors is not None:
        errors = errors.reindex(index=values.index, columns=values.columns)

    if spec.transforms.get("sort_x", False):
        values = values.sort_index()
        if errors is not None:
            errors = errors.reindex(values.index)

    x_is_numeric = pd.api.types.is_numeric_dtype(values.index)
    return PlotData(values=values, errors=errors, x_label=x_label,
                    x_is_numeric=x_is_numeric, dropped_rows=dropped)


def _to_wide(long: pd.DataFrame, x_col: str, spec: ChartSpec) -> pd.DataFrame:
    if spec.group:
        y = spec.y[0]
        sort = pd.api.types.is_numeric_dtype(long[x_col])
        wide = long.pivot_table(index=x_col, columns=spec.group, values=y,
                                aggfunc="first", sort=sort)
        # pivot_table sorts categories; restore first-seen order of groups.
        order = list(dict.fromkeys(long[spec.group].dropna()))
        wide = wide.reindex(columns=[g for g in order if g in wide.columns])
        if not sort:
            wide = wide.reindex(list(dict.fromkeys(long[x_col].dropna())))
        wide.columns = [str(c) for c in wide.columns]
        wide.columns.name = None
        return wide
    wide = long.set_index(x_col)[list(spec.y)]
    return wide


def percent_of_total(values: pd.DataFrame) -> pd.DataFrame:
    """Scale each row so its series sum to 100 (for 100% stacked charts)."""
    totals = values.sum(axis=1).replace(0, np.nan)
    return values.div(totals, axis=0) * 100.0
