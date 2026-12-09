"""Data shaping and maths before plotting (pandas/numpy only; no Qt, no matplotlib).

:func:`prepare` turns a raw DataFrame plus a :class:`ChartSpec` into a
:class:`PlotData`: a wide table indexed by X with one column per series,
plus optional error values. Every chart variant draws from that one shape,
so the plotter never has to know how the data was grouped or aggregated.

Also here: Excel-style smoothed lines (:func:`smooth_curve`) and trendline
fitting (:func:`fit_trendline`).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .chart_spec import ChartSpec

INDEX_LABEL = "Row"


@dataclass
class PlotData:
    """Series ready to plot: ``values`` is indexed by X, one column per series.

    ``errors_plus`` / ``errors_minus`` hold positive error lengths with the
    same shape as ``values`` (or are ``None`` when no error bars are shown).
    """

    values: pd.DataFrame
    errors_plus: pd.DataFrame | None
    errors_minus: pd.DataFrame | None
    x_label: str
    x_is_numeric: bool
    dropped_rows: int = 0

    @property
    def errors(self) -> pd.DataFrame | None:
        """Symmetric errors (plus side), kept for convenience."""
        return self.errors_plus


def aggregate(df: pd.DataFrame, by: list[str], columns: list[str], how: str) -> pd.DataFrame:
    """Group ``df`` by ``by`` and reduce ``columns`` with ``how``.

    Groups keep first-seen order (so months stay Jan, Feb, ...), unless the
    keys are numeric, in which case they are sorted.
    """
    if how == "none":
        return df[by + columns]
    sort = all(pd.api.types.is_numeric_dtype(df[b]) for b in by)
    grouped = df.groupby(by, sort=sort, dropna=True)[columns]
    out = grouped.sem() if how == "sem" else grouped.agg(how)
    return out.reset_index()


def prepare(df: pd.DataFrame, spec: ChartSpec) -> PlotData:
    """Shape ``df`` according to ``spec`` into a :class:`PlotData`."""
    if not spec.y:
        raise ValueError("Choose at least one Y column.")

    how = spec.transforms.get("aggregate", "none")
    dropna = spec.transforms.get("dropna", True)
    el = spec.elements

    def error_settings(name: str) -> tuple[str, float | None, str]:
        """Error type, amount and direction of series ``name``: its own, or the chart's."""
        st = spec.series.get(name) if not spec.group else None
        kind = st.error_kind if st is not None and st.error_kind else el.error_bars
        amount = st.error_amount if st is not None and st.error_kind else el.error_amount
        direction = st.error_direction if st is not None and st.error_direction else el.error_direction
        return kind, amount, direction

    work = df.copy()
    x_col = spec.x
    if x_col is None:
        x_col = INDEX_LABEL
        work[x_col] = np.arange(1, len(work) + 1)

    # Custom error columns travel with their series through aggregation.
    err_cols: dict[str, str] = {}
    if not spec.group:
        for y in spec.y:
            col = spec.series.get(y).error_column if y in spec.series else None
            if error_settings(y)[0] == "custom" and col and col in work.columns:
                err_cols[y] = col

    needed = [x_col, *spec.y, *err_cols.values()] + ([spec.group] if spec.group else [])
    work = work[list(dict.fromkeys(needed))]
    before = len(work)
    if dropna:
        work = work.dropna(subset=[x_col, *spec.y])
    dropped = before - len(work)

    keys = [x_col] + ([spec.group] if spec.group else [])
    value_cols = list(dict.fromkeys([*spec.y, *err_cols.values()]))
    if how != "none":
        values_long = aggregate(work, keys, value_cols, how)
    else:
        values_long = work
    values = _to_wide(values_long, x_col, spec)

    # ---- error bars (each series may have its own) ------------------------
    spread: dict[str, pd.DataFrame] = {}

    def replicate_spread(stat: str) -> pd.DataFrame:
        if stat not in spread:
            e = _to_wide(aggregate(work, keys, list(spec.y), stat), x_col, spec)
            spread[stat] = e.reindex(index=values.index, columns=values.columns)
        return spread[stat]

    plus = pd.DataFrame(np.nan, index=values.index, columns=values.columns, dtype=float)
    minus = plus.copy()
    any_errors = False
    for c in values.columns:
        kind, amount, direction = error_settings(str(c))
        v = values[c].astype(float)
        if kind in ("std_dev", "std_error") and how != "none":
            # Per-point spread of the aggregated replicates (the useful case).
            e = replicate_spread("std" if kind == "std_dev" else "sem")[c]
            if kind == "std_dev":
                e = e * (amount or 1.0)
        elif kind == "std_dev":
            # Excel: n standard deviations of the whole series, same for every point.
            e = pd.Series(v.std(ddof=1) * (amount or 1.0), index=values.index)
        elif kind == "std_error":
            e = pd.Series(v.std(ddof=1) / np.sqrt(v.count()), index=values.index)
        elif kind == "percentage":
            e = v.abs() * (amount if amount is not None else 5.0) / 100
        elif kind == "fixed":
            e = v * 0 + (amount if amount is not None else 1.0)
        elif kind == "custom" and c in err_cols:
            e = pd.Series(values_long.set_index(x_col)[err_cols[c]].to_numpy(dtype=float),
                          index=values.index)
        else:
            continue
        e = e.reindex(values.index).abs()
        any_errors = True
        plus[c] = e if direction != "minus" else e * 0
        minus[c] = e if direction != "plus" else e * 0

    if spec.transforms.get("sort_x", False):
        order = np.argsort(values.index.to_numpy(), kind="stable")
        values = values.iloc[order]
        plus, minus = plus.iloc[order], minus.iloc[order]
    if not any_errors:
        plus = minus = None

    x_is_numeric = pd.api.types.is_numeric_dtype(values.index)
    return PlotData(values=values, errors_plus=plus, errors_minus=minus, x_label=x_col,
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
    return long.set_index(x_col)[list(spec.y)]


def percent_of_total(values: pd.DataFrame) -> pd.DataFrame:
    """Scale each row so its series sum to 100 (for 100% stacked charts)."""
    totals = values.sum(axis=1).replace(0, np.nan)
    return values.div(totals, axis=0) * 100.0


# ---------------------------------------------------------------------------
# Smoothed lines
# ---------------------------------------------------------------------------


def smooth_curve(x: np.ndarray, y: np.ndarray, points_per_segment: int = 24
                 ) -> tuple[np.ndarray, np.ndarray]:
    """Return a smooth curve through every point, like Excel's "Smoothed line".

    Passes through each data point. When X only goes one way the curve is a
    function of X (it can't loop back); when X goes back and forth it follows
    the points in data order (centripetal Catmull-Rom, no loops either).
    NaN points split the curve into separate pieces.
    """
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    ok = np.isfinite(x) & np.isfinite(y)
    if ok.sum() < 3:
        return x, y
    if not ok.all():  # smooth each finite run, joined by NaN breaks
        xs, ys = [], []
        run_start = None
        for i, good in enumerate(np.append(ok, False)):
            if good and run_start is None:
                run_start = i
            elif not good and run_start is not None:
                sx, sy = smooth_curve(x[run_start:i], y[run_start:i], points_per_segment)
                xs += [sx, [np.nan]]
                ys += [sy, [np.nan]]
                run_start = None
        return np.concatenate(xs[:-1]), np.concatenate(ys[:-1])

    dx = np.diff(x)
    if (dx > 0).all() or (dx < 0).all():
        return _smooth_in_x(x, y, points_per_segment)
    return _centripetal_catmull_rom(x, y, points_per_segment)


def _smooth_in_x(x: np.ndarray, y: np.ndarray, n: int) -> tuple[np.ndarray, np.ndarray]:
    """X always increasing (or always decreasing): a cubic through the points as
    a function of X, so the curve can never turn back on itself, however
    uneven the gaps between X values (e.g. 10, 60, 120, 180, 240, 1440).

    Slopes at each point are Catmull-Rom style (the slope between its two
    neighbours, by X distance), which gives Excel's gentle overshoot at peaks.
    """
    h = np.diff(x)
    d = np.diff(y) / h
    m = np.empty_like(y)
    m[1:-1] = (y[2:] - y[:-2]) / (x[2:] - x[:-2])
    m[0], m[-1] = d[0], d[-1]
    t = np.linspace(0.0, 1.0, n, endpoint=False)
    t2, t3 = t * t, t * t * t
    h00, h10, h01, h11 = 2 * t3 - 3 * t2 + 1, t3 - 2 * t2 + t, -2 * t3 + 3 * t2, t3 - t2
    xs, ys = [], []
    for i in range(len(h)):
        xs.append(x[i] + t * h[i])
        ys.append(h00 * y[i] + h10 * h[i] * m[i] + h01 * y[i + 1] + h11 * h[i] * m[i + 1])
    xs.append(x[-1:])
    ys.append(y[-1:])
    return np.concatenate(xs), np.concatenate(ys)


def _centripetal_catmull_rom(x: np.ndarray, y: np.ndarray, n: int) -> tuple[np.ndarray, np.ndarray]:
    """X goes back and forth: a parametric curve through the points in data
    order. The centripetal form never makes loops or cusps inside a segment,
    even when points are spaced very unevenly."""
    # Scale both axes to similar ranges so one unit doesn't dominate the distances.
    sx = np.ptp(x) or 1.0
    sy = np.ptp(y) or 1.0
    p = np.column_stack([x / sx, y / sy])
    ext = np.vstack([2 * p[0] - p[1], p, 2 * p[-1] - p[-2]])
    out = []
    u = np.linspace(0.0, 1.0, n, endpoint=False)[:, None]
    for i in range(1, len(ext) - 2):
        p0, p1, p2, p3 = ext[i - 1], ext[i], ext[i + 1], ext[i + 2]
        t0 = 0.0
        t1 = t0 + max(np.linalg.norm(p1 - p0), 1e-12) ** 0.5
        t2 = t1 + max(np.linalg.norm(p2 - p1), 1e-12) ** 0.5
        t3 = t2 + max(np.linalg.norm(p3 - p2), 1e-12) ** 0.5
        t = t1 + u * (t2 - t1)
        a1 = (t1 - t) / (t1 - t0) * p0 + (t - t0) / (t1 - t0) * p1
        a2 = (t2 - t) / (t2 - t1) * p1 + (t - t1) / (t2 - t1) * p2
        a3 = (t3 - t) / (t3 - t2) * p2 + (t - t2) / (t3 - t2) * p3
        b1 = (t2 - t) / (t2 - t0) * a1 + (t - t0) / (t2 - t0) * a2
        b2 = (t3 - t) / (t3 - t1) * a2 + (t - t1) / (t3 - t1) * a3
        out.append((t2 - t) / (t2 - t1) * b1 + (t - t1) / (t2 - t1) * b2)
    out.append(p[-1][None, :])
    curve = np.vstack(out)
    return curve[:, 0] * sx, curve[:, 1] * sy


# ---------------------------------------------------------------------------
# Trendlines
# ---------------------------------------------------------------------------


@dataclass
class Trendline:
    x: np.ndarray
    y: np.ndarray
    equation: str
    r2: float | None


def fit_trendline(x: np.ndarray, y: np.ndarray, kind: str, order: int = 2,
                  period: int = 2, n_points: int = 200) -> Trendline | None:
    """Fit an Excel-style trendline. Returns ``None`` if it cannot be fitted.

    ``kind`` is one of ``linear``, ``exponential``, ``logarithmic``,
    ``polynomial`` (with ``order``), ``power`` or ``moving_average`` (with
    ``period``). Exponential/power need y > 0; logarithmic/power need x > 0,
    matching Excel's rules.
    """
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    if kind in ("none", "", None) or len(x) < 2:
        return None

    if kind == "moving_average":
        period = max(2, int(period))
        if len(y) < period:
            return None
        order_idx = np.argsort(x, kind="stable")
        xs, ys = x[order_idx], y[order_idx]
        ma = np.convolve(ys, np.ones(period) / period, mode="valid")
        return Trendline(xs[period - 1:], ma, f"{period}-pt moving average", None)

    xl = np.linspace(x.min(), x.max(), n_points)
    if kind == "linear":
        b, a = np.polyfit(x, y, 1)
        pred, yl = a + b * x, a + b * xl
        eq = f"y = {b:.4g}x {_signed(a)}"
    elif kind == "polynomial":
        order = int(min(max(order, 2), 6, len(x) - 1))
        if order < 1:
            return None
        coef = np.polyfit(x, y, order)
        pred, yl = np.polyval(coef, x), np.polyval(coef, xl)
        terms = []
        for power, c in zip(range(order, -1, -1), coef):
            terms.append(f"{c:.4g}" + ("x" if power >= 1 else "") + (f"^{power}" if power > 1 else ""))
        eq = "y = " + " + ".join(terms).replace("+ -", "- ")
    elif kind == "exponential":
        if (y <= 0).any():
            return None
        b, ln_a = np.polyfit(x, np.log(y), 1)
        a = np.exp(ln_a)
        pred, yl = a * np.exp(b * x), a * np.exp(b * xl)
        eq = f"y = {a:.4g}e^({b:.4g}x)"
    elif kind == "logarithmic":
        if (x <= 0).any():
            return None
        xl = np.linspace(x.min(), x.max(), n_points)
        b, a = np.polyfit(np.log(x), y, 1)
        pred, yl = a + b * np.log(x), a + b * np.log(xl)
        eq = f"y = {b:.4g}ln(x) {_signed(a)}"
    elif kind == "power":
        if (x <= 0).any() or (y <= 0).any():
            return None
        b, ln_a = np.polyfit(np.log(x), np.log(y), 1)
        a = np.exp(ln_a)
        pred, yl = a * x ** b, a * xl ** b
        eq = f"y = {a:.4g}x^{b:.4g}"
    else:
        raise ValueError(f"Unknown trendline '{kind}'.")

    ss_res = float(np.sum((y - pred) ** 2))
    ss_tot = float(np.sum((y - y.mean()) ** 2))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else None
    return Trendline(xl, yl, eq, r2)


def _signed(v: float) -> str:
    return f"- {abs(v):.4g}" if v < 0 else f"+ {v:.4g}"
