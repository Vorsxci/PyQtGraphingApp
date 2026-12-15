"""Plot engine: ``(DataFrame, ChartSpec) -> matplotlib Figure``. No Qt here.

Use :func:`render` to get a standalone Figure (scripts, tests, batch export),
:func:`draw` to draw onto an existing Figure (the GUI canvas reuses one),
:func:`render_png` for thumbnails, and :func:`hit_test` to find which chart
element is under a mouse position (used for click-to-format).

Every artist that the user can format carries a ``gid`` naming its element:
``chart_area``, ``plot_area``, ``title``, ``axis_title_x``, ``axis_title_y``,
``legend``, ``series:<name>``, ``errorbars:<name>``, ``trendline:<name>``,
``annotation:<index>`` (user text, pinned points and pen strokes).
"""

from __future__ import annotations

import io
from contextlib import contextmanager
from typing import Iterator

import matplotlib as mpl
import matplotlib.transforms as mtransforms
import numpy as np
import pandas as pd
from matplotlib.axes import Axes
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.patches import FancyBboxPatch, Patch, Rectangle

from .chart_spec import (
    DASH_STYLES,
    LEGEND_STYLES,
    MARKER_SHAPES,
    ChartSpec,
    SeriesStyle,
    StyleOptions,
)
from . import distributions as dist
from .transforms import PlotData, fit_trendline, percent_of_total, prepare, smooth_curve
from .sources import legend_suffix

#: Colour-blind-safe qualitative palettes (plus Excel's for familiarity).
#: Heatmap colour scales offered in the Format pane (perceptually even ones first).
COLORMAPS: tuple[str, ...] = ("viridis", "inferno", "magma", "plasma", "cividis", "gray",
                              "Greys", "hot", "turbo", "coolwarm", "RdBu_r", "jet")

PALETTES: dict[str, list[str]] = {
    # Okabe & Ito (2008), reordered so the first colours carry most contrast.
    "okabe-ito": ["#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7",
                  "#56B4E9", "#F0E442", "#000000"],
    "excel": ["#156082", "#E97132", "#196B24", "#0F9ED5", "#A02B93", "#4EA72E"],
    "tableau": ["#4E79A7", "#F28E2B", "#E15759", "#76B7B2", "#59A14F",
                "#EDC948", "#B07AA1", "#FF9DA7", "#9C755F", "#BAB0AC"],
    "grayscale": ["#000000", "#555555", "#888888", "#BBBBBB"],
}

#: Marker shapes used, in turn, for scatter series whose marker is "automatic".
AUTO_MARKERS = ["o", "s", "D", "^", "v", "x", "*", "+"]

_CAPS = {"round": "round", "flat": "butt", "square": "projecting"}

# variant: (line, markers, smooth, step)
_LINE_VARIANTS = {
    "Line": (True, False, False, False),
    "Line with Markers": (True, True, False, False),
    "Step": (True, False, False, True),
    "Scatter": (False, True, False, False),
    "Scatter with Smooth Lines and Markers": (True, True, True, False),
    "Scatter with Smooth Lines": (True, False, True, False),
    "Scatter with Straight Lines and Markers": (True, True, False, False),
    "Scatter with Straight Lines": (True, False, False, False),
    "Area": (True, False, False, False),
    "Range Area (Between Two Series)": (True, False, False, False),
    "Stem (Drop Lines)": (False, False, False, False),
    "Stem with Markers": (False, True, False, False),
    "Offset Lines (Waterfall)": (True, False, False, False),
    "Bubble": (False, True, False, False),
    "Two Y Axes": (True, True, False, False),
    "Log-Log": (True, True, False, False),
    "Semi-Log (Log Y)": (True, True, False, False),
    "Semi-Log (Log X)": (True, True, False, False),
    "Peak Fit (Deconvolution)": (False, True, False, False),
}

#: Variants that put one or both axes on a log scale (on top of Format Axis).
LOG_VARIANTS: dict[str, tuple[bool, bool]] = {
    "Log-Log": (True, True), "Semi-Log (Log Y)": (False, True), "Semi-Log (Log X)": (True, False)}
STEM_VARIANTS = ("Stem (Drop Lines)", "Stem with Markers")
WATERFALL = "Offset Lines (Waterfall)"
PANELS = "Stacked Panels (Shared X)"
PEAK_FIT = "Peak Fit (Deconvolution)"
#: Charts without ordinary X/Y axes: only their title and legend are decorated.
FREE_FORM = ("Polar", "Ternary", "3D")


def bubble_size_column(spec: ChartSpec) -> str | None:
    """Bubble charts: the column that sets bubble size (Z, else the last Y column).
    3D Scatter / 3D Line: the Z column, chosen the same way."""
    if spec.variant not in ("Bubble", "3D Scatter", "3D Line") and not (
            spec.chart_family == "3D" and spec.z):
        return None
    if spec.z:
        return spec.z
    return spec.y[-1] if len(spec.y) >= 2 else None


def secondary_series(spec: ChartSpec, names: list[str]) -> list[str]:
    """Series drawn against the right-hand (Y2) axis."""
    if spec.chart_family not in ("Line", "X Y (Scatter)") or spec.variant in (
            WATERFALL, "Stacked Area", "Bubble", PANELS, PEAK_FIT) or len(names) < 2:
        return []
    sec = [n for n in names if n in spec.secondary_y]
    if not sec and spec.variant == "Two Y Axes":
        sec = [names[-1]]
    return sec if len(sec) < len(names) else []  # keep at least one on the left


def series_transform(fig: Figure, name: str | None):
    """Data -> display transform a series was drawn with (Y2 axis, waterfall offset)."""
    trans = getattr(fig, "_pgs_series_trans", {})
    if name in trans:
        return trans[name]
    return fig.axes[0].transData if fig.axes else None


def secondary_axes(fig: Figure) -> Axes | None:
    return getattr(fig.axes[0], "_pgs_y2", None) if fig.axes else None


def palette_colors(name: str) -> list[str]:
    return PALETTES.get(name, PALETTES["okabe-ito"])


@contextmanager
def publication_style(style: StyleOptions) -> Iterator[None]:
    """Temporarily apply clean, journal-friendly rcParams."""
    rc = {
        "font.size": style.font_size,
        "font.family": style.font_family,
        "axes.titlesize": style.title_size or style.font_size * 1.2,
        "axes.labelsize": style.font_size,
        "xtick.labelsize": style.font_size * 0.9,
        "ytick.labelsize": style.font_size * 0.9,
        "legend.fontsize": style.font_size * 0.9,
        "legend.frameon": False,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.linewidth": 0.8,
        "axes.prop_cycle": mpl.cycler(color=palette_colors(style.palette)),
        "grid.color": "#d9d9d9",
        "grid.linewidth": 0.6,
        "xtick.direction": "out",
        "ytick.direction": "out",
        "lines.linewidth": style.line_width,
        "lines.markersize": style.marker_size,
        "svg.fonttype": "none",  # keep text editable in SVG
        "pdf.fonttype": 42,  # embed TrueType so journals accept the PDF
    }
    with mpl.rc_context(rc):
        yield


# ---------------------------------------------------------------------------
# Public entry points
# ---------------------------------------------------------------------------


def render(df: pd.DataFrame, spec: ChartSpec) -> Figure:
    """Return a new Figure for ``spec`` drawn from ``df``."""
    s = spec.style
    fig = Figure(figsize=(s.figure_width_in, s.figure_height_in), dpi=s.dpi)
    draw(fig, df, spec)
    return fig


def export(df: pd.DataFrame, spec: ChartSpec, path, dpi: int | None = None,
           quality: int = 95, fmt: str | None = None) -> Figure:
    """Render ``spec`` and save it to ``path`` (a file path or a binary stream).

    The format comes from ``fmt`` or the file extension: png, jpg, svg or pdf.
    Saving happens inside the style context so SVG/PDF font settings apply.
    PNG/JPG default to 300 dpi; ``quality`` (1-100) applies to JPG.
    """
    fig = render(df, spec)
    fmt = (fmt or str(path).rsplit(".", 1)[-1]).lower().replace("jpeg", "jpg")
    if dpi is None:
        dpi = 300 if fmt in ("png", "jpg") else spec.style.dpi
    kwargs = {}
    face = fig.get_facecolor()
    if fmt == "jpg":
        kwargs["pil_kwargs"] = {"quality": int(quality)}
        if face[3] == 0:  # JPG has no transparency: "No Fill" becomes white
            face = "white"
    with publication_style(spec.style):
        # "No fill" backgrounds stay transparent in PNG/SVG/PDF.
        # The legend, titles etc. (the default) plus point labels and text boxes, which
        # stay out of the layout: passing only the labels would crop an outside legend.
        extra = [*fig.get_default_bbox_extra_artists(), *label_artists(fig)]
        fig.savefig(path, dpi=dpi, bbox_inches="tight", bbox_extra_artists=extra,
                    facecolor=face,
                    edgecolor="none", format=fmt if fmt != "jpg" else "jpeg", **kwargs)
    return fig


def render_svg(df: pd.DataFrame, spec: ChartSpec, width_in: float, height_in: float) -> bytes:
    """Render ``spec`` as SVG at exactly ``width_in`` x ``height_in``.

    Used by the Figure sheet: the size is the size on the page, so fonts keep
    their point size. Text is drawn as outlines so it looks the same wherever
    the SVG is shown.
    """
    import io

    import matplotlib

    sized = spec.copy()
    sized.style.figure_width_in = max(0.3, width_in)
    sized.style.figure_height_in = max(0.3, height_in)
    fig = render(df, sized)
    buf = io.BytesIO()
    with publication_style(sized.style), matplotlib.rc_context({"svg.fonttype": "path"}):
        fig.savefig(buf, format="svg", facecolor=fig.get_facecolor(), edgecolor="none")
    return buf.getvalue()


def render_png(df: pd.DataFrame, spec: ChartSpec, width_px: int, height_px: int,
               dpi: int = 100) -> bytes:
    """Render ``spec`` to PNG bytes of ``width_px`` x ``height_px``.

    Fonts, lines and markers are scaled down for small sizes so thumbnails
    look like miniatures of the full chart (as in Excel's Change Chart Type).
    """
    small = spec.copy()
    scale = min(1.0, 1.4 * width_px / (small.style.figure_width_in * dpi))
    s = small.style
    s.font_size = max(3.5, s.font_size * scale)
    if s.title_size:
        s.title_size = max(4.0, s.title_size * scale)
    s.line_width = max(0.6, s.line_width * scale)
    s.marker_size = max(1.5, s.marker_size * scale)
    for st in small.series.values():
        if st.width:
            st.width = max(0.6, st.width * scale)
        if st.marker_size:
            st.marker_size = max(1.5, st.marker_size * scale)
    small.elements.data_labels = "none"  # unreadable at thumbnail size
    small.annotations = []
    for st in small.series.values():
        st.trend_show_equation = st.trend_show_r2 = False
    fig = Figure(figsize=(width_px / dpi, height_px / dpi), dpi=dpi)
    draw(fig, df, small)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=dpi, facecolor=fig.get_facecolor())
    return buf.getvalue()


def draw(fig: Figure, df: pd.DataFrame, spec: ChartSpec) -> PlotData:
    """Clear ``fig`` and draw ``spec`` onto it. Returns the prepared data."""
    problems = spec.validate(df)
    if problems:
        raise ValueError("\n".join(problems))
    if spec.style.inverted and spec.style.inverted_settings:
        # The finished chart is flipped black <-> white (invert_colors), which turns
        # the automatic colours around. Colours the user set are flipped here first,
        # so they come out exactly as chosen: white shows as white.
        from .chart_spec import swap_black_and_white
        spec = spec.copy()
        swap_black_and_white(spec)

    size_col = bubble_size_column(spec)
    if spec.chart_family == "Statistical":
        data = distribution_data(df, spec)
    elif spec.chart_family == "Ternary":
        data = ternary_data(df, spec)
    elif size_col and size_col not in spec.y:  # a Z column that is not a series
        with_size = spec.copy()
        with_size.y = [*spec.y, size_col]
        data = prepare(df, with_size)
    else:
        data = prepare(df, spec)
    with publication_style(spec.style):
        fig.clear()
        fig.set_facecolor(spec.style.background)
        fig.patch.set_gid("chart_area")
        projection = {"Polar": "polar", "3D": "3d"}.get(spec.chart_family)
        ax = fig.add_subplot(111, projection=projection)
        ax.set_facecolor(spec.style.plot_background)
        ax.patch.set_gid("plot_area")
        fig._pgs_series_trans = {}
        if spec.chart_family in ("Line", "X Y (Scatter)"):
            if spec.variant == "Stacked Area":
                handles = _draw_area(ax, data, spec)
            elif spec.variant == "Bubble":
                handles = _draw_bubbles(ax, data, spec)
            elif spec.variant == PANELS:
                handles = _draw_panels(ax, data, spec)
            elif spec.variant == PEAK_FIT:
                handles = _draw_peak_fit(ax, data, spec)
            else:
                handles = _draw_lines(ax, data, spec)
        elif spec.chart_family == "Bar/Column":
            handles = _draw_bar(ax, data, spec)
        elif spec.chart_family == "Heatmap":
            handles = _draw_heatmap(ax, data, spec)
        elif spec.chart_family == "Statistical":
            handles = _draw_distribution(ax, data, spec)
        elif spec.chart_family == "Polar":
            handles = _draw_polar(ax, data, spec)
        elif spec.chart_family == "Ternary":
            handles = _draw_ternary(ax, data, spec)
        elif spec.chart_family == "Energy Diagram":
            handles = _draw_energy(ax, data, spec)
        elif spec.chart_family == "Method Comparison":
            handles = _draw_comparison(ax, data, spec)
        elif spec.chart_family == "3D":
            handles = _draw_3d(ax, data, spec)
        else:  # validate() already rejects this; keep a clear message anyway
            raise ValueError(f"{spec.chart_family} charts are not implemented yet.")
        _decorate(ax, data, spec, handles)
        draw_annotations(fig, ax, data, spec)
        try:
            fig.tight_layout()
        except (ValueError, RuntimeError):
            pass
        if spec.style.plot_rect and len(spec.style.plot_rect) == 4:
            ax.set_position(spec.style.plot_rect)  # the plot area was dragged/resized
        else:
            make_room_for_moved_titles(fig, ax)
            keep_labels_inside(fig, ax)
        if spec.style.inverted:
            invert_colors(fig)
    return data


