"""Small stand-ins of the user's data for chart previews (Qt-free).

The Change Chart Type dialog draws dozens of thumbnails. With a Raman .sif
(a thousand pixels x hundreds of frames) or several open tables, drawing the
full data for each one froze the app. A preview only has to look like the
user's chart, so it is drawn from a reduced copy:

* at most ``max_series`` series (heatmaps and 3D keep more rows, evenly spaced,
  so the image still looks like the image);
* at most about ``max_points`` rows per series. Lines keep the lowest and
  highest point of each stretch of rows, so narrow peaks still show; heatmaps
  average each stretch; distributions take every n-th row, which keeps their
  shape.

The real chart always draws the full data; only previews use this.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .chart_spec import ChartSpec
from .transforms import INDEX_LABEL

#: Families whose series are the rows of an image or surface.
IMAGE_FAMILIES = ("Heatmap", "3D")
#: Charts with one slot (bar, level, spoke) per row: a few dozen rows at most.
CATEGORY_FAMILIES = ("Bar/Column", "Energy Diagram")
CATEGORY_VARIANTS = ("Radar", "Filled Radar")
MAX_CATEGORIES = 24
#: Peak fitting runs a least-squares fit per series: fit only a couple.
FIT_VARIANTS = ("Peak Fit (Deconvolution)",)


@dataclass
class Reduced:
    df: pd.DataFrame
    spec: ChartSpec
    shown_series: int  # series drawn in the preview
    total_series: int  # series in the real chart
    rows: int  # rows of the real data

    @property
    def note(self) -> str:
        """A short line for under the preview, or "" when nothing was left out."""
        parts = []
        if self.shown_series < self.total_series:
            parts.append(f"first {self.shown_series} of {self.total_series} series")
        if len(self.df) < self.rows:
            parts.append(f"{len(self.df):,} of {self.rows:,} points")
        return ("Quick preview: " + ", ".join(parts)) if parts else ""


def reduce(df: pd.DataFrame, spec: ChartSpec, max_points: int = 400, max_series: int = 8,
           image_rows: int = 64, sample_points: int = 1500) -> Reduced:
    """A reduced copy of ``df`` and ``spec`` that draws a look-alike chart quickly."""
    small = spec.copy()
    total = len(spec.y)
    if spec.chart_family in IMAGE_FAMILIES:
        max_series = image_rows
    elif spec.variant in FIT_VARIANTS:
        max_series, max_points = min(max_series, 2), min(max_points, 300)
    categories = spec.chart_family in CATEGORY_FAMILIES or spec.variant in CATEGORY_VARIANTS
    if categories:
        max_points = min(max_points, MAX_CATEGORIES)
    small.y = _pick_series(spec, max_series)
    if spec.secondary_y:
        small.secondary_y = [c for c in spec.secondary_y if c in small.y]
    n = len(df)
    work = df
    if spec.x is None and n > max_points:
        # Row numbers are the X values: keep the real ones, not 1..len(preview)
        work = df.copy()
        if not (df.attrs.get("pgs_row_x") and INDEX_LABEL in df.columns):
            work[INDEX_LABEL] = np.arange(1, n + 1)
        work.attrs = {**df.attrs, "pgs_row_x": True}

    agg = spec.transforms.get("aggregate", "none")
    if n <= max_points:
        out = work
    elif categories:
        out = work.iloc[_stride(n, max_points)]
    elif spec.chart_family == "Statistical" or agg != "none" or spec.group:
        # distributions, groups and averages: an even sample keeps their shape
        out = work.iloc[_stride(n, sample_points)] if n > sample_points else work
    elif spec.chart_family in IMAGE_FAMILIES:
        out = _bucket_mean(work, max_points)
    else:
        out = work.iloc[_min_max_rows(work, small, max_points)]
    if out is not df:
        out.attrs = dict(work.attrs)
    return Reduced(out, small, len(small.y), total, n)


def fingerprint(df: pd.DataFrame | None, spec: ChartSpec) -> str:
    """A key for cached previews: changes when the data or the chart's settings
    (other than its type) change."""
    h = hashlib.blake2b(digest_size=16)
    if df is not None:
        h.update(repr((df.shape, list(map(str, df.columns)), sorted(df.attrs.items()))).encode())
        try:
            h.update(pd.util.hash_pandas_object(df, index=False).to_numpy().tobytes())
        except TypeError:  # unhashable cells (lists...): fall back to the text
            h.update(df.to_csv(index=False).encode())
    d = spec.to_dict()
    d.pop("chart_family", None)
    d.pop("variant", None)
    h.update(repr(d).encode())
    return h.hexdigest()


# ---------------------------------------------------------------------------


def _pick_series(spec: ChartSpec, cap: int) -> list[str]:
    ys = list(spec.y)
    if len(ys) <= cap:
        return ys
    if spec.chart_family in IMAGE_FAMILIES:
        idx = np.unique(np.linspace(0, len(ys) - 1, cap).round().astype(int))
        return [ys[i] for i in idx]
    keep = ys[:cap]
    # keep a series on the right axis so "Two Y Axes" still has one
    second = [c for c in spec.secondary_y if c in ys]
    if second and not any(c in keep for c in second):
        keep[-1] = second[0]
    return keep


def _stride(n: int, count: int) -> np.ndarray:
    return np.unique(np.linspace(0, n - 1, count).round().astype(int))


def _min_max_rows(df: pd.DataFrame, spec: ChartSpec, max_points: int) -> np.ndarray:
    """Positions of the first, last, lowest and highest row of each stretch of
    rows, for every series: the outline of each line survives."""
    n = len(df)
    buckets = max(1, max_points // 2)
    size = int(np.ceil(n / buckets))
    keep = [np.array([0, n - 1])]
    cols = [c for c in spec.y if c in df.columns and pd.api.types.is_numeric_dtype(df[c])]
    pad = buckets * size - n
    starts = np.arange(buckets) * size
    for c in cols:
        v = df[c].to_numpy(dtype=float, na_value=np.nan)
        v = np.concatenate([v, np.full(pad, np.nan)]).reshape(buckets, size)
        empty = np.isnan(v).all(axis=1)
        lo = np.where(np.isnan(v), np.inf, v).argmin(axis=1)
        hi = np.where(np.isnan(v), -np.inf, v).argmax(axis=1)
        keep += [(starts + lo)[~empty], (starts + hi)[~empty]]
    if not cols:  # nothing numeric to follow: just thin the rows out
        keep.append(_stride(n, max_points))
    rows = np.unique(np.concatenate(keep))
    return rows[rows < n]


def _bucket_mean(df: pd.DataFrame, max_points: int) -> pd.DataFrame:
    """Average every stretch of rows (images and surfaces): narrow features
    stay visible, only blurred a little."""
    n = len(df)
    groups = np.arange(n) * max_points // n
    num = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])
           and not pd.api.types.is_bool_dtype(df[c])]
    other = [c for c in df.columns if c not in num]
    g = df.groupby(groups, sort=True)
    parts = [g[num].mean()] if num else []
    if other:
        parts.append(g[other].first())
    out = pd.concat(parts, axis=1)[list(df.columns)].reset_index(drop=True)
    return out
