"""Distribution charts (Histogram, Box and Whisker, Violin, Raincloud): the
numbers behind them, without Qt or matplotlib.

Each selected Y column is one group of values; with a Group column, the
first Y column is split into one group per group value instead.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass
class BoxStats:
    median: float
    q1: float
    q3: float
    whisker_lo: float
    whisker_hi: float
    mean: float
    outliers: np.ndarray
    n: int


def distribution_groups(df: pd.DataFrame, y: list[str], group: str | None
                        ) -> dict[str, np.ndarray]:
    """``{name: finite values}`` in display order."""
    out: dict[str, np.ndarray] = {}
    if group and y:
        col = y[0]
        for key, part in df.groupby(group, sort=False)[col]:
            out[str(key)] = _finite(part)
    else:
        for col in y:
            if col in df:
                out[col] = _finite(df[col])
    return out


def _finite(s: pd.Series) -> np.ndarray:
    v = pd.to_numeric(s, errors="coerce").to_numpy(dtype=float)
    return v[np.isfinite(v)]


def box_stats(v: np.ndarray, whis: float = 1.5) -> BoxStats | None:
    """Tukey box: quartiles, whiskers at the furthest points within ``whis`` IQR."""
    if v.size == 0:
        return None
    q1, med, q3 = np.percentile(v, [25, 50, 75])
    iqr = q3 - q1
    lo_lim, hi_lim = q1 - whis * iqr, q3 + whis * iqr
    inside = v[(v >= lo_lim) & (v <= hi_lim)]
    lo = float(inside.min()) if inside.size else float(q1)
    hi = float(inside.max()) if inside.size else float(q3)
    return BoxStats(float(med), float(q1), float(q3), lo, hi, float(v.mean()),
                    v[(v < lo_lim) | (v > hi_lim)], int(v.size))


def bandwidth(v: np.ndarray) -> float:
    """Silverman's rule of thumb (robust to outliers), never zero."""
    n = v.size
    if n < 2:
        return 1.0
    sd = v.std(ddof=1)
    iqr = np.subtract(*np.percentile(v, [75, 25]))
    spread = min(sd, iqr / 1.349) if iqr > 0 else sd
    bw = 0.9 * spread * n ** -0.2
    if not np.isfinite(bw) or bw <= 0:
        bw = abs(v.mean()) * 0.05 or 1.0
    return float(bw)


def kde(v: np.ndarray, grid: np.ndarray, bw: float | None = None) -> np.ndarray:
    """Gaussian kernel density of ``v`` on ``grid`` (integrates to 1)."""
    if v.size == 0:
        return np.zeros_like(grid)
    h = bw or bandwidth(v)
    z = (grid[:, None] - v[None, :]) / h
    return np.exp(-0.5 * z ** 2).sum(axis=1) / (v.size * h * np.sqrt(2 * np.pi))


def kde_grid(v: np.ndarray, points: int = 200, bw: float | None = None) -> np.ndarray:
    """Grid that covers the data plus three bandwidths each side."""
    h = bw or bandwidth(v)
    return np.linspace(v.min() - 3 * h, v.max() + 3 * h, points)


def histogram_bins(groups: dict[str, np.ndarray], bins: int | None) -> np.ndarray:
    """Shared bin edges for all groups (numpy's 'auto' rule unless a count is given)."""
    allv = np.concatenate([v for v in groups.values() if v.size] or [np.array([0.0, 1.0])])
    if bins and bins > 0:
        return np.histogram_bin_edges(allv, bins=int(bins))
    return np.histogram_bin_edges(allv, bins="auto")


def jitter(n: int, width: float, seed: int = 0) -> np.ndarray:
    """Repeatable horizontal scatter for raw points."""
    return (np.random.default_rng(seed).random(n) - 0.5) * width