def _flip_grey(rgba):
    """White <-> black (and every grey to its opposite); colours stay as they are."""
    r, g, b, a = rgba
    if a == 0 or max(r, g, b) - min(r, g, b) > 0.06:
        return rgba
    return (1 - r, 1 - g, 1 - b, a)


def invert_colors(fig: Figure) -> None:
    """High-contrast version of the drawn chart: black background, white text,
    axes and gridlines, for presentations that ask for dark graphs. Only
    black, white and greys are flipped, so series colours are kept (a black
    series turns white). "No Fill" stays transparent."""
    from matplotlib.collections import Collection
    from matplotlib.colors import to_rgba
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch
    from matplotlib.text import Text

    def flip(c):
        if isinstance(c, str) and c.lower() == "none":
            return c
        return _flip_grey(to_rgba(c))

    for artist in fig.findobj():
        if isinstance(artist, Text):
            artist.set_color(flip(artist.get_color()))
            box = artist.get_bbox_patch()
            if box is not None:
                box.set_facecolor(flip(box.get_facecolor()))
                box.set_edgecolor(flip(box.get_edgecolor()))
        elif isinstance(artist, Line2D):
            artist.set_color(flip(artist.get_color()))
            artist.set_markerfacecolor(flip(artist.get_markerfacecolor()))
            artist.set_markeredgecolor(flip(artist.get_markeredgecolor()))
        elif isinstance(artist, Patch):
            artist.set_facecolor(flip(artist.get_facecolor()))
            artist.set_edgecolor(flip(artist.get_edgecolor()))
        elif isinstance(artist, Collection):
            if artist.get_array() is not None:
                continue  # heatmap cells: their colours are data, keep the colour scale
            if len(artist.get_facecolor()):
                artist.set_facecolor([_flip_grey(tuple(c)) for c in artist.get_facecolor()])
            if len(artist.get_edgecolor()):
                artist.set_edgecolor([_flip_grey(tuple(c)) for c in artist.get_edgecolor()])
    # Ticks are made again whenever the view changes: set their colours on the axis too.
    for ax in fig.axes:
        for axis, which in ((ax.xaxis, "x"), (ax.yaxis, "y")):
            ticks = axis.get_major_ticks()
            if not ticks:
                continue
            t = ticks[0]
            ax.tick_params(axis=which, which="both", color=t.tick1line.get_color(),
                           labelcolor=t.label1.get_color(), grid_color=t.gridline.get_color())


def label_artists(fig: Figure) -> list:
    """Point labels, their rings and connectors, and text boxes: what the
    layout ignores but an export must still show in full."""
    out = []
    for ax in fig.axes:
        for artist in (*ax.texts, *ax.lines, *ax.patches, *ax.artists):
            gid = artist.get_gid() or ""
            if gid.startswith("annotation:") and artist.get_visible():
                a_kind = getattr(artist, "_pgs_kind", "")
                if a_kind != "stroke":
                    out.append(artist)
    return out


def keep_labels_inside(fig: Figure, ax: Axes, gap_pt: float = 3.0) -> None:
    """Shrink the plot area so point labels and text boxes that stick out of
    the chart fit inside it, so a copy, an export or the Figure sheet never
    cuts them off. Labels move with their points, hence the few passes."""
    arts = label_artists(fig)
    if not arts:
        return
    renderer = fig.canvas.get_renderer() if hasattr(fig.canvas, "get_renderer") else fig._get_renderer()  # noqa: SLF001
    gap = gap_pt * fig.dpi / 72.0
    page = fig.bbox
    for _ in range(5):
        try:
            box = mtransforms.Bbox.union([a.get_window_extent(renderer) for a in arts])
        except Exception:  # noqa: BLE001 - an artist that can't report its extent
            return
        left = max(0.0, page.x0 + gap - box.x0)
        right = max(0.0, box.x1 - (page.x1 - gap))
        bottom = max(0.0, page.y0 + gap - box.y0)
        top = max(0.0, box.y1 - (page.y1 - gap))
        if max(left, right, bottom, top) < 0.5:
            return
        pos = ax.get_position()
        fw, fh = page.width, page.height
        x0, x1 = pos.x0 + left / fw, pos.x1 - right / fw
        y0, y1 = pos.y0 + bottom / fh, pos.y1 - top / fh
        if x1 - x0 < 0.15 or y1 - y0 < 0.15:
            return  # a label far off the chart: don't squash the plot to nothing
        ax.set_position(mtransforms.Bbox.from_extents(x0, y0, x1, y1))


def make_room_for_moved_titles(fig: Figure, ax: Axes, gap_pt: float = 4.0) -> None:
    """Shrink the plot area just enough that titles dragged into the margins
    don't overlap it (or its tick labels).

    The layout above ignores dragged titles, so the result depends only on where
    they are now: drag a title outwards and the plot grows back, drag it in
    and the plot makes room. A title dropped inside the plot area is left
    there on top of the plot, on purpose.
    """
    moved = [t for t in ax.texts if t.get_gid() in ("title", "axis_title_x", "axis_title_y")]
    if not moved:
        return
    renderer = fig.canvas.get_renderer() if hasattr(fig.canvas, "get_renderer") else fig._get_renderer()  # noqa: SLF001
    gap = gap_pt * fig.dpi / 72.0
    pos = ax.get_position()
    fw, fh = fig.bbox.width, fig.bbox.height
    for _ in range(2):  # tick labels move with the plot: a second pass settles it
        frame = ax.get_window_extent(renderer)
        # the plot with its tick labels, without the moved titles
        for t in moved:
            t.set_in_layout(False)
        inner = ax.get_tightbbox(renderer, bbox_extra_artists=[])
        left, right, bottom, top = 0.0, 0.0, 0.0, 0.0
        for t in moved:
            tb = t.get_window_extent(renderer)
            cx, cy = (tb.x0 + tb.x1) / 2, (tb.y0 + tb.y1) / 2
            if (tb.x0 >= frame.x0 and tb.x1 <= frame.x1 and tb.y0 >= frame.y0
                    and tb.y1 <= frame.y1):
                continue  # dropped on the plot itself: an overlay
            mx, my = (frame.x0 + frame.x1) / 2, (frame.y0 + frame.y1) / 2
            if tb.y1 > inner.y0 and tb.y0 < inner.y1:  # level with the plot
                if tb.x0 < frame.x0 and cx < mx:
                    left = max(left, tb.x1 + gap - inner.x0)
                elif tb.x1 > frame.x1 and cx > mx:
                    right = max(right, inner.x1 - (tb.x0 - gap))
            if tb.x1 > inner.x0 and tb.x0 < inner.x1:  # above or below it
                if tb.y0 < frame.y0 and cy < my:
                    bottom = max(bottom, tb.y1 + gap - inner.y0)
                elif tb.y1 > frame.y1 and cy > my:
                    top = max(top, inner.y1 - (tb.y0 - gap))
        if not any(v > 0.5 for v in (left, right, bottom, top)):
            break
        x0 = pos.x0 + max(left, 0) / fw
        x1 = pos.x1 - max(right, 0) / fw
        y0 = pos.y0 + max(bottom, 0) / fh
        y1 = pos.y1 - max(top, 0) / fh
        if x1 - x0 < 0.15 or y1 - y0 < 0.15:
            break  # never squash the plot to nothing
        pos = mtransforms.Bbox.from_extents(x0, y0, x1, y1)
        ax.set_position(pos)


# ---------------------------------------------------------------------------
# Series appearance
# ---------------------------------------------------------------------------


class _Look:
    """Resolved (no more 'automatic') appearance of one series."""

    def __init__(self, spec: ChartSpec, name: str, index: int) -> None:
        st = spec.series.get(name) or SeriesStyle()
        self.style = st
        self.label = st.display_name or name + legend_suffix(spec, name)
        colors = palette_colors(spec.style.palette)
        self.color = st.color or colors[index % len(colors)]
        self.alpha = 1.0 - min(max(st.transparency, 0.0), 1.0)
        self.width = st.width or spec.style.line_width
        self.dash = DASH_STYLES.get(st.dash, "-")
        self.cap = _CAPS.get(st.cap, "round")
        self.join = st.join if st.join in ("round", "bevel", "miter") else "round"
        self.fill = st.fill or self.color
        self.marker_size = st.marker_size or spec.style.marker_size

        line, markers, smooth, step = _LINE_VARIANTS.get(spec.variant, (True, False, False, False))
        if st.line == "none":
            line = False
        elif st.line == "solid":
            line = True
        if st.marker == "none":
            markers = False
        elif st.marker == "built-in":
            markers = True
        self.line = line
        self.stem = spec.variant in STEM_VARIANTS
        self.step = step
        self.smooth = smooth if st.smooth is None else bool(st.smooth)
        if not markers:
            self.marker = None
        elif st.marker == "built-in":
            self.marker = MARKER_SHAPES.get(st.marker_shape, "o")
        elif spec.chart_family == "X Y (Scatter)":
            self.marker = AUTO_MARKERS[index % len(AUTO_MARKERS)]
        else:
            self.marker = "o"
        self.marker_fill = st.marker_fill or self.color
        self.marker_edge = st.marker_edge or self.color

    def line_kw(self) -> dict:
        return dict(color=self.color, alpha=self.alpha, linewidth=self.width,
                    linestyle=self.dash, solid_capstyle=self.cap, dash_capstyle=self.cap,
                    solid_joinstyle=self.join, dash_joinstyle=self.join)

    def marker_kw(self) -> dict:
        return dict(marker=self.marker, markersize=self.marker_size,
                    markerfacecolor=self.marker_fill, markeredgecolor=self.marker_edge,
                    alpha=self.alpha)

    def legend_handle(self) -> Line2D:
        if self.stem and not self.marker:
            return Line2D([], [], linestyle="none", marker="|", markersize=10,
                          markeredgewidth=max(1.0, self.width * 0.7), color=self.color,
                          alpha=self.alpha, label=self.label)
        kw = self.line_kw() if self.line else {"linestyle": "none", "color": self.color}
        if self.marker:
            kw.update(self.marker_kw())
        return Line2D([], [], label=self.label, **kw)


def _visible_series(data: PlotData, spec: ChartSpec) -> list[tuple[int, str]]:
    out = []
    size_col = bubble_size_column(spec)
    for i, name in enumerate(data.values.columns):
        if name == size_col:
            continue
        st = spec.series.get(name)
        if st is None or st.visible:
            out.append((i, name))
    return out


# ---------------------------------------------------------------------------
# Families
# ---------------------------------------------------------------------------


def _draw_lines(ax: Axes, data: PlotData, spec: ChartSpec) -> list:
    """Line and X Y (Scatter) variants: lines, markers, area fills, stems,
    offset (waterfall) traces, and series on a second Y axis."""
    values = data.values
    x = _x_positions(data)
    fig = ax.figure
    shown = _visible_series(data, spec)
    names = [n for _, n in shown]
    sec = set(secondary_series(spec, names))
    ax2 = None
    if sec and spec.variant != PANELS:
        ax2 = ax.twinx()
        ax2.patch.set_visible(False)
        ax._pgs_y2 = ax2
    waterfall = spec.variant == WATERFALL
    dy_step = dx_step = 0.0
    if waterfall:
        spans = [np.nanmax(v) - np.nanmin(v) for v in
                 (values[n].to_numpy(dtype=float) for n in names) if np.isfinite(v).any()]
        auto = (max(spans) if spans else 1.0) * 1.05
        dy_step = spec.style.waterfall_offset if spec.style.waterfall_offset is not None else auto
        dx_step = spec.style.waterfall_shift
    log_y = LOG_VARIANTS.get(spec.variant, (False, False))[1] or spec.y_axis.log_scale
    handles = []
    traces = {}
    for k, (i, name) in enumerate(shown):
        look = _Look(spec, name, i)
        y = values[name].to_numpy(dtype=float)
        gid = f"series:{name}"
        target = ax2 if name in sec else ax
        trans = target.transData
        if waterfall:
            trans = mtransforms.Affine2D().translate(k * dx_step, k * dy_step) + ax.transData
        fig._pgs_series_trans[name] = trans
        ok = np.isfinite(y)
        if look.line:
            if look.smooth and data.multi_source:  # other files' rows are gaps, not breaks
                xs, ys = smooth_curve(x[ok], y[ok], method=look.style.smooth_method,
                                      amount=look.style.smooth_amount)
            elif look.smooth:
                xs, ys = smooth_curve(x, y, method=look.style.smooth_method,
                                      amount=look.style.smooth_amount)
            else:
                xs, ys = x[ok], y[ok]
            target.plot(xs, ys, gid=gid, transform=trans,
                        drawstyle="steps-mid" if look.step else "default", **look.line_kw())
            traces[name] = (target, xs, ys, look)
            if spec.variant == "Area":
                base = _baseline(y[ok], log_y)
                target.fill_between(xs, ys, base, color=look.fill, alpha=look.alpha * 0.3,
                                    linewidth=0, gid=gid, step="mid" if look.step else None)
        if spec.variant in STEM_VARIANTS and ok.any():
            base = _baseline(y[ok], log_y)
            target.vlines(x[ok], base, y[ok], colors=look.color, linewidth=look.width * 0.7,
                          alpha=look.alpha, linestyles=look.dash, gid=gid)
            target.axhline(base, color="#888888", linewidth=0.6, zorder=0.5)
        if look.marker:
            target.plot(x, y, linestyle="none", gid=gid, transform=trans, **look.marker_kw())
        if not waterfall:
            _draw_errors(target, data, name, x, y, look, spec)
            _draw_trendline(target, x, y, name, look, spec)
            _draw_point_labels(target, x, y, look, spec)
        handles.append(look.legend_handle())
    if spec.variant == "Range Area (Between Two Series)" and len(traces) >= 2:
        (a1, x1, y1, lk), (a2, x2, y2, _) = list(traces.values())[:2]
        if a1 is a2 and len(x1) > 1 and len(x2) > 1:
            grid = np.union1d(x1, x2)
            lo, hi = np.interp(grid, x1, y1), np.interp(grid, x2, y2)
            a1.fill_between(grid, lo, hi, color=lk.fill, alpha=lk.alpha * 0.3, linewidth=0,
                            gid=f"series:{names[0]}")
    if waterfall and dx_step == 0 and len(names) > 1:
        ax.set_yticks([])  # offsets make the Y values meaningless
    _category_ticks(ax, data)
    return handles


