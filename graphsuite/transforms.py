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
    x_errors: pd.DataFrame | None = None  # horizontal error lengths per series, or None
    multi_source: bool = False  # series from several files (NaN where a file has no row)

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


def keys_for(x_col: str, spec: ChartSpec) -> list[str]:
    return [x_col] + ([spec.group] if spec.group else [])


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
    multi = bool(df.attrs.get("pgs_multi_source"))  # series from several files
    if x_col is None:
        x_col = INDEX_LABEL
        if not (df.attrs.get("pgs_row_x") and x_col in work.columns):  # per file already
            work[x_col] = np.arange(1, len(work) + 1)

    # Custom error columns travel with their series through aggregation.
    err_cols: dict[str, str] = {}
    err_minus_cols: dict[str, str] = {}
    x_err_cols: dict[str, str] = {}
    if not spec.group:
        for y in spec.y:
            st = spec.series.get(y)
            if st is None:
                continue
            if error_settings(y)[0] == "custom":
                if st.error_column and st.error_column in work.columns:
                    err_cols[y] = st.error_column
                if st.error_minus_column and st.error_minus_column in work.columns:
                    err_minus_cols[y] = st.error_minus_column
            if st.x_error_column and st.x_error_column in work.columns:
                x_err_cols[y] = st.x_error_column
    extra = [*err_cols.values(), *err_minus_cols.values(), *x_err_cols.values()]

    needed = [x_col, *spec.y, *extra] + ([spec.group] if spec.group else [])
    work = work[list(dict.fromkeys(needed))]
    before = len(work)
    if multi:
        # Each file's rows hold only its own series: keep a row while any series has a value.
        work = work.dropna(subset=[x_col]).dropna(subset=list(spec.y), how="all")
    elif dropna:
        work = work.dropna(subset=[x_col, *spec.y])
    dropped = before - len(work)
    if multi and how == "none" and not pd.api.types.is_numeric_dtype(work[x_col]):
        # Categories (e.g. sample names) shared by several files share one slot.
        work = work.groupby(keys_for(x_col, spec), sort=False, dropna=True).first().reset_index()

    keys = [x_col] + ([spec.group] if spec.group else [])
    value_cols = list(dict.fromkeys([*spec.y, *extra]))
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
        if kind == "ci95" and how != "none":
            # Per point: t(n-1, 97.5%) x standard error of the replicates
            n = replicate_spread("count")[c]
            e = replicate_spread("sem")[c] * n.map(t_quantile)
        elif kind == "ci95":
            n = int(v.count())
            e = pd.Series(t_quantile(n) * v.std(ddof=1) / np.sqrt(max(n, 1)), index=values.index)
        elif kind in ("std_dev", "std_error") and how != "none":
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
        below = e
        if kind == "custom" and c in err_minus_cols:  # asymmetric: its own column below
            below = pd.Series(values_long.set_index(x_col)[err_minus_cols[c]].to_numpy(dtype=float),
                              index=values.index).abs()
        plus[c] = e if direction != "minus" else e * 0
        minus[c] = below if direction != "plus" else below * 0

    x_errors = None
    if x_err_cols:
        x_errors = pd.DataFrame(np.nan, index=values.index, columns=values.columns, dtype=float)
        for c, col in x_err_cols.items():
            if c in x_errors:
                x_errors[c] = np.abs(values_long.set_index(x_col)[col].to_numpy(dtype=float))

    if spec.transforms.get("sort_x", False):
        order = np.argsort(values.index.to_numpy(), kind="stable")
        values = values.iloc[order]
        plus, minus = plus.iloc[order], minus.iloc[order]
        if x_errors is not None:
            x_errors = x_errors.iloc[order]
    if not any_errors:
        plus = minus = None

    x_is_numeric = pd.api.types.is_numeric_dtype(values.index)
    return PlotData(values=values, errors_plus=plus, errors_minus=minus, x_label=x_col,
                    x_is_numeric=x_is_numeric, dropped_rows=dropped, x_errors=x_errors,
                    multi_source=multi)


def t_quantile(n: float, level: float = 0.95) -> float:
    """Two-sided Student t multiplier for ``n`` values (n - 1 degrees of freedom)."""
    from scipy import stats
    try:
        n = int(n)
    except (TypeError, ValueError):
        return float("nan")
    if n < 2:
        return float("nan")
    return float(stats.t.ppf(0.5 + level / 2, n - 1))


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


#: Smoothing methods for smoothed lines (Format Data Series › Line).
SMOOTH_METHODS: dict[str, str] = {
    "auto": "Automatic (like Excel)",
    "cubic": "Cubic spline",
    "akima": "Akima spline",
    "pchip": "Monotone (PCHIP, no overshoot)",
    "bspline": "Smoothing spline (B-spline)",
}


