"""Plot engine: ``(DataFrame, ChartSpec) -> matplotlib Figure``. No Qt here.

Use :func:`render` to get a standalone Figure (scripts, tests, batch export),
or :func:`draw` to draw onto an existing Figure (the GUI canvas reuses one).
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

import numpy as np
import pandas as pd
from matplotlib.figure import Figure
from matplotlib.axes import Axes
import matplotlib as mpl

from .chart_spec import ChartSpec, StyleOptions
from .transforms import PlotData, percent_of_total, prepare

#: Colour-blind-safe qualitative palettes.
PALETTES: dict[str, list[str]] = {
    # Okabe & Ito (2008), reordered so the first colours carry most contrast.
    "okabe-ito": ["#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7",
                  "#56B4E9", "#F0E442", "#000000"],
    "tableau": ["#4E79A7", "#F28E2B", "#E15759", "#76B7B2", "#59A14F",
                "#EDC948", "#B07AA1", "#FF9DA7", "#9C755F", "#BAB0AC"],
    "grayscale": ["#000000", "#555555", "#888888", "#BBBBBB"],
}


@contextmanager
def publication_style(style: StyleOptions) -> Iterator[None]:
    """Temporarily apply clean, journal-friendly rcParams."""
    colors = PALETTES.get(style.palette, PALETTES["okabe-ito"])
    rc = {
        "font.size": style.font_size,
        "axes.titlesize": style.font_size * 1.2,
        "axes.labelsize": style.font_size,
        "xtick.labelsize": style.font_size * 0.9,
        "ytick.labelsize": style.font_size * 0.9,
        "legend.fontsize": style.font_size * 0.9,
        "legend.frameon": False,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.linewidth": 0.8,
        "axes.prop_cycle": mpl.cycler(color=colors),
        "grid.color": "#d9d9d9",
        "grid.linewidth": 0.6,
        "xtick.direction": "out",
        "ytick.direction": "out",
        "lines.linewidth": style.line_width,
        "lines.markersize": style.marker_size,
        "svg.fonttype": "none",  # keep text editable in SVG
        "pdf.fonttype": 42,  # embed TrueType so journals accept the PDF
        "savefig.bbox": "tight",
    }
    with mpl.rc_context(rc):
        yield


def render(df: pd.DataFrame, spec: ChartSpec) -> Figure:
    """Return a new Figure for ``spec`` drawn from ``df``."""
    s = spec.style
    fig = Figure(figsize=(s.figure_width_in, s.figure_height_in), dpi=s.dpi)
    draw(fig, df, spec)
    return fig


def export(df: pd.DataFrame, spec: ChartSpec, path: str, dpi: int | None = None) -> Figure:
    """Render ``spec`` and save it to ``path`` (format from the extension).

    Saving happens inside the style context so SVG/PDF font settings apply.
    PNG defaults to 300 dpi; vector formats ignore dpi for everything but
    embedded images.
    """
    fig = render(df, spec)
    if dpi is None:
        dpi = 300 if str(path).lower().endswith(".png") else spec.style.dpi
    with publication_style(spec.style):
        fig.savefig(path, dpi=dpi, bbox_inches="tight")
    return fig


def draw(fig: Figure, df: pd.DataFrame, spec: ChartSpec) -> PlotData:
    """Clear ``fig`` and draw ``spec`` onto it. Returns the prepared data."""
    problems = spec.validate(df)
    if problems:
        raise ValueError("\n".join(problems))

    data = prepare(df, spec)
    with publication_style(spec.style):
        fig.clear()
        ax = fig.add_subplot(111)
        if spec.chart_family == "Line":
            _draw_line(ax, data, spec)
        elif spec.chart_family == "Bar/Column":
            _draw_bar(ax, data, spec)
        else:  # validate() already rejects this; keep a clear message anyway
            raise ValueError(f"{spec.chart_family} charts are not implemented yet.")
        _decorate(ax, data, spec)
        try:
            fig.tight_layout()
        except (ValueError, RuntimeError):
            pass
    return data


# ---------------------------------------------------------------------------
# Families
# ---------------------------------------------------------------------------


def _draw_line(ax: Axes, data: PlotData, spec: ChartSpec) -> None:
    values, errors = data.values, data.errors
    x = _x_positions(data)
    variant = spec.variant

    if variant == "Stacked Area":
        filled = values.fillna(0.0)
        ax.stackplot(x, filled.T.to_numpy(), labels=list(values.columns), alpha=0.85,
                     linewidth=0.5, edgecolor="white")
        _category_ticks(ax, data)
        return

    marker = "o" if variant == "Line with Markers" else None
    for col in values.columns:
        y = values[col].to_numpy(dtype=float)
        if variant == "Step":
            (line,) = ax.step(x, y, where="mid", label=col)
        else:
            (line,) = ax.plot(x, y, marker=marker, label=col)
        if errors is not None and col in errors:
            err = errors[col].to_numpy(dtype=float)
            ax.fill_between(x, y - err, y + err, color=line.get_color(), alpha=0.18,
                            linewidth=0, step="mid" if variant == "Step" else None)
    _category_ticks(ax, data)


def _draw_bar(ax: Axes, data: PlotData, spec: ChartSpec) -> None:
    variant = spec.variant
    horizontal = "Bar" in variant.split()[-1:]  # "... Bar" vs "... Column"
    percent = variant.startswith("100%")
    stacked = "Stacked" in variant

    values = data.values
    errors = data.errors
    if percent:
        values = percent_of_total(values.fillna(0.0))
        errors = None  # errors are meaningless after normalising
    n_cat, n_ser = values.shape
    pos = np.arange(n_cat)
    slot = max(0.05, min(spec.style.bar_width, 1.0))

    bar = ax.barh if horizontal else ax.bar
    err_kw = {"ecolor": "#333333", "capsize": 2.5, "elinewidth": 0.8}

    if stacked:
        base_pos = np.zeros(n_cat)
        base_neg = np.zeros(n_cat)
        for col in values.columns:
            v = values[col].fillna(0.0).to_numpy(dtype=float)
            base = np.where(v >= 0, base_pos, base_neg)
            kw = {"left": base} if horizontal else {"bottom": base}
            bar(pos, v, slot, label=col, edgecolor="white", linewidth=0.5, **kw)
            base_pos = base_pos + np.clip(v, 0, None)
            base_neg = base_neg + np.clip(v, None, 0)
    else:
        width = slot / max(n_ser, 1)
        for i, col in enumerate(values.columns):
            offset = (i - (n_ser - 1) / 2) * width
            v = values[col].to_numpy(dtype=float)
            err = None
            if errors is not None and col in errors:
                err = errors[col].to_numpy(dtype=float)
            ekw = {"xerr" if horizontal else "yerr": err}
            bar(pos + offset, v, width, label=col, error_kw=err_kw, **ekw)

    labels = [_fmt_tick(v) for v in values.index]
    if horizontal:
        ax.set_yticks(pos, labels)
        ax.invert_yaxis()  # first category on top, like Excel/reading order
        ax.axvline(0, color="#333333", linewidth=0.8)
    else:
        ax.set_xticks(pos, labels)
        ax.axhline(0, color="#333333", linewidth=0.8)
        if n_cat > 8 or max((len(l) for l in labels), default=0) > 8:
            for lbl in ax.get_xticklabels():
                lbl.set_rotation(35)
                lbl.set_horizontalalignment("right")
    if percent:
        axis = ax.xaxis if horizontal else ax.yaxis
        axis.set_major_formatter(mpl.ticker.PercentFormatter(100))
        (ax.set_xlim if horizontal else ax.set_ylim)(0, 100)


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _x_positions(data: PlotData) -> np.ndarray:
    if data.x_is_numeric:
        return data.values.index.to_numpy(dtype=float)
    return np.arange(len(data.values.index))


def _category_ticks(ax: Axes, data: PlotData) -> None:
    if data.x_is_numeric:
        return
    labels = [_fmt_tick(v) for v in data.values.index]
    pos = np.arange(len(labels))
    step = max(1, len(labels) // 15)  # avoid unreadable crowds of labels
    ax.set_xticks(pos[::step], labels[::step])
    if len(labels) > 8:
        for lbl in ax.get_xticklabels():
            lbl.set_rotation(35)
            lbl.set_horizontalalignment("right")


def _fmt_tick(v: object) -> str:
    if isinstance(v, (float, np.floating)) and float(v).is_integer():
        return str(int(v))
    return str(v)


def _decorate(ax: Axes, data: PlotData, spec: ChartSpec) -> None:
    s = spec.style
    horizontal = spec.chart_family == "Bar/Column" and spec.variant.endswith("Bar")
    y_default = spec.y[0] if len(spec.y) == 1 else ""
    agg = spec.transforms.get("aggregate", "none")
    if y_default and agg not in ("none",):
        y_default = f"{y_default} ({agg})"
    if spec.variant.startswith("100%"):
        y_default = "Share of total"
    xlabel = s.xlabel or data.x_label
    ylabel = s.ylabel or y_default
    if horizontal:
        xlabel, ylabel = ylabel, xlabel
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    if s.title:
        ax.set_title(s.title, loc="left", fontweight="bold")
    if s.grid:
        ax.grid(True, axis="x" if horizontal else "y")
        ax.set_axisbelow(True)
    if s.legend and len(data.values.columns) > 1:
        ax.legend(loc=s.legend_loc, title=spec.group or None)