def distribution_data(df: pd.DataFrame, spec: ChartSpec) -> PlotData:
    """Statistical charts: one column of raw values per group (padded with NaN)."""
    groups = dist.distribution_groups(df, list(spec.y), spec.group)
    values = pd.DataFrame({k: pd.Series(v, dtype=float) for k, v in groups.items()})
    hist = spec.variant.startswith("Histogram")
    if hist:
        label = spec.y[0] if spec.group or len(spec.y) == 1 else "Value"
    else:
        label = spec.group or ""
    return PlotData(values=values, errors_plus=None, errors_minus=None, x_label=label,
                    x_is_numeric=hist)


def _draw_distribution(ax: Axes, data: PlotData, spec: ChartSpec) -> list:
    shown = _visible_series(data, spec)
    groups = {n: data.values[n].dropna().to_numpy(dtype=float) for _, n in shown}
    looks = {n: _Look(spec, n, i) for i, n in shown}
    for n in groups:
        ax.figure._pgs_series_trans[n] = ax.transData
    if spec.variant.startswith("Histogram"):
        return _draw_histogram(ax, groups, looks, spec)
    positions = np.arange(1, len(groups) + 1, dtype=float)
    for pos, (name, v) in zip(positions, groups.items()):
        look, gid = looks[name], f"series:{name}"
        if v.size == 0:
            continue
        if spec.variant == "Box and Whisker":
            _box(ax, pos, v, look, gid, 0.5, spec.style.dist_mean)
            if spec.style.dist_points:
                ax.plot(pos + dist.jitter(v.size, 0.25), v, linestyle="none", marker="o",
                        markersize=3, color=look.color, alpha=0.6, gid=gid, zorder=3)
        elif spec.variant == "Violin":
            _violin(ax, pos, v, look, gid, 0.42, both=True)
            _box(ax, pos, v, look, gid, 0.07, spec.style.dist_mean, slim=True)
            if spec.style.dist_points:
                ax.plot(pos + dist.jitter(v.size, 0.2), v, linestyle="none", marker="o",
                        markersize=2.5, color=look.color, alpha=0.5, gid=gid, zorder=3)
        else:  # Raincloud: half violin (cloud), slim box, then the raw points (rain)
            _violin(ax, pos - 0.05, v, look, gid, 0.42, both=False)
            _box(ax, pos - 0.12, v, look, gid, 0.07, spec.style.dist_mean, slim=True)
            ax.plot(pos - 0.3 + dist.jitter(v.size, 0.14), v, linestyle="none", marker="o",
                    markersize=3, color=look.color, alpha=0.6, gid=gid, zorder=3)
    ax.set_xticks(positions)
    ax.set_xticklabels([looks[n].label for n in groups])
    ax.set_xlim(0.4, len(groups) + 0.6)
    return []  # categories are labelled on the axis: no legend


def _draw_histogram(ax: Axes, groups: dict, looks: dict, spec: ChartSpec) -> list:
    edges = dist.histogram_bins(groups, spec.style.hist_bins)
    width = float(edges[1] - edges[0]) if len(edges) > 1 else 1.0
    alpha = 0.85 if len(groups) == 1 else 0.5
    handles = []
    for name, v in groups.items():
        look, gid = looks[name], f"series:{name}"
        _, _, patches = ax.hist(v, bins=edges, color=look.fill, alpha=look.alpha * alpha,
                                edgecolor="white", linewidth=0.5)
        for p in patches:
            p.set_gid(gid)
        handles.append(Patch(facecolor=look.fill, alpha=look.alpha * alpha, label=look.label))
        if spec.variant == "Histogram with Density Curve" and v.size > 1:
            grid = dist.kde_grid(v)
            ax.plot(grid, dist.kde(v, grid) * v.size * width, color=look.color,
                    linewidth=look.width, gid=gid)
    return handles


def _box(ax: Axes, pos: float, v: np.ndarray, look: _Look, gid: str, width: float,
         mean: bool, slim: bool = False) -> None:
    """One box and whiskers (Tukey, 1.5 IQR), outliers as open circles."""
    st = dist.box_stats(v)
    if st is None:
        return
    face = "#333333" if slim else look.fill
    edge = "#333333" if slim else look.color
    ax.add_patch(Rectangle((pos - width / 2, st.q1), width, st.q3 - st.q1, facecolor=face,
                           alpha=1.0 if slim else look.alpha * 0.45, edgecolor=edge,
                           linewidth=1.0, gid=gid, zorder=2.5))
    lw = 1.0 if slim else 1.2
    ax.plot([pos, pos], [st.whisker_lo, st.q1], color=edge, linewidth=lw, gid=gid, zorder=2.4)
    ax.plot([pos, pos], [st.q3, st.whisker_hi], color=edge, linewidth=lw, gid=gid, zorder=2.4)
    if not slim:
        for yv in (st.whisker_lo, st.whisker_hi):
            ax.plot([pos - width / 4, pos + width / 4], [yv, yv], color=edge, linewidth=lw,
                    gid=gid, zorder=2.4)
        ax.plot([pos - width / 2, pos + width / 2], [st.median, st.median], color=edge,
                linewidth=2.0, gid=gid, zorder=2.6, solid_capstyle="butt")
        if st.outliers.size:
            ax.plot(np.full(st.outliers.size, pos), st.outliers, linestyle="none", marker="o",
                    markersize=4, markerfacecolor="none", markeredgecolor=edge, gid=gid,
                    zorder=2.6)
    else:
        ax.plot([pos], [st.median], marker="o", markersize=4, color="white",
                markeredgecolor="#333333", linestyle="none", gid=gid, zorder=2.7)
    if mean:
        ax.plot([pos], [st.mean], marker="^" if not slim else "D", markersize=5 if not slim else 3,
                color="white" if slim else edge, markeredgecolor=edge, linestyle="none",
                gid=gid, zorder=2.8)
    ax.update_datalim([(pos, st.whisker_lo), (pos, st.whisker_hi)])
    ax.autoscale_view()


def _violin(ax: Axes, pos: float, v: np.ndarray, look: _Look, gid: str, half_width: float,
            both: bool) -> None:
    """Mirrored (or, for a raincloud, one-sided) density outline."""
    if v.size < 2:
        return
    grid = dist.kde_grid(v)
    d = dist.kde(v, grid)
    d = d / (d.max() or 1.0) * half_width
    left = pos - d if both else np.full_like(d, pos)
    ax.fill_betweenx(grid, left, pos + d, facecolor=look.fill, alpha=look.alpha * 0.45,
                     edgecolor=look.color, linewidth=1.0, gid=gid, zorder=2)


# -- Stacked panels -------------------------------------------------------------


def _draw_panels(ax: Axes, data: PlotData, spec: ChartSpec) -> list:
    """One panel per series, stacked top to bottom with no gap, sharing X."""
    shown = _visible_series(data, spec)
    x = _x_positions(data)
    n = max(len(shown), 1)
    ax.set_axis_off()  # the outer axes only frames the panels (and holds the title)
    ax.patch.set_visible(False)
    panels = []
    for k, (i, name) in enumerate(shown):
        p = ax.inset_axes([0, 1 - (k + 1) / n, 1, 1 / n], sharex=panels[0] if panels else None)
        p.set_facecolor(spec.style.plot_background)
        look = _Look(spec, name, i)
        y = data.values[name].to_numpy(dtype=float)
        ok = np.isfinite(y)
        gid = f"series:{name}"
        if look.line:
            xs, ys = (smooth_curve(x, y, method=look.style.smooth_method,
                                   amount=look.style.smooth_amount) if look.smooth else (x[ok], y[ok]))
            p.plot(xs, ys, gid=gid, **look.line_kw())
        if look.marker:
            p.plot(x, y, linestyle="none", gid=gid, **look.marker_kw())
        _draw_errors(p, data, name, x, y, look, spec)
        _draw_trendline(p, x, y, name, look, spec)
        ax.figure._pgs_series_trans[name] = p.transData
        p._pgs_name = name
        panels.append(p)
    ax._pgs_panels = panels
    return []


def _decorate_panels(ax: Axes, panels: list, data: PlotData, spec: ChartSpec) -> None:
    s, el = spec.style, spec.elements
    for k, p in enumerate(panels):
        last = k == len(panels) - 1
        p.spines["top"].set_visible(False)
        p.spines["right"].set_visible(False)
        _apply_axis(p, p.yaxis, spec.y_axis, el.axis_y, "y", numeric=True)
        p.yaxis.set_major_locator(mpl.ticker.MaxNLocator(4, prune="both" if len(panels) > 1 else None))
        st = spec.series.get(p._pgs_name)
        label = (st.display_name if st and st.display_name else p._pgs_name)
        if el.axis_title_y:
            t = p.set_ylabel(label, **_text_kw(s.ylabel_font, s.ylabel_color, s.ylabel_bold,
                                               s.ylabel_italic))
            if s.ylabel_size:
                t.set_fontsize(s.ylabel_size)
        p.grid(el.gridlines_major_y, which="major", axis="y")
        p.grid(el.gridlines_major_x, which="major", axis="x")
        p.set_axisbelow(True)
        if last:
            _apply_axis(p, p.xaxis, spec.x_axis, el.axis_x, "x", numeric=data.x_is_numeric)
            if el.axis_title_x:
                t = p.set_xlabel(s.xlabel or data.x_label,
                                 **_text_kw(s.xlabel_font, s.xlabel_color, s.xlabel_bold,
                                            s.xlabel_italic))
                if s.xlabel_size:
                    t.set_fontsize(s.xlabel_size)
                t.set_gid("axis_title_x")
            if not data.x_is_numeric:
                _category_ticks(p, data)
        else:
            p.tick_params(axis="x", labelbottom=False)
    ax.figure.align_ylabels(panels)


# -- Polar and radar ---------------------------------------------------------------


def _draw_polar(ax: Axes, data: PlotData, spec: ChartSpec) -> list:
    """Polar Line / Scatter: X is the angle in degrees. Radar: X values are the
    spokes, each series a closed outline (filled for Filled Radar)."""
    radar = spec.variant in ("Radar", "Filled Radar")
    n = len(data.values.index)
    if radar:
        theta = np.linspace(0, 2 * np.pi, n, endpoint=False)
        ax.set_xticks(theta)
        ax.set_xticklabels([_fmt_tick(v) for v in data.values.index])
        ax.set_theta_offset(np.pi / 2)
        ax.set_theta_direction(-1)
    else:
        theta = np.deg2rad(_x_positions(data).astype(float))
    handles = []
    for i, name in _visible_series(data, spec):
        look = _Look(spec, name, i)
        r = data.values[name].to_numpy(dtype=float)
        gid = f"series:{name}"
        if radar:
            t, rr = np.r_[theta, theta[:1]], np.r_[r, r[:1]]
            ax.plot(t, rr, gid=gid, **look.line_kw())
            ax.plot(theta, r, linestyle="none", gid=gid, marker="o",
                    markersize=look.marker_size * 0.8, color=look.color)
            if spec.variant == "Filled Radar":
                ax.fill(t, rr, color=look.fill, alpha=look.alpha * 0.25, gid=gid)
        else:
            if spec.variant == "Polar Line":
                ok = np.isfinite(r)
                ax.plot(theta[ok], r[ok], gid=gid, **look.line_kw())
            if look.marker or spec.variant == "Polar Scatter":
                ax.plot(theta, r, linestyle="none", gid=gid, marker=look.marker or "o",
                        markersize=look.marker_size, markerfacecolor=look.marker_fill,
                        markeredgecolor=look.marker_edge, alpha=look.alpha)
        ax.figure._pgs_series_trans[name] = ax.transData
        handles.append(look.legend_handle())
    ax.grid(True, linewidth=0.6, color="#dddddd")
    ax.tick_params(labelsize=spec.style.font_size * 0.9)
    ax.yaxis.set_major_locator(mpl.ticker.MaxNLocator(4))
    ax.tick_params(axis="y", labelsize=spec.style.font_size * 0.75, labelcolor="#666666")
    return handles


# -- Ternary -----------------------------------------------------------------------


def ternary_data(df: pd.DataFrame, spec: ChartSpec) -> PlotData:
    """The three components (first three Y columns), one row per point."""
    cols = list(spec.y[:3])
    keep = cols + ([spec.group] if spec.group and spec.group in df else [])
    values = df[keep].copy()
    for c in cols:
        values[c] = pd.to_numeric(values[c], errors="coerce")
    before = len(values)
    values = values.dropna(subset=cols)
    return PlotData(values=values, errors_plus=None, errors_minus=None, x_label="",
                    x_is_numeric=True, dropped_rows=before - len(values))


def ternary_xy(a, b, c) -> tuple[np.ndarray, np.ndarray]:
    """Barycentric (a, b, c), any total, to x, y in a unit triangle: A at the top,
    B bottom-left, C bottom-right."""
    a, b, c = (np.asarray(v, dtype=float) for v in (a, b, c))
    total = a + b + c
    total = np.where(total == 0, np.nan, total)
    a, c = a / total, c / total
    return c + a / 2, a * np.sqrt(3) / 2