def smooth_curve(x: np.ndarray, y: np.ndarray, points_per_segment: int = 24,
                 method: str = "auto", amount: float = 1.0) -> tuple[np.ndarray, np.ndarray]:
    """Return a smooth curve through every point, like Excel's "Smoothed line".

    Passes through each data point. When X only goes one way the curve is a
    function of X (it can't loop back); when X goes back and forth it follows
    the points in data order (centripetal Catmull-Rom, no loops either).
    NaN points split the curve into separate pieces.

    ``method`` picks a SciPy spline instead (X must only go one way):
    ``cubic``, ``akima``, ``pchip`` (never overshoots) or ``bspline``, a
    smoothing spline that passes *near* the points (``amount`` scales how
    much it smooths: 0 = through every point).
    """
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    ok = np.isfinite(x) & np.isfinite(y)
    if ok.sum() < 3:
        return x, y
    if method not in ("auto", "", None) and ok.sum() >= 4:
        curve = _scipy_spline(x[ok], y[ok], method, amount, points_per_segment)
        if curve is not None:
            return curve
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


def _scipy_spline(x: np.ndarray, y: np.ndarray, method: str, amount: float, per: int):
    from scipy import interpolate

    order = np.argsort(x, kind="stable")
    x, y = x[order], y[order]
    keep = np.r_[True, np.diff(x) > 0]  # splines need strictly increasing X
    x, y = x[keep], y[keep]
    if len(x) < 4:
        return None
    xs = np.linspace(x[0], x[-1], (len(x) - 1) * per + 1)
    try:
        if method == "cubic":
            f = interpolate.CubicSpline(x, y, bc_type="natural")
        elif method == "akima":
            f = interpolate.Akima1DInterpolator(x, y)
        elif method == "pchip":
            f = interpolate.PchipInterpolator(x, y)
        elif method == "bspline":
            resid = np.diff(y, 2)
            noise = float(np.std(resid) / np.sqrt(6)) if len(resid) else 0.0
            f = interpolate.UnivariateSpline(x, y, s=max(amount, 0.0) * len(x) * noise ** 2)
        else:
            return None
    except ValueError:
        return None
    return xs, f(xs)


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
    lower: np.ndarray | None = None  # 95% confidence band of the fitted curve
    upper: np.ndarray | None = None


def fit_trendline(x: np.ndarray, y: np.ndarray, kind: str, order: int = 2,
                  period: int = 2, n_points: int = 200, confidence: bool = False,
                  expr: str | None = None) -> Trendline | None:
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

    from . import fitting
    if kind in fitting.MODELS:  # nonlinear models and the user's own equation
        res = fitting.fit_model(x, y, kind, expr=expr, n_points=n_points)
        if res is None:
            return None
        return Trendline(res.x, res.y, res.equation, res.r2,
                         res.lower if confidence else None, res.upper if confidence else None)

    xl = fitting.fit_grid(x, n_points)
    band = None
    if confidence:  # every Excel kind is a straight-line fit in some space
        design, line, target, back = _linear_form(kind, x, xl, y, order)
        if design is not None:
            _, lo, hi = fitting.linear_band(design, line, target)
            if lo is not None:
                band = (back(lo), back(hi))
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
    return Trendline(xl, yl, eq, r2, *(band or (None, None)))


def _linear_form(kind: str, x: np.ndarray, xl: np.ndarray, y: np.ndarray, order: int):
    """Design matrices that make ``kind`` a linear least-squares fit, the target
    it is fitted to, and the map back to y (for the confidence band)."""
    same = lambda v: v  # noqa: E731
    if kind == "linear":
        return np.c_[np.ones_like(x), x], np.c_[np.ones_like(xl), xl], y, same
    if kind == "polynomial":
        o = int(min(max(order, 2), 6, len(x) - 1))
        return np.vander(x, o + 1), np.vander(xl, o + 1), y, same
    if kind == "logarithmic" and (x > 0).all():
        return np.c_[np.ones_like(x), np.log(x)], np.c_[np.ones_like(xl), np.log(xl)], y, same
    if kind == "exponential" and (y > 0).all():
        return np.c_[np.ones_like(x), x], np.c_[np.ones_like(xl), xl], np.log(y), np.exp
    if kind == "power" and (x > 0).all() and (y > 0).all():
        return (np.c_[np.ones_like(x), np.log(x)], np.c_[np.ones_like(xl), np.log(xl)],
                np.log(y), np.exp)
    return None, None, None, None


def _signed(v: float) -> str:
    return f"- {abs(v):.4g}" if v < 0 else f"+ {v:.4g}"
