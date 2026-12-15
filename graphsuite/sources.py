"""Graphs that draw series from several loaded files (Qt-free).

A graph has one main dataset (``ChartSpec.dataset_key``) and may pull more
series from other loaded datasets (``ChartSpec.extra_datasets``: key -> that
file's X column). :func:`graph_frame` builds the one table the plot engine
reads: the main table, then each other file's rows below it, its X values in
the graph's X column and its columns named ``"<column> (<file>)"``. Each series
keeps its own X values, so files measured at different X points need no
merging into one CSV, and nothing is written back to any file.
"""

from __future__ import annotations

from collections.abc import Mapping

import numpy as np
import pandas as pd

from .chart_spec import ChartSpec

#: DataFrame.attrs flag: rows come from more than one file.
MULTI_SOURCE = "pgs_multi_source"
#: DataFrame.attrs flag: the "Row" X column was filled in here (per file).
ROW_X = "pgs_row_x"
ROW_LABEL = "Row"


def tagged(column: str, key: str) -> str:
    """Name of ``column`` of dataset ``key`` inside a multi-file graph."""
    return f"{column} ({key})"


def untag(name: str, spec: ChartSpec) -> tuple[str | None, str]:
    """(dataset key, column) of a graph column name; key None = main dataset."""
    for key in spec.extra_datasets:
        suffix = f" ({key})"
        if name.endswith(suffix):
            return key, name[: -len(suffix)]
    return None, name


def graph_frame(frames: Mapping[str, pd.DataFrame], spec: ChartSpec) -> pd.DataFrame | None:
    """The table graph ``spec`` draws from; None if its main dataset is not loaded.

    ``frames`` maps dataset keys to their tables (a registry's data). Other
    files that are no longer loaded are skipped.
    """
    main = frames.get(spec.dataset_key) if spec.dataset_key else None
    if main is None:
        return None
    extras = [(k, x) for k, x in spec.extra_datasets.items()
              if k != spec.dataset_key and k in frames]
    if not extras:
        return main
    x_col = spec.x or ROW_LABEL
    parts = [_with_x(main, spec.x, x_col)]
    for key, x in extras:
        df = frames[key]
        part = df.rename(columns={c: tagged(str(c), key) for c in df.columns})
        parts.append(_with_x(part, tagged(x, key) if x else None, x_col))
    out = pd.concat(parts, ignore_index=True, sort=False)
    out.attrs[MULTI_SOURCE] = True
    if spec.x is None:
        out.attrs[ROW_X] = True
    return out


def _with_x(df: pd.DataFrame, x: str | None, x_col: str) -> pd.DataFrame:
    """``df`` with its X values (column ``x``, or 1..n) in column ``x_col``."""
    if x == x_col:
        return df
    vals = df[x].to_numpy() if x is not None and x in df.columns else np.arange(1, len(df) + 1)
    df = df.drop(columns=[x_col], errors="ignore").copy()
    df[x_col] = vals
    return df


def legend_label(spec: ChartSpec, name: str) -> str:
    """Default legend text of series ``name``: "<column> (<table>)" when the
    graph mixes tables, or just the column when table names are switched off
    (Legend > Show Table Names)."""
    if not spec.elements.legend_sources:
        return untag(name, spec)[1]
    return name + legend_suffix(spec, name)


def legend_suffix(spec: ChartSpec, name: str) -> str:
    """" (<main file>)" for a main-file series when the graph mixes files, so
    every legend entry says which file it came from; else ""."""
    if not spec.extra_datasets or spec.group or not spec.dataset_key:
        return ""
    if untag(name, spec)[0] is not None or name not in spec.y:
        return ""
    return f" ({spec.dataset_key})"


def link_error_columns(spec: ChartSpec, key: str, df: pd.DataFrame) -> None:
    """Link "<series> stdev"-style columns of another file as its series' error bars."""
    from .data_loader import guess_error_column, numeric_columns

    cols = [str(c) for c in df.columns]
    for c in numeric_columns(df):
        err = guess_error_column(cols, c)
        if err:
            st = spec.series_style(tagged(c, key))
            if not st.error_column:
                st.error_column = tagged(err, key)


def drop_dataset(spec: ChartSpec, key: str) -> None:
    """Take dataset ``key``'s series out of a graph (the file was closed or removed)."""
    if key not in spec.extra_datasets:
        return
    spec.y = [c for c in spec.y if untag(c, spec)[0] != key]
    spec.secondary_y = [c for c in spec.secondary_y if untag(c, spec)[0] != key]
    del spec.extra_datasets[key]