def _draw_ternary(ax: Axes, data: PlotData, spec: ChartSpec) -> list:
    a_col, b_col, c_col = spec.y[:3]
    h = np.sqrt(3) / 2
    ax.set_aspect("equal")
    ax.set_axis_off()
    ax.plot([0, 1, 0.5, 0], [0, 0, h, 0], color="#333333", linewidth=1.0, zorder=1)
    fs = spec.style.font_size
    grid = spec.elements.gridlines_major_y or spec.elements.gridlines_major_x
    for f in np.arange(0.1, 1.0, 0.1):
        # lines of constant A (horizontal), B and C, with percentage labels on the edges
        for p0, p1 in ((ternary_xy(f, 1 - f, 0), ternary_xy(f, 0, 1 - f)),
                       (ternary_xy(1 - f, f, 0), ternary_xy(0, f, 1 - f)),
                       (ternary_xy(1 - f, 0, f), ternary_xy(0, 1 - f, f))):
            if grid:
                ax.plot([p0[0], p1[0]], [p0[1], p1[1]], color="#dddddd", linewidth=0.6, zorder=0.5)
        lab = f"{f * 100:.0f}"
        x, y = ternary_xy(f, 0, 1 - f)  # A along the right edge
        ax.text(x + 0.02, y, lab, fontsize=fs * 0.75, ha="left", va="center", color="#555555")
        x, y = ternary_xy(1 - f, f, 0)  # B along the left edge
        ax.text(x - 0.02, y, lab, fontsize=fs * 0.75, ha="right", va="center", color="#555555")
        x, y = ternary_xy(0, 1 - f, f)  # C along the bottom
        ax.text(x, y - 0.03, lab, fontsize=fs * 0.75, ha="center", va="top", color="#555555")
    ax.text(0.5, h + 0.04, a_col, ha="center", va="bottom", fontsize=fs, fontweight="bold")
    ax.text(-0.04, -0.04, b_col, ha="right", va="top", fontsize=fs, fontweight="bold")
    ax.text(1.04, -0.04, c_col, ha="left", va="top", fontsize=fs, fontweight="bold")
    vals = data.values
    if spec.group and spec.group in vals:
        parts = [(str(k), g) for k, g in vals.groupby(spec.group, sort=False)]
    else:
        parts = [(a_col, vals)]
    handles = []
    for i, (name, part) in enumerate(parts):
        look = _Look(spec, name, i)
        x, y = ternary_xy(part[a_col], part[b_col], part[c_col])
        gid = f"series:{name}"
        if spec.variant == "Ternary Line":
            ax.plot(x, y, gid=gid, **look.line_kw())
        ax.plot(x, y, linestyle="none", marker=look.marker or "o", markersize=look.marker_size,
                markerfacecolor=look.marker_fill, markeredgecolor=look.marker_edge,
                alpha=look.alpha, gid=gid, zorder=3)
        handles.append(Line2D([], [], linestyle="none", marker=look.marker or "o",
                              markerfacecolor=look.marker_fill, markeredgecolor=look.marker_edge,
                              label=look.label))
    ax.set_xlim(-0.15, 1.15)
    ax.set_ylim(-0.12, h + 0.1)
    return handles


# -- Energy level (reaction coordinate) diagram -------------------------------------------


def _draw_energy(ax: Axes, data: PlotData, spec: ChartSpec) -> list:
    """Each X value is a state; a short horizontal bar at each energy, joined by
    dashed connectors (straight, or smooth S-curves)."""
    x = np.arange(len(data.values.index), dtype=float)
    half = 0.3
    curved = spec.variant.endswith("(Curved Connectors)")
    fmt = _label_formatter(spec.elements.data_label_format)
    handles = []
    for i, name in _visible_series(data, spec):
        look = _Look(spec, name, i)
        e = data.values[name].to_numpy(dtype=float)
        gid = f"series:{name}"
        ok = np.flatnonzero(np.isfinite(e))
        for j in ok:
            ax.plot([x[j] - half, x[j] + half], [e[j], e[j]], color=look.color,
                    linewidth=max(look.width * 1.6, 2.0), solid_capstyle="butt", gid=gid,
                    alpha=look.alpha)
            if spec.elements.data_labels != "none" or len(ok) < 15:
                ax.annotate(fmt(e[j]), (x[j], e[j]), xytext=(0, 3), textcoords="offset points",
                            ha="center", va="bottom", fontsize=spec.style.font_size * 0.75,
                            color=look.color)
        for j0, j1 in zip(ok[:-1], ok[1:]):
            x0, x1, y0, y1 = x[j0] + half, x[j1] - half, e[j0], e[j1]
            if curved:
                t = np.linspace(0, 1, 40)
                xs = x0 + (x1 - x0) * t
                ys = y0 + (y1 - y0) * (1 - np.cos(np.pi * t)) / 2
            else:
                xs, ys = [x0, x1], [y0, y1]
            ax.plot(xs, ys, color=look.color, linewidth=max(0.8, look.width * 0.6),
                    linestyle=(0, (3, 2)), alpha=look.alpha, gid=gid)
        ax.figure._pgs_series_trans[name] = ax.transData
        handles.append(Line2D([], [], color=look.color, linewidth=2.5, label=look.label))
    ax.set_xticks(x)
    ax.set_xticklabels([_fmt_tick(v) for v in data.values.index])
    ax.set_xlim(-0.6, len(x) - 0.4)
    ax.tick_params(axis="x", length=0)
    return handles


# -- Method comparison: parity and Bland-Altman ----------------------------------------------


def _draw_comparison(ax: Axes, data: PlotData, spec: ChartSpec) -> list:
    x = _x_positions(data).astype(float)
    shown = _visible_series(data, spec)
    handles = []
    fs = spec.style.font_size
    if spec.variant == "Parity Plot":
        lo, hi = np.inf, -np.inf
        notes = []
        for i, name in shown:
            look = _Look(spec, name, i)
            y = data.values[name].to_numpy(dtype=float)
            ok = np.isfinite(x) & np.isfinite(y)
            ax.plot(x[ok], y[ok], linestyle="none", marker=look.marker or "o",
                    markersize=look.marker_size, markerfacecolor=look.marker_fill,
                    markeredgecolor=look.marker_edge, alpha=look.alpha, gid=f"series:{name}")
            ax.figure._pgs_series_trans[name] = ax.transData
            if ok.sum() > 1:
                lo, hi = min(lo, x[ok].min(), y[ok].min()), max(hi, x[ok].max(), y[ok].max())
                resid = y[ok] - x[ok]
                rmse = float(np.sqrt(np.mean(resid ** 2)))
                ss = np.sum((x[ok] - x[ok].mean()) ** 2)
                r2 = 1 - np.sum(resid ** 2) / ss if ss > 0 else float("nan")
                notes.append(f"{look.label}: R² = {r2:.3f}, RMSE = {rmse:.3g}")
            handles.append(look.legend_handle())
        if np.isfinite(lo):
            pad = (hi - lo) * 0.05 or 1.0
            lo, hi = lo - pad, hi + pad
            ax.plot([lo, hi], [lo, hi], color="#555555", linewidth=1.0, linestyle="--",
                    zorder=0.8, label="y = x")
            ax.set_xlim(lo, hi)
            ax.set_ylim(lo, hi)
            ax.set_aspect("equal", adjustable="box")
        if notes:
            ax.text(0.03, 0.97, "\n".join(notes), transform=ax.transAxes, ha="left", va="top",
                    fontsize=fs * 0.8, bbox=dict(boxstyle="round,pad=0.3", fc="white",
                                                 ec="#cccccc", alpha=0.9))
        return handles
    # Bland-Altman: mean of the two methods vs their difference, bias and 95% limits
    for i, name in shown:
        look = _Look(spec, name, i)
        y = data.values[name].to_numpy(dtype=float)
        ok = np.isfinite(x) & np.isfinite(y)
        mean, diff = (x[ok] + y[ok]) / 2, y[ok] - x[ok]
        ax.plot(mean, diff, linestyle="none", marker=look.marker or "o",
                markersize=look.marker_size, markerfacecolor=look.marker_fill,
                markeredgecolor=look.marker_edge, alpha=look.alpha, gid=f"series:{name}")
        handles.append(look.legend_handle())
        if diff.size > 1:
            bias, sd = float(diff.mean()), float(diff.std(ddof=1))
            for val, text, style in ((bias, f"Mean {bias:.3g}", "-"),
                                     (bias + 1.96 * sd, f"+1.96 SD {bias + 1.96 * sd:.3g}", "--"),
                                     (bias - 1.96 * sd, f"−1.96 SD {bias - 1.96 * sd:.3g}", "--")):
                ax.axhline(val, color=look.color, linewidth=1.0, linestyle=style, alpha=0.8)
                ax.annotate(text, (1.0, val), xycoords=("axes fraction", "data"),
                            xytext=(-3, 2), textcoords="offset points", ha="right", va="bottom",
                            fontsize=fs * 0.75, color=look.color)
    ax.axhline(0, color="#999999", linewidth=0.6)
    return handles


# -- 3D ------------------------------------------------------------------------------


def _numeric_or_index(labels) -> np.ndarray:
    """Series names as Y positions when they are numbers (e.g. 10, 20, 30 min), else 0, 1, 2."""
    vals = pd.to_numeric(pd.Index(labels), errors="coerce")
    return vals.to_numpy(dtype=float) if not np.isnan(vals).any() else np.arange(len(labels), dtype=float)


def _draw_3d(ax: Axes, data: PlotData, spec: ChartSpec) -> list:
    s = spec.style
    ax.view_init(elev=s.view_elev, azim=s.view_azim)
    fs = s.font_size
    x = _x_positions(data).astype(float)
    z_col = bubble_size_column(spec)
    shown = _visible_series(data, spec)
    handles = []
    if spec.variant in ("3D Surface", "3D Wireframe"):
        if z_col and z_col in data.values and len(shown) == 1:
            # long data: X, one Y and Z -> grid
            ycol = shown[0][1]
            frame = data.values.reset_index()
            grid = frame.pivot_table(index=ycol, columns=frame.columns[0], values=z_col)
            X, Y = np.meshgrid(grid.columns.to_numpy(dtype=float), grid.index.to_numpy(dtype=float))
            Z = grid.to_numpy(dtype=float)
            ylab, zlab = ycol, z_col
        else:
            names = [n for _, n in shown]
            Z = data.values[names].to_numpy(dtype=float).T
            X, Y = np.meshgrid(x, _numeric_or_index(names))
            ylab = "Series" if len(names) > 1 else (names[0] if names else "")
            zlab = s.color_scale_label or "Value"
        if spec.variant == "3D Surface":
            surf = ax.plot_surface(X, Y, np.ma.masked_invalid(Z), cmap=s.colormap if s.colormap in mpl.colormaps else "viridis",
                                   linewidth=0, antialiased=True, alpha=0.95, gid="series:surface")
            if spec.elements.color_scale:
                cb = ax.figure.colorbar(surf, ax=ax, shrink=0.6, pad=0.1)
                cb.ax.set_gid("color_scale")
        else:
            ax.plot_wireframe(X, Y, np.ma.masked_invalid(Z), color=_Look(spec, "surface", 0).color,
                              linewidth=0.6, gid="series:surface")
    else:
        names = [n for _, n in shown]
        if z_col and z_col in data.values:
            z = data.values[z_col].to_numpy(dtype=float)
            ys = names
        else:  # no Z column chosen: the last series is Z
            z = data.values[names[-1]].to_numpy(dtype=float) if len(names) > 1 else np.zeros(len(x))
            ys = names[:-1] if len(names) > 1 else names
        for i, name in enumerate(ys):
            look = _Look(spec, name, i)
            y = data.values[name].to_numpy(dtype=float)
            ok = np.isfinite(y) & np.isfinite(z)
            gid = f"series:{name}"
            if spec.variant == "3D Line":
                ax.plot(x[ok], y[ok], z[ok], gid=gid, **look.line_kw())
            ax.scatter(x[ok], y[ok], z[ok], color=look.marker_fill, edgecolors=look.marker_edge,
                       s=look.marker_size ** 2, alpha=look.alpha, depthshade=True, gid=gid)
            handles.append(Line2D([], [], linestyle="none", marker="o", color=look.marker_fill,
                                  label=look.label))
        ylab = ys[0] if len(ys) == 1 else "Y"
        zlab = z_col or (names[-1] if len(names) > 1 else "Z")
    el = spec.elements
    labels = ((ax.set_xlabel, s.xlabel or data.x_label, "axis_title_x", el.axis_title_x),
              (ax.set_ylabel, s.ylabel or ylab, "axis_title_y", el.axis_title_y),
              (ax.set_zlabel, s.y2label or zlab, "axis_title_z", el.axis_title_y))
    for setter, text, gid, on in labels:
        if on:
            setter(text, fontsize=s.xlabel_size or fs).set_gid(gid)
    ax.tick_params(labelsize=fs * 0.8)
    return handles


# -- Peak fit (deconvolution) --------------------------------------------------------------

_PEAK_CACHE: dict = {}


def peak_fit(x: np.ndarray, y: np.ndarray, spec: ChartSpec):
    """Fitted peaks of one series (cached: fitting takes a moment and the chart
    is redrawn on every formatting change)."""
    from . import fitting
    s = spec.style
    key = (x.tobytes(), y.tobytes(), s.peak_shape, s.peak_count, s.peak_baseline)
    if key not in _PEAK_CACHE:
        if len(_PEAK_CACHE) > 32:
            _PEAK_CACHE.clear()
        shape = s.peak_shape if s.peak_shape in fitting.PEAK_SHAPES else "gaussian"
        _PEAK_CACHE[key] = fitting.fit_peaks(x, y, shape, s.peak_count, s.peak_baseline)
    return _PEAK_CACHE[key]


