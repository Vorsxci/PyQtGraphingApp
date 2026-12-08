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
    err_kind = el.error_bars

    work = df.copy()
    x_col = spec.x
    if x_col is None:
        x_col = INDEX_LABEL
        work[x_col] = np.arange(1, len(work) + 1)

    # Custom error columns travel with their series through aggregation.
    err_cols: dict[str, str] = {}
    if err_kind == "custom" and not spec.group:
        for y in spec.y:
            col = spec.series.get(y).error_column if y in spec.series else None
            if col and col in work.columns:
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

    # ---- error bars -----------------------------------------------------
    errors = None
    if err_kind in ("std_dev", "std_error") and how != "none":
        # Per-point spread of the aggregated replicates (the useful case).
        stat = "std" if err_kind == "std_dev" else "sem"
        e = _to_wide(aggregate(work, keys, list(spec.y), stat), x_col, spec)
        errors = e.reindex(index=values.index, columns=values.columns)
        if err_kind == "std_dev":
            errors = errors * (el.error_amount or 1.0)
    elif err_kind == "std_dev":
        # Excel: n standard deviations of the whole series, same for every point.
        n = el.error_amount or 1.0
        errors = pd.DataFrame({c: np.full(len(values), values[c].std(ddof=1) * n)
                               for c in values.columns}, index=values.index)
    elif err_kind == "std_error":
        errors = pd.DataFrame({c: np.full(len(values), values[c].std(ddof=1) /
                                          np.sqrt(values[c].count()))
                               for c in values.columns}, index=values.index)
    elif err_kind == "percentage":
        errors = values.abs() * (el.error_amount if el.error_amount is not None else 5.0) / 100
    elif err_kind == "fixed":
        errors = values * 0 + (el.error_amount if el.error_amount is not None else 1.0)
    elif err_kind == "custom" and err_cols:
        wide_long = values_long.set_index(x_col)
        errors = pd.DataFrame(index=values.index, columns=values.columns, dtype=float)
        for y, col in err_cols.items():
            errors[y] = wide_long[col].to_numpy(dtype=float)

    if errors is not None:
        errors = errors.reindex(index=values.index, columns=values.columns).abs()

    if spec.transforms.get("sort_x", False):
        order = np.argsort(values.index.to_numpy(), kind="stable")
        values = values.iloc[order]
        if errors is not None:
            errors = errors.iloc[order]

    plus = minus = errors
    if errors is not None:
        if el.error_direction == "plus":
            minus = errors * 0
        elif el.error_direction == "minus":
            plus = errors * 0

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

    Uses a parametric Catmull-Rom spline (Excel draws Bezier segments with
    Catmull-Rom style tangents), so the curve passes through each data point
    and follows the points in data order, even when X goes backwards.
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

    # Scale both axes to similar ranges so tangents are not dominated by one unit.
    sx = np.ptp(x) or 1.0
    sy = np.ptp(y) or 1.0
    p = np.column_stack([x / sx, y / sy])
    ext = np.vstack([2 * p[0] - p[1], p, 2 * p[-1] - p[-2]])
    t = np.linspace(0.0, 1.0, points_per_segment, endpoint=False)[:, None]
    t2, t3 = t * t, t * t * t
    out = []
    for i in range(1, len(ext) - 2):
        p0, p1, p2, p3 = ext[i - 1], ext[i], ext[i + 1], ext[i + 2]
        # Catmull-Rom tangents: half the chord between the neighbouring points.
        m1 = (p2 - p0) * 0.5
        m2 = (p3 - p1) * 0.5
        seg = ((2 * t3 - 3 * t2 + 1) * p1 + (t3 - 2 * t2 + t) * m1
               + (-2 * t3 + 3 * t2) * p2 + (t3 - t2) * m2)
        out.append(seg)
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