def _draw_peak_fit(ax: Axes, data: PlotData, spec: ChartSpec) -> list:
    """Raw points, each fitted peak shaded, the summed envelope and the baseline."""
    x = _x_positions(data).astype(float)
    shown = _visible_series(data, spec)
    handles, rows = [], []
    colors = palette_colors(spec.style.palette)
    for k, (i, name) in enumerate(shown):
        look = _Look(spec, name, i)
        y = data.values[name].to_numpy(dtype=float)
        gid = f"series:{name}"
        ax.plot(x, y, linestyle="none", marker=look.marker or "o",
                markersize=max(2.0, look.marker_size * 0.6), markerfacecolor="none",
                markeredgecolor=look.marker_edge, alpha=look.alpha, gid=gid, zorder=3)
        ax.figure._pgs_series_trans[name] = ax.transData
        handles.append(Line2D([], [], linestyle="none", marker="o", markerfacecolor="none",
                              markeredgecolor=look.marker_edge, label=look.label))
        fit = peak_fit(x, y, spec)
        if fit is None:
            continue
        for j, p in enumerate(fit.peaks):
            c = colors[(j + 1) % len(colors)] if len(shown) == 1 else look.color
            ax.fill_between(fit.x, fit.baseline, p.y, color=c, alpha=0.25, linewidth=0.8,
                            edgecolor=c, gid=f"trendline:{name}", zorder=1.5)
            rows.append((look.label if len(shown) > 1 else "", j + 1, p))
        ax.plot(fit.x, fit.envelope, color=look.color, linewidth=look.width, gid=f"trendline:{name}",
                zorder=2.5)
        if spec.style.peak_baseline:
            ax.plot(fit.x, fit.baseline, color="#888888", linewidth=0.8, linestyle="--",
                    gid=f"trendline:{name}", zorder=1.4)
        handles.append(Line2D([], [], color=look.color, linewidth=look.width,
                              label=f"{look.label} fit" + (f" (R² = {fit.r2:.4f})" if fit.r2 else "")))
    if spec.style.peak_table and rows:
        cols = ("Peak", "Centre", "Height", "FWHM", "Area")
        body = [((s_ + " ") if s_ else "") + str(n) for s_, n, _ in rows]
        w0 = max(len(cols[0]), *(len(b) for b in body)) + 2
        lines = ["".join([cols[0].ljust(w0)] + [c.ljust(10) for c in cols[1:]]).rstrip()]
        lines += ["".join([b.ljust(w0)] + [f"{v:<10.4g}" for v in (p.center, p.height, p.fwhm, p.area)])
                  .rstrip() for b, (_, _, p) in zip(body, rows)]
        # room above the data so the table does not sit on the tallest peak
        lo, hi = ax.get_ylim()
        ax.set_ylim(lo, hi + (hi - lo) * 0.075 * (len(lines) + 1))
        ax.text(0.98, 0.98, "\n".join(lines), transform=ax.transAxes, ha="right", va="top",
                multialignment="left",
                fontsize=spec.style.font_size * 0.7, family="monospace", gid="peak_table",
                bbox=dict(boxstyle="round,pad=0.3", fc="white", ec="#cccccc", alpha=0.9),
                zorder=7)
    _category_ticks(ax, data)
    return handles


def _baseline(y: np.ndarray, log: bool) -> float:
    """Where areas and stems start: 0, or the smallest positive value on a log axis."""
    if log:
        pos = y[y > 0]
        return float(pos.min()) if pos.size else 1.0
    return 0.0


def _draw_bubbles(ax: Axes, data: PlotData, spec: ChartSpec) -> list:
    """Bubble: X Y scatter whose marker area follows a third column."""
    size_col = bubble_size_column(spec)
    x = _x_positions(data)
    sizes = (data.values[size_col].to_numpy(dtype=float) if size_col in data.values
             else np.ones(len(x)))
    biggest = np.nanmax(np.abs(sizes)) if np.isfinite(sizes).any() else 1.0
    area = (np.abs(np.nan_to_num(sizes)) / (biggest or 1.0)) * spec.style.bubble_size ** 2
    handles = []
    for i, name in _visible_series(data, spec):
        look = _Look(spec, name, i)
        y = data.values[name].to_numpy(dtype=float)
        ok = np.isfinite(y) & np.isfinite(sizes)
        ax.scatter(x[ok], y[ok], s=area[ok], color=look.fill, alpha=look.alpha * 0.6,
                   edgecolors=look.marker_edge, linewidths=0.8, gid=f"series:{name}",
                   zorder=2)
        ax.figure._pgs_series_trans[name] = ax.transData
        _draw_point_labels(ax, x, y, look, spec)
        handles.append(Line2D([], [], linestyle="none", marker="o", markersize=8,
                              markerfacecolor=look.fill, markeredgecolor=look.marker_edge,
                              alpha=look.alpha * 0.8, label=look.label))
    ax.margins(0.08)
    _category_ticks(ax, data)
    return handles


def _draw_area(ax: Axes, data: PlotData, spec: ChartSpec) -> list:
    shown = _visible_series(data, spec)
    if not shown:
        return []
    x = _x_positions(data)
    looks = [_Look(spec, name, i) for i, name in shown]
    filled = data.values[[n for _, n in shown]].fillna(0.0)
    polys = ax.stackplot(x, filled.T.to_numpy(), colors=[lk.fill for lk in looks],
                         linewidth=0.5, edgecolor="white")
    handles = []
    for poly, (_, name), lk in zip(polys, shown, looks):
        poly.set_gid(f"series:{name}")
        poly.set_alpha(lk.alpha * 0.85)
        handles.append(Patch(facecolor=lk.fill, alpha=lk.alpha * 0.85, label=lk.label))
    _category_ticks(ax, data)
    return handles


def _draw_bar(ax: Axes, data: PlotData, spec: ChartSpec) -> list:
    variant = spec.variant
    horizontal = variant.endswith("Bar")
    percent = variant.startswith("100%")
    stacked = "Stacked" in variant
    el = spec.elements

    values = data.values
    if percent:
        values = percent_of_total(values.fillna(0.0))
    shown = _visible_series(data, spec)
    n_cat, n_ser = len(values), max(len(shown), 1)
    pos = np.arange(n_cat)
    slot = max(0.05, min(spec.style.bar_width, 1.0))
    bar = ax.barh if horizontal else ax.bar
    handles = []

    base_pos = np.zeros(n_cat)
    base_neg = np.zeros(n_cat)
    width = slot if stacked else slot / n_ser
    for j, (i, name) in enumerate(shown):
        lk = _Look(spec, name, i)
        v = values[name].to_numpy(dtype=float)
        kw = dict(label=lk.label, color=lk.fill, alpha=lk.alpha, gid=f"series:{name}")
        if lk.style.line == "solid":
            kw.update(edgecolor=lk.color, linewidth=lk.width * 0.5)
        else:
            kw.update(edgecolor="white", linewidth=0.5)
        if stacked:
            v = np.nan_to_num(v)
            base = np.where(v >= 0, base_pos, base_neg)
            kw["left" if horizontal else "bottom"] = base
            container = bar(pos, v, width, **kw)
            base_pos = base_pos + np.clip(v, 0, None)
            base_neg = base_neg + np.clip(v, None, 0)
        else:
            offset = (j - (n_ser - 1) / 2) * width
            container = bar(pos + offset, v, width, **kw)
            st = spec.series.get(name)
            if data.errors_plus is not None and not percent and name in data.errors_plus \
                    and (st is None or st.error_bars_visible) \
                    and np.isfinite(data.errors_plus[name].to_numpy(dtype=float)).any():
                err = np.nan_to_num(np.vstack([data.errors_minus[name].to_numpy(dtype=float),
                                               data.errors_plus[name].to_numpy(dtype=float)]))
                if horizontal:
                    eb = ax.errorbar(v, pos + offset, xerr=err, fmt="none", ecolor="#333333",
                                     elinewidth=0.8, capsize=3 if el.error_cap else 0)
                else:
                    eb = ax.errorbar(pos + offset, v, yerr=err, fmt="none", ecolor="#333333",
                                     elinewidth=0.8, capsize=3 if el.error_cap else 0)
                _tag(eb, f"errorbars:{name}")
        for patch in container.patches:
            patch.set_gid(f"series:{name}")
        if el.data_labels != "none":
            label_type = "center" if el.data_labels == "center" or stacked else "edge"
            fmt = (lambda val: f"{val:.0f}%") if percent else _label_formatter(el.data_label_format)
            ax.bar_label(container, labels=[fmt(val) if np.isfinite(val) else "" for val in v],
                         label_type=label_type, padding=2, fontsize=spec.style.font_size * 0.8)
        handles.append(Patch(facecolor=lk.fill, alpha=lk.alpha, label=lk.label))

    labels = [_fmt_tick(v) for v in values.index]
    if horizontal:
        ax.set_yticks(pos, labels)
        ax.invert_yaxis()  # first category on top, like Excel/reading order
        ax.axvline(0, color="#333333", linewidth=0.8)
    else:
        ax.set_xticks(pos, labels)
        ax.axhline(0, color="#333333", linewidth=0.8)
        if n_cat > 8 or max((len(lb) for lb in labels), default=0) > 8:
            for lbl in ax.get_xticklabels():
                lbl.set_rotation(35)
                lbl.set_horizontalalignment("right")
    if percent:
        axis = ax.xaxis if horizontal else ax.yaxis
        axis.set_major_formatter(mpl.ticker.PercentFormatter(100))
        (ax.set_xlim if horizontal else ax.set_ylim)(0, 100)
    return handles


# ---------------------------------------------------------------------------
# Per-series extras: error bars, trendlines, data labels
# ---------------------------------------------------------------------------


def _cell_edges(centres: np.ndarray) -> np.ndarray:
    """Edges of cells centred on ``centres`` (which may be unevenly spaced,
    like Raman shifts of CCD pixels)."""
    c = np.asarray(centres, dtype=float)
    if len(c) == 1:
        return np.array([c[0] - 0.5, c[0] + 0.5])
    mid = (c[:-1] + c[1:]) / 2
    return np.concatenate([[c[0] - (mid[0] - c[0])], mid, [c[-1] + (c[-1] - mid[-1])]])


def heatmap_row_label(names: list[str]) -> str:
    """Default title of a heatmap's vertical axis."""
    if names and all(str(n).startswith("Row ") for n in names):
        return "CCD row"
    if names and all(str(n).startswith("Frame ") for n in names):
        return "Frame"
    return ""


def _draw_heatmap(ax: Axes, data: PlotData, spec: ChartSpec) -> list:
    """Each Y column is one row of the map, bottom to top; X runs along it."""
    values = data.values
    z = values.to_numpy(dtype=float).T  # rows = series
    names = [str(c) for c in values.columns]
    x = values.index.to_numpy()
    if data.x_is_numeric and len(x) and np.all(np.isfinite(x.astype(float))):
        xs = x.astype(float)
        if len(xs) > 1 and xs[0] > xs[-1]:  # keep the mesh increasing; the axis can be reversed
            xs, z = xs[::-1], z[:, ::-1]
    else:
        xs = np.arange(1, len(x) + 1, dtype=float)
    rows = np.arange(1, len(names) + 1, dtype=float)
    cmap = spec.style.colormap if spec.style.colormap in COLORMAPS else "viridis"
    finite = z[np.isfinite(z)]
    vmin = float(finite.min()) if finite.size else 0.0
    vmax = float(finite.max()) if finite.size else 1.0
    if spec.variant == "Contour Map" and z.shape[0] > 1 and z.shape[1] > 1:
        mappable = ax.contourf(xs, rows, z, levels=12, cmap=cmap, vmin=vmin, vmax=vmax)
        mappable.set_gid("series:0")
    else:
        mappable = ax.pcolormesh(_cell_edges(xs), _cell_edges(rows), z, cmap=cmap, shading="flat",
                                 vmin=vmin, vmax=vmax, rasterized=True)  # small SVG/PDF files
        mappable.set_gid("series:0")
    if not data.x_is_numeric:
        _category_ticks(ax, data)
    if len(names) <= 12 and not heatmap_row_label(names):
        ax.set_yticks(rows)
        ax.set_yticklabels(names)
    else:
        ax.yaxis.set_major_locator(mpl.ticker.MaxNLocator(integer=True))
    if spec.elements.color_scale:
        s = spec.style
        label = s.color_scale_label or ("Counts" if heatmap_row_label(names) else "Value")
        bar = ax.figure.colorbar(mappable, ax=ax, pad=0.02)
        bar.set_label(label)
        bar.ax.set_gid("color_scale")
    return []


def _draw_errors(ax: Axes, data: PlotData, name: str, x: np.ndarray, y: np.ndarray,
                 look: _Look, spec: ChartSpec) -> None:
    _draw_x_errors(ax, data, name, x, y, look, spec)
    if data.errors_plus is None or name not in data.errors_plus:
        return
    st = spec.series.get(name)
    if st is not None and not st.error_bars_visible:
        return
    plus = data.errors_plus[name].to_numpy(dtype=float)
    minus = data.errors_minus[name].to_numpy(dtype=float)
    if not np.isfinite(plus).any():
        return
    st = look.style
    gid = f"errorbars:{name}"
    if st.error_style in ("band", "both"):
        _draw_error_band(ax, x, y, minus, plus, look, gid)
    if st.error_style == "band":
        return
    width = st.error_width or max(0.6, look.width * 0.5)
    color = st.error_color or look.color
    alpha = look.alpha * (1.0 - min(max(st.error_transparency, 0.0), 1.0))
    end = st.error_end if spec.elements.error_cap else "none"
    size = st.error_cap_size if end != "none" else 0
    eb = ax.errorbar(x, y, yerr=np.vstack([minus, plus]), fmt="none", ecolor=color,
                     alpha=alpha, elinewidth=width, capsize=size, capthick=width)
    _tag(eb, gid)
    for coll in eb[2]:  # the vertical bars
        coll.set_linestyle(DASH_STYLES.get(st.error_dash, "-"))
        coll.set_capstyle("butt")
    for cap in eb[1]:  # the ends: a line (Excel's cap), a dot, a square or an arrowhead
        if end in ("round", "square", "arrow"):
            if end == "arrow":
                above = np.nanmean(cap.get_ydata()) >= np.nanmean(y)
                marker = "^" if above else "v"
            else:
                marker = "o" if end == "round" else "s"
            cap.set_marker(marker)
            cap.set_markersize(size)
            cap.set_markerfacecolor(color)
            cap.set_markeredgecolor(color)
            cap.set_markeredgewidth(0.5)


def _draw_x_errors(ax: Axes, data: PlotData, name: str, x: np.ndarray, y: np.ndarray,
                   look: _Look, spec: ChartSpec) -> None:
    """Horizontal error bars from the series' X error column."""
    xe = getattr(data, "x_errors", None)
    st = look.style
    if xe is None or name not in xe or not st.error_bars_visible:
        return
    e = xe[name].to_numpy(dtype=float)
    if not np.isfinite(e).any() or not data.x_is_numeric:
        return
    width = st.error_width or max(0.6, look.width * 0.5)
    color = st.error_color or look.color
    alpha = look.alpha * (1.0 - min(max(st.error_transparency, 0.0), 1.0))
    size = st.error_cap_size if spec.elements.error_cap and st.error_end != "none" else 0
    eb = ax.errorbar(x, y, xerr=np.nan_to_num(e), fmt="none", ecolor=color, alpha=alpha,
                     elinewidth=width, capsize=size, capthick=width)
    _tag(eb, f"errorbars:{name}")


def _draw_error_band(ax: Axes, x: np.ndarray, y: np.ndarray, minus: np.ndarray,
                     plus: np.ndarray, look: _Look, gid: str) -> None:
    """A shaded band from y - error to y + error: the line widens where the
    error is large, like a confidence band. Smoothed with the same curve as
    the line, so it hugs it."""
    st = look.style
    minus = np.where(np.isfinite(minus), minus, 0.0)
    plus = np.where(np.isfinite(plus), plus, 0.0)
    lo, hi = y - minus, y + plus
    smooth = look.smooth if st.band_smooth is None else bool(st.band_smooth)
    if smooth:
        xl, yl = smooth_curve(x, lo)
        xh, yh = smooth_curve(x, hi)
    else:
        xl, yl, xh, yh = x, lo, x, hi
    ok_l, ok_h = np.isfinite(xl) & np.isfinite(yl), np.isfinite(xh) & np.isfinite(yh)
    px = np.concatenate([xh[ok_h], xl[ok_l][::-1]])
    py = np.concatenate([yh[ok_h], yl[ok_l][::-1]])
    if len(px) < 3:
        return
    color = st.band_color or look.color
    alpha = (1.0 - min(max(st.band_transparency, 0.0), 1.0)) * look.alpha
    (band,) = ax.fill(px, py, facecolor=color, alpha=alpha, edgecolor="none", zorder=1.5, gid=gid)
    if st.band_outline:
        kw = dict(color=color, linewidth=st.band_outline_width,
                  linestyle=DASH_STYLES.get(st.band_outline_dash, "-"), alpha=look.alpha,
                  zorder=1.6, gid=gid)
        ax.plot(xh[ok_h], yh[ok_h], **kw)
        ax.plot(xl[ok_l], yl[ok_l], **kw)


def _draw_trendline(ax: Axes, x: np.ndarray, y: np.ndarray, name: str, look: _Look,
                    spec: ChartSpec) -> None:
    st = look.style
    kind = st.trendline if st.trendline is not None else spec.elements.trendline
    if not kind or kind == "none":
        return
    try:
        tl = fit_trendline(x, y, kind, order=st.trend_order, period=st.trend_period,
                           confidence=st.trend_confidence, expr=st.trend_equation)
    except ValueError as exc:  # a custom equation that can't be read
        ax.text(0.02, 0.02, f"{look.label}: {exc}", transform=ax.transAxes, fontsize=8,
                color="#b00020", gid=f"trendline:{name}")
        return
    if tl is None:
        return
    if tl.lower is not None:
        ax.fill_between(tl.x, tl.lower, tl.upper, color=look.color, alpha=0.15, linewidth=0,
                        gid=f"trendline:{name}")
    ax.plot(tl.x, tl.y, color=look.color, linewidth=max(0.8, look.width * 0.7),
            linestyle=(0, (4, 2)), alpha=0.9, gid=f"trendline:{name}")
    text = []
    if st.trend_show_equation:
        text.append(tl.equation)
    if st.trend_show_r2 and tl.r2 is not None:
        text.append(f"R² = {tl.r2:.4f}")
    if text:
        # Stack equation boxes in the plot's top-right corner, one per series.
        lines_above = sum(t.get_text().count("\n") + 1 for t in ax.texts
                          if t.get_gid() == "trend_eq")
        ax.annotate("\n".join(text), xy=(0.98, 0.98), xycoords="axes fraction",
                    xytext=(0, -lines_above * spec.style.font_size * 1.25 - 4 * (lines_above > 0)),
                    textcoords="offset points",
                    ha="right", va="top", color=look.color,
                    fontsize=spec.style.font_size * 0.8, gid="trend_eq",
                    bbox=dict(boxstyle="round,pad=0.25", fc="white", ec="none", alpha=0.8))


_LABEL_OFFSETS = {"above": (0, 6, "center", "bottom"), "below": (0, -6, "center", "top"),
                  "left": (-6, 0, "right", "center"), "right": (6, 0, "left", "center"),
                  "center": (0, 0, "center", "center")}


def _draw_point_labels(ax: Axes, x: np.ndarray, y: np.ndarray, look: _Look,
                       spec: ChartSpec) -> None:
    pos = spec.elements.data_labels
    if pos == "none":
        return
    dx, dy, ha, va = _LABEL_OFFSETS.get(pos, _LABEL_OFFSETS["above"])
    fmt = _label_formatter(spec.elements.data_label_format)
    for xi, yi in zip(x, y):
        if np.isfinite(yi):
            ax.annotate(fmt(yi), (xi, yi), xytext=(dx, dy), textcoords="offset points",
                        ha=ha, va=va, fontsize=spec.style.font_size * 0.8, color=look.color)


def _label_formatter(fmt: str):
    def f(v: float) -> str:
        try:
            return fmt.format(v)
        except (ValueError, IndexError, KeyError):
            return f"{v:.3g}"
    return f


def _tag(container, gid: str) -> None:
    """Set ``gid`` on every artist of an errorbar container."""
    for child in container.get_children():
        child.set_gid(gid)


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _x_positions(data: PlotData) -> np.ndarray:
    if data.x_is_numeric:
        return data.values.index.to_numpy(dtype=float)
    return np.arange(len(data.values.index), dtype=float)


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


_LEGEND_PLACES = {
    "right": dict(loc="center left", bbox_to_anchor=(1.01, 0.5)),
    "left": dict(loc="center right", bbox_to_anchor=(-0.14, 0.5)),
    "top": dict(loc="lower center", bbox_to_anchor=(0.5, 1.01)),
    "bottom": dict(loc="upper center"),
    "best": dict(loc="best"),
}


def _decorate(ax: Axes, data: PlotData, spec: ChartSpec, handles: list) -> None:
    s, el = spec.style, spec.elements
    if spec.chart_family in FREE_FORM:
        _title_and_legend(ax, spec, handles)
        return
    panels = getattr(ax, "_pgs_panels", None)
    if panels:
        _decorate_panels(ax, panels, data, spec)
        _title_and_legend(ax, spec, [])
        return
    horizontal = spec.chart_family == "Bar/Column" and spec.variant.endswith("Bar")

    # Axis titles
    size_col = bubble_size_column(spec)
    ys = [y for y in spec.y if y != size_col]
    y_default = ys[0] if len(ys) == 1 else ""
    if spec.chart_family == "Heatmap":
        y_default = heatmap_row_label(list(spec.y))
    agg = spec.transforms.get("aggregate", "none")
    if y_default and agg != "none" and spec.chart_family != "Statistical":
        y_default = f"{y_default} ({agg})"
    if spec.chart_family == "Statistical":
        y_default = "Count" if spec.variant.startswith("Histogram") else (
            spec.y[0] if spec.group or len(spec.y) == 1 else "Value")
    if spec.variant == "Bland-Altman":
        y_default = f"Difference ({ys[0]} − {spec.x})" if len(ys) == 1 else "Difference (Y − X)"
    elif spec.variant == "Parity Plot" and not y_default:
        y_default = "Predicted"
    if spec.chart_family == "Energy Diagram" and not s.ylabel:
        y_default = "Energy"
    if spec.variant.startswith("100%"):
        y_default = "Share of total"
    cat_title = s.xlabel or data.x_label
    if spec.variant == "Bland-Altman" and not s.xlabel:
        cat_title = f"Mean of {spec.x} and {ys[0]}" if len(ys) == 1 else f"Mean of {spec.x} and Y"
    val_title = s.ylabel or y_default
    xlabel, ylabel = (val_title, cat_title) if horizontal else (cat_title, val_title)
    fig = ax.figure
    for on, text, xy, size, gid, rot, p in (
            (el.axis_title_x, xlabel, s.xlabel_xy, s.xlabel_size, "axis_title_x", 0, "xlabel"),
            (el.axis_title_y, ylabel, s.ylabel_xy, s.ylabel_size, "axis_title_y", 90, "ylabel")):
        if not on:
            continue
        look = _text_kw(getattr(s, f"{p}_font"), getattr(s, f"{p}_color"),
                        getattr(s, f"{p}_bold"), getattr(s, f"{p}_italic"))
        if xy:  # dragged somewhere: free text at that spot
            ax.text(xy[0], xy[1], text, transform=fig.transFigure, ha="center", va="center",
                    rotation=rot, fontsize=size or mpl.rcParams["axes.labelsize"], gid=gid,
                    in_layout=False, clip_on=False, **look)
        else:
            label = (ax.set_xlabel if gid == "axis_title_x" else ax.set_ylabel)(text, **look)
            if size:
                label.set_fontsize(size)
            label.set_gid(gid)

    # Axes (Log-Log / Semi-Log variants force a log scale on top of Format Axis)
    from dataclasses import replace
    log_x, log_y = LOG_VARIANTS.get(spec.variant, (False, False))
    x_opts = replace(spec.x_axis, log_scale=True) if log_x else spec.x_axis
    y_opts = replace(spec.y_axis, log_scale=True) if log_y else spec.y_axis
    _apply_axis(ax, ax.xaxis, x_opts, el.axis_x, "x", numeric=data.x_is_numeric or horizontal)
    _apply_axis(ax, ax.yaxis, y_opts, el.axis_y, "y", numeric=not horizontal)
    ax2 = getattr(ax, "_pgs_y2", None)
    if ax2 is not None:
        _decorate_y2(ax, ax2, data, spec, log_y)

    # Gridlines
    if el.gridlines_minor_x or el.gridlines_minor_y:
        ax.minorticks_on()
        if not el.gridlines_minor_x:
            ax.xaxis.set_minor_locator(mpl.ticker.NullLocator())
        if not el.gridlines_minor_y:
            ax.yaxis.set_minor_locator(mpl.ticker.NullLocator())
    ax.grid(el.gridlines_major_x, which="major", axis="x")
    ax.grid(el.gridlines_major_y, which="major", axis="y")
    if el.gridlines_minor_x:
        ax.grid(True, which="minor", axis="x", linewidth=0.4, color="#eeeeee")
    if el.gridlines_minor_y:
        ax.grid(True, which="minor", axis="y", linewidth=0.4, color="#eeeeee")
    ax.set_axisbelow(True)

    _title_and_legend(ax, spec, handles)


def _title_and_legend(ax: Axes, spec: ChartSpec, handles: list) -> None:
    s, el = spec.style, spec.elements
    # Chart title (a title placed above a top legend would collide, so pad it)
    if el.chart_title and s.title:
        loc = s.title_loc if s.title_loc in ("left", "right", "center") else "center"
        pad = 6 + (s.font_size * 2.2 if el.legend == "top" and len(handles) > 1 else 0)
        kw = dict(fontsize=s.title_size or s.font_size * 1.2,
                  **_text_kw(s.title_font, s.title_color, s.title_bold, s.title_italic))
        if s.title_xy:
            ax.text(s.title_xy[0], s.title_xy[1], s.title, transform=ax.figure.transFigure,
                    ha="center", va="center", gid="title", in_layout=False, clip_on=False, **kw)
        else:
            t = ax.set_title(s.title, loc=loc, pad=pad, **kw)
            t.set_gid("title")

    # Legend
    if el.legend != "none" and s.legend and len(handles) > 1:
        place = dict(_LEGEND_PLACES.get(el.legend, _LEGEND_PLACES["best"]))
        if el.legend in ("top", "bottom"):
            place["ncol"] = min(len(handles), 6)
        if el.legend == "bottom":
            # Sit just below the tick labels / axis title, whatever the figure size.
            below = s.font_size * (2.4 + (1.6 if el.axis_title_x else 0.0))
            place["bbox_to_anchor"] = (0.5, 0.0)
            place["bbox_transform"] = mtransforms.offset_copy(
                ax.transAxes, fig=ax.figure, y=-below, units="points")
        if spec.chart_family in FREE_FORM and el.legend in ("best", "right"):
            # round / triangular plots leave no free corner: sit beside them
            place = dict(loc="upper left", bbox_to_anchor=(1.04, 1.0), borderaxespad=0)
        if el.legend_xy:  # dragged: top-left corner at that spot
            place = dict(loc="upper left", bbox_to_anchor=tuple(el.legend_xy),
                         bbox_transform=ax.figure.transFigure, borderaxespad=0)
            if el.legend in ("top", "bottom"):
                place["ncol"] = min(len(handles), 6)
        if el.legend_columns > 0:
            place["ncol"] = min(len(handles), el.legend_columns)
        if el.legend_reverse:
            handles = handles[::-1]
        look = legend_look(spec)
        leg = ax.legend(handles=handles,
                        title=spec.group or None if el.legend_title is None else (el.legend_title or None),
                        **look, **place)
        leg.set_gid("legend")
        frame = leg.get_frame()
        if "facecolor" in look:
            frame.set_alpha(None)  # framealpha would override the fill's own transparency
            frame.set_facecolor(look["facecolor"])
            frame.set_edgecolor(look["edgecolor"])
        width = el.legend_border_width
        style = LEGEND_STYLES.get(el.legend_style, LEGEND_STYLES["plain"])
        frame.set_linewidth(style[5] if width is None else width)
        if el.legend_xy:
            leg.set_in_layout(False)


def legend_look(spec: ChartSpec) -> dict:
    """Keyword arguments for ``ax.legend`` from the legend's quick style and the
    settings made on top of it (Format Legend)."""
    from matplotlib.colors import to_rgba
    from matplotlib.font_manager import FontProperties

    s, el = spec.style, spec.elements
    _label, frame, fill, transp, border, _w, rounded, shadow, text = LEGEND_STYLES.get(
        el.legend_style, LEGEND_STYLES["plain"])
    fill = fill if el.legend_fill is None else el.legend_fill
    border = border if el.legend_border is None else el.legend_border
    transp = transp if el.legend_fill_transparency is None else el.legend_fill_transparency
    text = el.legend_text_color or text or "#000000"
    if not frame and (el.legend_fill not in (None, "none") or el.legend_border not in (None, "none")):
        frame = True  # a fill or border picked on the plain style brings the frame
    size = el.legend_font_size or s.font_size * 0.9
    prop = FontProperties(family=el.legend_font or s.font_family, size=size,
                          weight="bold" if el.legend_bold else "normal",
                          style="italic" if el.legend_italic else "normal")
    kw = dict(prop=prop, frameon=frame, fancybox=rounded, shadow=shadow, labelcolor=text,
              title_fontproperties=FontProperties(family=el.legend_font or s.font_family,
                                                  size=size, weight="bold"))
    if frame:
        kw["facecolor"] = "none" if fill == "none" else to_rgba(
            fill, 1 - min(max(transp, 0.0), 100.0) / 100)
        kw["edgecolor"] = "none" if border == "none" else border
    if el.legend_marker_length is not None:
        kw["handlelength"] = el.legend_marker_length
    if el.legend_spacing is not None:
        kw["labelspacing"] = el.legend_spacing
    return kw


def _decorate_y2(ax: Axes, ax2: Axes, data: PlotData, spec: ChartSpec, log_y: bool) -> None:
    """The secondary (right) Y axis: its title, scale and look."""
    from dataclasses import replace
    s, el = spec.style, spec.elements
    names = [n for _, n in _visible_series(data, spec)]
    sec = secondary_series(spec, names)
    ax2.spines["right"].set_visible(el.axis_y)
    for side in ("top", "left", "bottom"):
        ax2.spines[side].set_visible(False)
    if el.axis_title_y:
        label = s.y2label or (sec[0] if len(sec) == 1 else ", ".join(sec))
        t = ax2.set_ylabel(label, **_text_kw(s.ylabel_font, s.ylabel_color, s.ylabel_bold,
                                             s.ylabel_italic))
        if s.ylabel_size:
            t.set_fontsize(s.ylabel_size)
        t.set_gid("axis_title_y2")
    opts = replace(spec.y2_axis, log_scale=True) if log_y else spec.y2_axis
    _apply_axis(ax2, ax2.yaxis, opts, el.axis_y, "y", numeric=True, spine="right")
    ax2.grid(False)
    # Keep the primary axes (legend, labels) on top; the plot background moves under both.
    ax2.set_zorder(ax.get_zorder())
    ax.set_zorder(ax2.get_zorder() + 1)
    ax2.patch.set_visible(True)
    ax2.patch.set_facecolor(ax.patch.get_facecolor())
    ax.patch.set_visible(False)


def _text_kw(font: str | None, color: str | None, bold: bool, italic: bool) -> dict:
    """Font settings of one piece of text; unset ones follow the chart's text."""
    kw = {"fontweight": "bold" if bold else "normal", "fontstyle": "italic" if italic else "normal"}
    if font:
        kw["fontfamily"] = font
    if color:
        kw["color"] = color
    return kw


class _PlainLogFormatter(mpl.ticker.LogFormatter):
    """Log-axis labels as plain numbers: 0.01, 0.1, 1, 10, 200."""

    def _num_to_string(self, x, vmin, vmax):  # noqa: ARG002 - matplotlib's signature
        return f"{x:g}"


def _apply_axis(ax: Axes, axis, opts, visible: bool, which: str, numeric: bool,
                spine: str | None = None) -> None:
    if not visible:
        axis.set_visible(False)
        ax.spines[spine or ("bottom" if which == "x" else "left")].set_visible(False)
        return
    if opts.tick_label_size:
        ax.tick_params(axis=which, labelsize=opts.tick_label_size)
    if opts.tick_label_color:
        ax.tick_params(axis=which, labelcolor=opts.tick_label_color)
    if opts.tick_label_font:
        ax.tick_params(axis=which, labelfontfamily=opts.tick_label_font)
    spines = ("bottom", "top") if which == "x" else ("left", "right")
    if opts.line_color:  # e.g. white axes on a black chart
        ax.tick_params(axis=which, which="both", color=opts.line_color)
        for name in spines:
            ax.spines[name].set_edgecolor(opts.line_color)
    if opts.line_width:
        ax.tick_params(axis=which, which="both", width=opts.line_width)
        for name in spines:
            ax.spines[name].set_linewidth(opts.line_width)
    if not numeric:
        return
    if opts.log_scale:
        (ax.set_xscale if which == "x" else ax.set_yscale)("log")
        # Plain numbers (0.1, 200, 5000) rather than 2×10², with minor labels
        # only when the axis spans few decades, as scientific plots do.
        axis.set_major_formatter(_PlainLogFormatter(labelOnlyBase=False))
        axis.set_minor_formatter(_PlainLogFormatter(labelOnlyBase=False,
                                                    minor_thresholds=(1, 0.4)))
    if opts.minimum is not None or opts.maximum is not None:
        lo, hi = ax.get_xlim() if which == "x" else ax.get_ylim()
        if axis.get_inverted():
            lo, hi = hi, lo
        lo = opts.minimum if opts.minimum is not None else lo
        hi = opts.maximum if opts.maximum is not None else hi
        (ax.set_xlim if which == "x" else ax.set_ylim)(lo, hi)
    if opts.major_unit and opts.major_unit > 0 and not opts.log_scale:
        axis.set_major_locator(mpl.ticker.MultipleLocator(opts.major_unit))
    if opts.reverse:
        axis.set_inverted(not axis.get_inverted())


# ---------------------------------------------------------------------------
# Annotations (tools: point readout, text, pen)
# ---------------------------------------------------------------------------


def format_point_label(x: float, y: float, data: PlotData | None = None) -> str:
    """Text shown for a pinned point: ``(x, y)``, using category names when X is text."""
    if data is not None and not data.x_is_numeric:
        idx = int(round(x))
        if 0 <= idx < len(data.values.index) and abs(x - idx) < 1e-6:
            return f"({_fmt_tick(data.values.index[idx])}, {y:.4g})"
    return f"({x:.4g}, {y:.4g})"


def series_color(spec: ChartSpec, name: str | None, data: PlotData) -> str:
    cols = list(data.values.columns)
    i = cols.index(name) if name in cols else 0
    return _Look(spec, name, i).color if name in cols else "#000000"


def draw_annotations(fig: Figure, ax: Axes, data: PlotData, spec: ChartSpec) -> None:
    """Draw user annotations without letting them change the axis ranges."""
    if not spec.annotations:
        return
    xlim, ylim = ax.get_xlim(), ax.get_ylim()
    _draw_annotations(fig, ax, data, spec)
    ax.set_xlim(xlim)
    ax.set_ylim(ylim)


def _draw_annotations(fig: Figure, ax: Axes, data: PlotData, spec: ChartSpec) -> None:
    fs = spec.style.font_size
    for i, a in enumerate(spec.annotations):
        gid = f"annotation:{i}"
        trans = ax.transData if a.coords == "data" else fig.transFigure
        if a.kind == "stroke" and len(a.points) >= 1:
            pts = np.asarray(a.points, dtype=float)
            (pen,) = ax.plot(pts[:, 0], pts[:, 1], transform=trans, color=a.color or "#000000",
                             linewidth=a.width, alpha=a.alpha, solid_capstyle="round",
                             solid_joinstyle="round", clip_on=False, gid=gid, zorder=5,
                             in_layout=False)  # a stray pen stroke must not squash the chart
            pen._pgs_kind = "stroke"  # drawings may run off the chart; labels may not
        elif a.kind == "point":
            if a.coords == "data" and a.series in getattr(fig, "_pgs_series_trans", {}):
                trans = fig._pgs_series_trans[a.series]  # Y2 axis or offset trace
            _draw_point_label(fig, ax, trans, a, gid, data, spec)
        elif a.kind == "text" and a.text:
            size = a.size or fs
            weight = "bold" if a.bold else "normal"
            text = a.text
            family = a.font or spec.style.font_family
            if a.box_width:
                text = wrap_text(text, a.box_width, size, weight, family)
            bbox = None
            if a.box and a.box_width:
                # A box of the size the user dragged it to (at least tall enough for
                # the text), anchored at the text's top-left corner.
                pad = size * 0.3
                n_lines = text.count("\n") + 1
                h_pt = max(a.box_height or 0.0, n_lines * size * 1.25)
                at_anchor = fig.dpi_scale_trans + mtransforms.ScaledTranslation(a.x, a.y, trans)
                fc, ec, lw, ls, rounded = box_look(a, a.color or "#333333")
                rect = FancyBboxPatch(
                    ((-pad) / 72, -(h_pt + pad) / 72), (a.box_width + 2 * pad) / 72,
                    (h_pt + 2 * pad) / 72,
                    boxstyle="round,pad=0,rounding_size=0.03" if rounded else "square,pad=0",
                    transform=at_anchor, fc=fc, ec=ec, lw=lw, linestyle=ls, clip_on=False,
                    zorder=5.9, gid=gid, in_layout=False)
                ax.add_artist(rect)
            elif a.box:
                fc, ec, lw, ls, rounded = box_look(a, a.color or "#333333")
                bbox = dict(boxstyle="round,pad=0.3" if rounded else "square,pad=0.3", fc=fc, ec=ec,
                            lw=lw, linestyle=ls)
            # (x, y) is the top-left corner of the text box, as in Office apps.
            ha = a.align if a.align in ("left", "center", "right") and a.box_width else "left"
            shift = {"left": 0.0, "center": 0.5, "right": 1.0}[ha] * (a.box_width or 0.0)
            place = mtransforms.offset_copy(trans, fig=fig, x=shift, y=0, units="points") if shift else trans
            t = ax.text(a.x, a.y, text, transform=place, fontsize=size,
                        color=a.color or "#000000", fontweight=weight, ha=ha, va="top",
                        multialignment=ha, linespacing=1.25, clip_on=False, bbox=bbox, zorder=6,
                        fontstyle="italic" if a.italic else "normal", fontfamily=family)
            t.set_gid(gid)


def box_look(a, text_color, point_label: bool = False):
    """Fill (RGBA), border colour, width, dash and rounded corners of the box of a
    point label or text box, from its shape settings (None = the defaults)."""
    from matplotlib.colors import to_rgba

    from .chart_spec import DASH_STYLES

    fill = a.box_fill or "white"
    if fill == "none":
        fc = "none"
    else:
        transparency = a.box_fill_transparency
        if transparency is None:
            transparency = 8.0 if point_label else 0.0
        r, g, b, alpha = to_rgba(fill)
        fc = (r, g, b, alpha * (1 - min(max(transparency, 0.0), 100.0) / 100))
    ec = text_color if a.box_line is None else a.box_line
    lw = a.box_line_width if a.box_line_width is not None else (0.7 if point_label else 0.8)
    ls = DASH_STYLES.get(a.box_line_dash, "-")
    rounded = (a.box_corners or ("rounded" if point_label else "square")) == "rounded"
    return fc, ec, lw, ls, rounded


POINT_LABEL_PAD = 3.0  # points between a point label's box and its text


def point_label_box(a, spec: ChartSpec, data: PlotData | None = None
                    ) -> tuple[str, float, float, float, float, float]:
    """Text, font size and box (dx, dy = top-left offset from the point; w, h) of a
    point label, all in points."""
    fs = spec.style.font_size
    size = a.size or fs * 0.85
    weight = "bold" if a.bold else "normal"
    text = a.text or format_point_label(a.x, a.y, data)
    pad = POINT_LABEL_PAD
    if a.box_width:
        text = wrap_text(text, max(4.0, a.box_width - 2 * pad), size, weight,
                         a.font or spec.style.font_family)
        w = a.box_width
    else:
        w = text_size_pt(text, size, weight, a.font or spec.style.font_family)[0] + 2 * pad
    natural_h = (text.count("\n") + 1) * size * 1.25 + 2 * pad
    h = max(a.box_height or 0.0, natural_h)
    dx = 6.0 if a.dx is None else a.dx
    dy = 6.0 + h if a.dy is None else a.dy
    return text, size, dx, dy, w, h


def _draw_point_label(fig: Figure, ax: Axes, trans, a, gid: str, data: PlotData,
                      spec: ChartSpec) -> None:
    """A pinned value: ring on the point, a text box (movable, resizable) and,
    when the box is away from the point, a connector (line, arrow or callout)."""
    from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

    fs = spec.style.font_size
    color = a.color or series_color(spec, a.series, data)
    ring = a.ring_size if a.ring_size is not None else fs * 0.7
    if a.ring and ring > 0:
        ax.plot([a.x], [a.y], transform=trans, marker="o", markersize=ring,
                markerfacecolor=a.ring_fill or "none", markeredgecolor=a.ring_color or color,
                markeredgewidth=a.ring_width, linestyle="none", clip_on=False,
                gid=gid + ":ring", zorder=6)
    text, size, dx, dy, w, h = point_label_box(a, spec, data)
    at_point = fig.dpi_scale_trans + mtransforms.ScaledTranslation(a.x, a.y, trans)
    fc, ec, lw, ls, rounded = box_look(a, color, point_label=True)
    box = FancyBboxPatch((dx / 72, (dy - h) / 72), w / 72, h / 72,
                         boxstyle="round,pad=0,rounding_size=0.03" if rounded else "square,pad=0",
                         transform=at_point, fc=fc, ec=ec, lw=lw, linestyle=ls, clip_on=False,
                         zorder=6.1, gid=gid, in_layout=False)
    ax.add_artist(box)
    pad = POINT_LABEL_PAD
    ha = a.align if a.align in ("left", "center", "right") else "left"
    tx = {"left": dx + pad, "center": dx + w / 2, "right": dx + w - pad}[ha]
    t = ax.text(tx / 72, (dy - pad) / 72, text, transform=at_point, fontsize=size,
                color=color, fontweight="bold" if a.bold else "normal", ha=ha, va="top",
                multialignment=ha, linespacing=1.25, clip_on=False, zorder=6.2, in_layout=False,
                fontstyle="italic" if a.italic else "normal",
                fontfamily=a.font or spec.style.font_family)
    t.set_gid(gid)
    # Connector, only when the box has been moved away from the point.
    gap_x = max(0.0, dx, -(dx + w))
    gap_y = max(0.0, dy - h, -dy)
    if a.connector == "none" or (gap_x ** 2 + gap_y ** 2) ** 0.5 < 12:
        return
    shrink = (ring / 2 + a.ring_width / 2 + 1.5) if a.ring and ring > 0 else 2.0
    line = color if ec == "none" else ec  # the connector follows the border
    if a.connector == "triangle":
        _draw_bubble_tail(ax, at_point, dx, dy, w, h, gap_x, gap_y, shrink, size, ec, gid,
                          fill=fc, lw=lw, corner=0.03 * 72 if rounded else 0.0)
        return
    cx, cy = (dx + w / 2) / 72, (dy - h / 2) / 72
    style = {"line": "-", "arrow": "-|>,head_length=0.5,head_width=0.25"}.get(a.connector, "-")
    kw = dict(arrowstyle=style, posA=(cx, cy), posB=(0, 0), transform=at_point, patchA=box,
              shrinkA=0,
              shrinkB=shrink, mutation_scale=size * 1.2, color=line,
              lw=max(lw, 0.8) if ec != "none" else 0.8, clip_on=False, zorder=6.05, gid=gid, in_layout=False)
    ax.add_artist(FancyArrowPatch(**kw))


def _draw_bubble_tail(ax: Axes, at_point, dx: float, dy: float, w: float, h: float,
                      gap_x: float, gap_y: float, shrink: float, size: float,
                      color, gid: str, fill="white", lw: float = 0.7,
                      corner: float = 0.03 * 72) -> None:
    """Speech-bubble tail: a wedge from the box edge facing the point to the point.
    Its fill covers the box border where they meet, so box and tail read as one
    outline, like a chat bubble. All values in points; (0, 0) is the point."""
    from matplotlib.lines import Line2D
    from matplotlib.patches import Polygon

    if gap_y >= gap_x:  # point below or above: tail on the bottom or top edge
        edge, lo, hi = (dy - h if dy - h > 0 else dy), dx, dx + w
    else:  # point left or right: tail on the left or right edge
        edge, lo, hi = (dx if dx > 0 else dx + w), dy - h, dy
    half = min(max(size * 0.8, 5.0), (hi - lo) / 3)
    mid = min(max(0.0, lo + corner + half), hi - corner - half)
    inward = 1.0 if (edge == dy - h and gap_y >= gap_x) or (edge == dx and gap_y < gap_x) else -1.0
    if gap_y >= gap_x:
        b1, b2 = (mid - half, edge), (mid + half, edge)
        in1, in2 = (b1[0], edge + inward), (b2[0], edge + inward)
    else:
        b1, b2 = (edge, mid - half), (edge, mid + half)
        in1, in2 = (edge + inward, b1[1]), (edge + inward, b2[1])
    bx, by = (b1[0] + b2[0]) / 2, (b1[1] + b2[1]) / 2
    dist = max((bx ** 2 + by ** 2) ** 0.5, 1e-6)
    tip = (bx / dist * min(shrink, dist * 0.5), by / dist * min(shrink, dist * 0.5))
    pts = lambda *ps: [(x / 72, y / 72) for x, y in ps]  # noqa: E731
    patch = Polygon(pts(in1, b1, tip, b2, in2), closed=True, transform=at_point, fc=fill,
                    ec="none", clip_on=False, zorder=6.15, gid=gid, in_layout=False)
    ax.add_patch(patch)
    if isinstance(color, str) and color == "none":
        return  # no border: the tail is just the filled wedge
    xs, ys = zip(*pts(b1, tip, b2))
    ax.add_line(Line2D(xs, ys, transform=at_point, color=color, lw=lw, solid_joinstyle="miter",
                       clip_on=False, zorder=6.16, gid=gid))


def text_size_pt(text: str, size: float, weight: str = "normal",
                 family: str = "sans-serif") -> tuple[float, float]:
    """Width and height (points) of ``text`` set at ``size``."""
    from matplotlib.font_manager import FontProperties
    from matplotlib.textpath import TextToPath

    prop = FontProperties(size=size, weight=weight, family=family)
    measure = TextToPath()
    lines = text.split("\n")
    w = max((measure.get_text_width_height_descent(ln, prop, ismath=False)[0] if ln else 0.0)
            for ln in lines)
    return w, len(lines) * size * 1.25


def wrap_text(text: str, width_pt: float, size: float, weight: str = "normal",
              family: str = "sans-serif") -> str:
    """Word-wrap ``text`` so no line is wider than ``width_pt`` points."""
    from matplotlib.font_manager import FontProperties
    from matplotlib.textpath import TextToPath

    prop = FontProperties(size=size, weight=weight, family=family)
    measure = TextToPath()

    def width(s: str) -> float:
        return measure.get_text_width_height_descent(s, prop, ismath=False)[0] if s else 0.0

    out: list[str] = []
    for para in text.split("\n"):
        line = ""
        for word in para.split(" "):
            trial = f"{line} {word}" if line else word
            if line and width(trial) > width_pt:
                out.append(line)
                line = word
            else:
                line = trial
            while width(line) > width_pt and len(line) > 1:  # one very long word: hard-break
                cut = len(line) - 1
                while cut > 1 and width(line[:cut]) > width_pt:
                    cut -= 1
                out.append(line[:cut])
                line = line[cut:]
        out.append(line)
    return "\n".join(out)


def nearest_point(fig: Figure, x_px: float, y_px: float, data: PlotData, spec: ChartSpec,
                  max_px: float = 25.0, snap_px: float = 10.0
                  ) -> tuple[str, float, float] | None:
    """Find the plotted value nearest to a display position, for the crosshair tool.

    Snaps to a real data point when one is within ``snap_px``; otherwise reads
    the value off the drawn curve (straight or smoothed) within ``max_px``.
    Returns ``(series, x, y)`` in data coordinates, or ``None``.
    """
    if not fig.axes or spec.chart_family in ("Statistical", "Ternary", "3D") or \
            spec.variant == "Bland-Altman":
        return None  # no single curve to read a value from
    x_pos = _x_positions(data)
    best: tuple[float, str, float, float] | None = None
    for _, name in _visible_series(data, spec):
        y = data.values[name].to_numpy(dtype=float)
        ok = np.isfinite(y)
        if not ok.any():
            continue
        px = series_transform(fig, name).transform(np.column_stack([x_pos[ok], y[ok]]))
        d = np.hypot(px[:, 0] - x_px, px[:, 1] - y_px)
        j = int(np.argmin(d))
        if d[j] <= snap_px and (best is None or d[j] < best[0]):
            best = (float(d[j]), name, float(x_pos[ok][j]), float(y[ok][j]))
    if best is not None:
        return best[1], best[2], best[3]
    # Off the markers: read the value from the drawn line itself.
    for line in [ln for a in fig.axes for ln in a.lines]:
        gid = line.get_gid() or ""
        if not gid.startswith("series:") or line.get_linestyle() in ("None", "none", ""):
            continue
        xd = np.asarray(line.get_xdata(), dtype=float)
        yd = np.asarray(line.get_ydata(), dtype=float)
        ok = np.isfinite(xd) & np.isfinite(yd)
        if ok.sum() < 2:
            continue
        line_trans = line.get_transform()
        pts = line_trans.transform(np.column_stack([xd[ok], yd[ok]]))
        # Project the mouse onto each segment of the polyline.
        a, b = pts[:-1], pts[1:]
        ab = b - a
        denom = np.maximum((ab ** 2).sum(axis=1), 1e-12)
        t = np.clip(((x_px - a[:, 0]) * ab[:, 0] + (y_px - a[:, 1]) * ab[:, 1]) / denom, 0, 1)
        proj = a + ab * t[:, None]
        d = np.hypot(proj[:, 0] - x_px, proj[:, 1] - y_px)
        k = int(np.argmin(d))
        if d[k] <= max_px and (best is None or d[k] < best[0]):
            dx, dy = line_trans.inverted().transform(proj[k])
            best = (float(d[k]), gid.split(":", 1)[1], float(dx), float(dy))
    return (best[1], best[2], best[3]) if best else None


# ---------------------------------------------------------------------------
# Click-to-select
# ---------------------------------------------------------------------------


class _Probe:
    """Minimal MouseEvent stand-in for ``Artist.contains``."""

    def __init__(self, fig: Figure, ax: Axes, x: float, y: float) -> None:
        self.x, self.y = x, y
        self.canvas = fig.canvas
        self.inaxes = ax
        self.name = "button_press_event"


def hit_test(fig: Figure, x_px: float, y_px: float) -> str:
    """Return the gid of the chart element at display position (``x_px``, ``y_px``).

    Display coordinates are matplotlib's (pixels, origin bottom-left). Falls
    back to ``plot_area`` inside the axes and ``chart_area`` elsewhere.
    """
    if not fig.axes:
        return "chart_area"
    ax = fig.axes[0]
    get = getattr(fig.canvas, "get_renderer", None)
    renderer = get() if get else fig._get_renderer()  # noqa: SLF001

    def inside(artist, pad: float = 3.0) -> bool:
        try:
            bb = artist.get_window_extent(renderer)
        except Exception:  # noqa: BLE001 - some artists cannot report extents
            return False
        return (bb.x0 - pad <= x_px <= bb.x1 + pad) and (bb.y0 - pad <= y_px <= bb.y1 + pad)

    # User annotations sit on top of everything else.
    probe = _Probe(fig, ax, x_px, y_px)
    for text in reversed(ax.texts):
        gid = text.get_gid() or ""
        if gid.startswith("annotation:") and inside(text):
            return gid
    for artist in reversed(ax.lines):
        gid = artist.get_gid() or ""
        if gid.startswith("annotation:"):
            artist.set_pickradius(6)
            try:
                if artist.contains(probe)[0]:
                    return gid
            except Exception:  # noqa: BLE001
                pass

    ax2 = secondary_axes(fig)
    leg = ax.get_legend()
    if leg is not None and inside(leg):
        return "legend"
    if ax2 is not None and ax2.yaxis.label.get_text() and inside(ax2.yaxis.label):
        return "axis_title_y2"
    for text in ax.texts:  # titles that were dragged to a spot of their own
        gid = text.get_gid() or ""
        if gid in ("title", "axis_title_x", "axis_title_y") and inside(text):
            return gid
    for title in (ax.title, ax._left_title, ax._right_title):  # noqa: SLF001
        if title.get_text() and inside(title):
            return "title"
    if ax.xaxis.label.get_text() and ax.xaxis.get_visible() and inside(ax.xaxis.label):
        return "axis_title_x"
    if ax.yaxis.label.get_text() and ax.yaxis.get_visible() and inside(ax.yaxis.label):
        return "axis_title_y"

    for a in ([ax2] if ax2 is not None else []) + list(getattr(ax, "_pgs_panels", [])) + [ax]:
        found = _series_hit(fig, a, x_px, y_px)
        if found:
            return found

    if ax.get_window_extent(renderer).contains(x_px, y_px):
        return "plot_area"
    axes_list = [(ax.xaxis, "x_axis"), (ax.yaxis, "y_axis")]
    if ax2 is not None:
        axes_list.append((ax2.yaxis, "y2_axis"))
    for axis, gid in axes_list:
        if axis.get_visible():
            bb = axis.get_tightbbox(renderer)
            if bb is not None and bb.contains(x_px, y_px):
                return gid
    return "chart_area"


def _series_hit(fig: Figure, ax: Axes, x_px: float, y_px: float) -> str | None:
    probe = _Probe(fig, ax, x_px, y_px)
    for artist in reversed(ax.lines):  # topmost first
        gid = artist.get_gid() or ""
        if gid.startswith(("series:", "trendline:", "errorbars:")):
            artist.set_pickradius(6)
            try:
                if artist.contains(probe)[0]:
                    return gid
            except Exception:  # noqa: BLE001
                pass
    for artist in reversed(ax.collections):
        gid = artist.get_gid() or ""
        if gid.startswith(("series:", "errorbars:")):
            try:
                if artist.contains(probe)[0]:
                    return gid
            except Exception:  # noqa: BLE001
                pass
    for patch in reversed(ax.patches):
        gid = patch.get_gid() or ""
        if gid.startswith(("series:", "errorbars:")) and patch.contains_point((x_px, y_px)):
            return gid
    return None
