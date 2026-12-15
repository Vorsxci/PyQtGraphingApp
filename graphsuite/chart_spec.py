"""Chart specification: a plain, Qt-free description of what to draw.

A :class:`ChartSpec` is the single contract between the GUI and the plot
engine. The GUI edits a spec; :func:`graphsuite.plotter.render` turns a
spec plus a DataFrame into a matplotlib ``Figure``. Because a spec is just
nested dataclasses that round-trip through ``dict``/JSON, it can also be
saved as a preset, diffed, or built by hand in a script.

The spec is organised the way Excel's chart tools are:

* ``chart_family`` / ``variant``    -> "Change Chart Type"
* ``elements`` (:class:`ChartElements`) -> "Add Chart Element"
* ``style``, ``x_axis``/``y_axis``, ``series`` -> the "Format ..." pane
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields, is_dataclass
from typing import Any

import pandas as pd

# ---------------------------------------------------------------------------
# Chart catalogue
# ---------------------------------------------------------------------------

#: Chart families and their variants, in menu order.
CHART_FAMILIES: dict[str, list[str]] = {
    "Line": [
        "Line",
        "Line with Markers",
        "Step",
        "Area",
        "Stacked Area",
        "Range Area (Between Two Series)",
    ],
    "X Y (Scatter)": [
        "Scatter",
        "Scatter with Smooth Lines and Markers",
        "Scatter with Smooth Lines",
        "Scatter with Straight Lines and Markers",
        "Scatter with Straight Lines",
        "Stem (Drop Lines)",
        "Stem with Markers",
        "Offset Lines (Waterfall)",
        "Bubble",
        "Two Y Axes",
        "Log-Log",
        "Semi-Log (Log Y)",
        "Semi-Log (Log X)",
        "Stacked Panels (Shared X)",
        "Peak Fit (Deconvolution)",
    ],
    "Bar/Column": [
        "Clustered Column",
        "Stacked Column",
        "100% Stacked Column",
        "Clustered Bar",
        "Stacked Bar",
        "100% Stacked Bar",
    ],
    # Every selected Y column becomes one row of the map (e.g. the CCD rows of
    # a Raman camera image, or the frames of a kinetic series).
    "Heatmap": [
        "Heatmap",
        "Contour Map",
    ],
    # Distributions: each Y column (or each Group value) is one group of values.
    "Statistical": [
        "Histogram",
        "Histogram with Density Curve",
        "Box and Whisker",
        "Violin",
        "Raincloud",
    ],
    # X = angle in degrees (Polar) or category around the circle (Radar).
    "Polar": [
        "Polar Line",
        "Polar Scatter",
        "Radar",
        "Filled Radar",
    ],
    # The first three Y columns are the components A, B, C (any total).
    "Ternary": [
        "Ternary Scatter",
        "Ternary Line",
    ],
    # X = state (R, TS1, INT, P...); each Y series is one pathway's energies.
    "Energy Diagram": [
        "Energy Levels",
        "Energy Levels (Curved Connectors)",
    ],
    # Surface/Wireframe: each Y column is one row of the grid (like Heatmap), or
    # X, one Y and a Z column as long data. Scatter/Line: X, Y and Z columns.
    "3D": [
        "3D Surface",
        "3D Wireframe",
        "3D Scatter",
        "3D Line",
    ],
    # X = reference / method 1, each Y = predicted / method 2.
    "Method Comparison": [
        "Parity Plot",
        "Bland-Altman",
    ],
}

#: Families the plotter can draw today.
IMPLEMENTED_FAMILIES: tuple[str, ...] = tuple(CHART_FAMILIES)

#: Families whose X axis must be numeric.
NUMERIC_X_FAMILIES: tuple[str, ...] = ("X Y (Scatter)", "Method Comparison")

#: Aggregations understood by :mod:`graphsuite.transforms`.
AGGREGATIONS: tuple[str, ...] = ("none", "mean", "median", "sum", "min", "max", "count", "std")

#: Error-bar kinds, named as in Excel's Error Bars menu.
ERROR_BAR_KINDS: dict[str, str] = {
    "none": "None",
    "std_error": "Standard Error",
    "percentage": "Percentage",
    "std_dev": "Standard Deviation",
    "ci95": "95% Confidence Interval",
    "fixed": "Fixed Value",
    "custom": "Custom (from columns)",
}
ERROR_DIRECTIONS: tuple[str, ...] = ("both", "plus", "minus")
#: How a line's errors are drawn: Excel-style bars, or a shaded band that widens
#: with the error (the line "bells out" as the stdev grows), or both.
#: How each error bar ends ("End style").
ERROR_ENDS: dict[str, str] = {"cap": "Cap", "none": "No cap", "round": "Round", "square": "Square",
                              "arrow": "Arrow"}
ERROR_STYLES: dict[str, str] = {"bars": "Bars", "band": "Shaded band", "both": "Bars and band"}

TRENDLINE_KINDS: dict[str, str] = {
    "none": "None",
    "linear": "Linear",
    "exponential": "Exponential",
    "logarithmic": "Logarithmic",
    "polynomial": "Polynomial",
    "power": "Power",
    "moving_average": "Moving Average",
    # Nonlinear least squares (SciPy), Format Data Series › Trendline
    "gaussian": "Gaussian",
    "lorentzian": "Lorentzian",
    "sigmoid": "Sigmoid (4-parameter logistic)",
    "exp_decay": "Exponential decay with offset",
    "exp_rise": "Exponential rise to maximum",
    "michaelis_menten": "Michaelis-Menten",
    "custom": "Custom equation",
}

LEGEND_POSITIONS: tuple[str, ...] = ("none", "right", "top", "left", "bottom", "best")
#: Quick styles for the legend: (label, frame, fill, fill transparency %, border,
#: border width, rounded corners, shadow, text colour or None for the chart's).
LEGEND_STYLES: dict[str, tuple] = {
    "plain": ("Plain (no frame)", False, "none", 0, "none", 0.0, False, False, None),
    "box": ("Box", True, "#ffffff", 0, "#000000", 0.8, False, False, None),
    "rounded": ("Rounded box", True, "#ffffff", 20, "#bfbfbf", 0.8, True, False, None),
    "shadow": ("Box with shadow", True, "#ffffff", 0, "#7f7f7f", 0.8, False, True, None),
    "shaded": ("Shaded", True, "#f2f2f2", 0, "none", 0.0, True, False, None),
    "outline": ("Thin outline", True, "none", 0, "#7f7f7f", 0.5, False, False, None),
    "dark": ("Dark", True, "#262626", 0, "none", 0.0, True, False, "#ffffff"),
}
DATA_LABEL_POSITIONS: tuple[str, ...] = ("none", "center", "above", "below", "left", "right")

LINE_MODES: tuple[str, ...] = ("automatic", "solid", "none")
DASH_STYLES: dict[str, Any] = {
    "solid": "-",
    "dash": (0, (5, 2.5)),
    "long dash": (0, (9, 3)),
    "dot": (0, (1, 2)),
    "dash dot": (0, (5, 2, 1, 2)),
    "long dash dot dot": (0, (9, 2, 1, 2, 1, 2)),
}
CAP_STYLES: tuple[str, ...] = ("round", "flat", "square")
JOIN_STYLES: tuple[str, ...] = ("round", "bevel", "miter")
MARKER_MODES: tuple[str, ...] = ("automatic", "none", "built-in")
MARKER_SHAPES: dict[str, str] = {
    "circle": "o",
    "square": "s",
    "diamond": "D",
    "triangle": "^",
    "triangle down": "v",
    "x": "x",
    "plus": "+",
    "star": "*",
    "dash": "_",
}


def variants_for(family: str) -> list[str]:
    """Return the variants of ``family`` (raises ``KeyError`` if unknown)."""
    return list(CHART_FAMILIES[family])


def default_variant(family: str) -> str:
    return CHART_FAMILIES[family][0]


def family_of(variant: str) -> str | None:
    for fam, variants in CHART_FAMILIES.items():
        if variant in variants:
            return fam
    return None


# ---------------------------------------------------------------------------
# Spec dataclasses
# ---------------------------------------------------------------------------


@dataclass
class StyleOptions:
    """Chart-wide text and look ("Format Chart Area" / "Format Chart Title")."""

    title: str = ""
    title_size: float | None = None  # None -> 1.2 x font_size
    title_bold: bool = True
    title_loc: str = "center"  # center | left | right
    xlabel: str = ""  # empty -> use the X column name
    ylabel: str = ""  # empty -> use the Y column name(s)
    font_size: float = 10.0
    font_family: str = "sans-serif"
    line_width: float = 1.8  # default for series without their own width
    marker_size: float = 5.0  # default for series without their own size
    bar_width: float = 0.8  # fraction of the category slot
    palette: str = "okabe-ito"
    colormap: str = "viridis"  # Heatmap colours (a matplotlib colormap name)
    color_scale_label: str = ""  # Heatmap colour bar title; empty -> "Counts"/"Value"
    xlabel_size: float | None = None  # axis title font sizes; None -> rc default
    ylabel_size: float | None = None
    # Text of the titles, on its own (None = same as the chart's text)
    title_font: str | None = None
    title_color: str | None = None
    title_italic: bool = False
    xlabel_font: str | None = None
    xlabel_color: str | None = None
    xlabel_bold: bool = False
    xlabel_italic: bool = False
    ylabel_font: str | None = None
    ylabel_color: str | None = None
    ylabel_bold: bool = False
    ylabel_italic: bool = False
    # Positions set by dragging on the chart (figure fractions, 0..1); None = automatic.
    title_xy: list[float] | None = None  # centre of the chart title
    xlabel_xy: list[float] | None = None  # centre of the horizontal axis title
    ylabel_xy: list[float] | None = None  # centre of the vertical axis title
    plot_rect: list[float] | None = None  # plot area [left, bottom, width, height]
    y2label: str = ""  # secondary (right) axis title; empty -> its series' name(s)
    waterfall_offset: float | None = None  # Offset Lines: Y step between series; None = auto
    waterfall_shift: float = 0.0  # Offset Lines: X step between series (cascade)
    bubble_size: float = 28.0  # Bubble: diameter (pt) of the largest bubble
    view_elev: float = 25.0  # 3D charts: camera height (degrees), set by dragging
    view_azim: float = -60.0  # 3D charts: camera direction (degrees)
    peak_shape: str = "gaussian"  # Peak Fit: gaussian | lorentzian | voigt
    peak_count: int = 0  # Peak Fit: number of peaks; 0 = find them
    peak_baseline: bool = True  # Peak Fit: fit a straight baseline under the peaks
    peak_table: bool = True  # Peak Fit: list centre, height, FWHM and area on the chart
    hist_bins: int | None = None  # Histogram: number of bins; None = automatic
    dist_points: bool = False  # Box / Violin: show the raw values as dots
    dist_mean: bool = True  # Box / Violin / Raincloud: mark the mean
    inverted: bool = False  # high contrast: black background, white text (greys flipped)
    # True when Invert Colors also swapped the black/white settings (0.29+), so they
    # show as set; projects inverted by older versions keep their old look.
    inverted_settings: bool = False
    background: str = "#ffffff"  # chart area; "none" = transparent (no fill)
    plot_background: str = "#ffffff"  # plot area; "none" = transparent (no fill)
    figure_width_in: float = 6.4
    figure_height_in: float = 4.0
    dpi: int = 150
    # Kept for presets saved before ChartElements existed.
    legend: bool = True
    grid: bool = True


@dataclass
class ChartElements:
    """Which chart elements are shown ("Add Chart Element")."""

    axis_x: bool = True
    axis_y: bool = True
    axis_title_x: bool = True
    axis_title_y: bool = True
    chart_title: bool = True  # shown when there is title text
    data_labels: str = "none"  # one of DATA_LABEL_POSITIONS
    data_label_format: str = "{:.3g}"
    error_bars: str = "none"  # key of ERROR_BAR_KINDS
    error_amount: float | None = None  # % for percentage, value for fixed, n for std_dev
    error_direction: str = "both"
    error_cap: bool = True
    gridlines_major_x: bool = False
    gridlines_major_y: bool = True
    gridlines_minor_x: bool = False
    gridlines_minor_y: bool = False
    legend: str = "best"  # one of LEGEND_POSITIONS
    legend_font_size: float | None = None
    legend_sources: bool = True  # name each series' table in the legend when a graph mixes tables
    legend_xy: list[float] | None = None  # dragged legend: its top-left corner (figure fraction)
    # Legend look (Format Legend): a quick style, then anything set here on top of it
    legend_style: str = "plain"  # key of LEGEND_STYLES
    legend_fill: str | None = None  # None -> from the style; "none" -> no fill
    legend_fill_transparency: float | None = None  # %
    legend_border: str | None = None  # None -> from the style; "none" -> no border
    legend_border_width: float | None = None  # pt
    legend_text_color: str | None = None  # None -> from the style (chart text colour)
    legend_bold: bool = False
    legend_italic: bool = False
    legend_font: str | None = None  # None -> chart font
    legend_columns: int = 0  # 0 = automatic (one column, a row at top/bottom)
    legend_reverse: bool = False  # list the series in reverse order
    legend_title: str | None = None  # None -> the Group by column; "" -> no title
    legend_marker_length: float | None = None  # sample line length, in font sizes
    legend_spacing: float | None = None  # gap between entries, in font sizes
    trendline: str = "none"  # default for series without their own trendline
    color_scale: bool = True  # Heatmap colour bar


@dataclass
class AxisOptions:
    """One axis ("Format Axis")."""

    minimum: float | None = None
    maximum: float | None = None
    log_scale: bool = False
    reverse: bool = False
    major_unit: float | None = None
    tick_label_size: float | None = None
    tick_label_color: str | None = None  # None -> chart text colour
    tick_label_font: str | None = None  # None -> chart font
    line_color: str | None = None  # axis line and tick marks; None -> chart default (black)
    line_width: float | None = None  # axis line and tick marks (pt); None -> default


@dataclass
class SeriesStyle:
    """Look of one series ("Format Data Series"). ``None`` = automatic."""

    display_name: str | None = None
    visible: bool = True
    # Line
    line: str = "automatic"  # one of LINE_MODES
    color: str | None = None
    transparency: float = 0.0  # 0..1, like Excel's 0-100 %
    width: float | None = None
    dash: str = "solid"
    cap: str = "round"
    join: str = "round"
    smooth: bool | None = None  # None -> decided by the chart variant
    smooth_method: str = "auto"  # key of transforms.SMOOTH_METHODS
    smooth_amount: float = 1.0  # smoothing spline: how much it smooths (0 = through points)
    # Marker
    marker: str = "automatic"  # one of MARKER_MODES
    marker_shape: str = "circle"
    marker_size: float | None = None
    marker_fill: str | None = None  # None -> line colour
    marker_edge: str | None = None  # None -> line colour
    # Fill (bars / areas)
    fill: str | None = None  # None -> line colour
    # Per-series extras
    error_column: str | None = None  # used when this series' error type is "custom"
    error_minus_column: str | None = None  # custom: a different column below (asymmetric)
    x_error_column: str | None = None  # horizontal error bars from this column
    # This series' own error bars; None = same as the chart (elements.error_*)
    error_kind: str | None = None  # key of ERROR_BAR_KINDS
    error_amount: float | None = None
    error_direction: str | None = None  # one of ERROR_DIRECTIONS
    error_bars_visible: bool = True  # False after deleting this series' error bars
    error_style: str = "bars"  # one of ERROR_STYLES: bars, a shaded band, or both
    error_color: str | None = None  # bars: None -> series colour
    error_width: float | None = None  # bars: line width (pt); None -> half the series line
    error_dash: str = "solid"
    error_line_cap: str = "flat"  # unused (kept so older project files still load)
    error_end: str = "cap"  # bars: how each bar ends, one of ERROR_ENDS
    error_cap_size: float = 3.0  # bars: size of the ends (pt); 0 -> none
    error_transparency: float = 0.0  # bars: 0..1
    band_color: str | None = None  # band: None -> series colour
    band_transparency: float = 0.75  # band: 0..1
    band_smooth: bool | None = None  # band: None -> smooth when the line is smooth
    band_outline: bool = False
    band_outline_width: float = 0.8
    band_outline_dash: str = "solid"
    trendline: str | None = None  # None -> elements.trendline
    trend_order: int = 2
    trend_period: int = 2
    trend_show_equation: bool = False
    trend_show_r2: bool = False
    trend_equation: str = ""  # Custom equation trendline, e.g. "a*exp(-b*x) + c"
    trend_confidence: bool = False  # shade the 95% confidence band of the fit


ANNOTATION_KINDS: tuple[str, ...] = ("point", "text", "stroke")
CONNECTORS: dict[str, str] = {"none": "None", "line": "Line", "arrow": "Arrow", "triangle": "Triangle (callout)"}


@dataclass
class Annotation:
    """Something the user added on top of the chart with the drawing tools.

    ``coords`` is ``"data"`` (moves with the axes, e.g. a label on a point)
    or ``"figure"`` (0..1 across the whole figure, e.g. a note in a margin).
    """

    kind: str = "text"  # "point" (pinned x/y readout) | "text" | "stroke" (pen)
    x: float = 0.0
    y: float = 0.0
    coords: str = "data"
    text: str = ""
    series: str | None = None  # for "point": the series it belongs to
    points: list[list[float]] = field(default_factory=list)  # for "stroke"
    color: str | None = None  # None -> black (text/pen) or series colour (point)
    size: float | None = None  # font size; None -> chart font size
    bold: bool = False
    italic: bool = False
    font: str | None = None  # None -> chart font
    align: str = "left"  # text boxes and point labels: left | center | right
    box: bool = False  # draw a box behind text
    box_width: float | None = None  # text box width in points (wraps text); None = no wrap
    box_height: float | None = None  # text box height in points; None = fit the text
    dx: float | None = None  # point label: box top-left, in points from the point; None = default
    dy: float | None = None
    connector: str = "line"  # point label -> point: "none" | "line" | "arrow" | "triangle"
    ring: bool = True  # point label: circle on the point
    ring_size: float | None = None  # its diameter (pt); None -> 0.7 x chart font size
    ring_width: float = 1.4  # its line width (pt)
    ring_color: str | None = None  # None -> the label colour
    ring_fill: str | None = None  # None -> no fill
    # Box behind a point label or text box, set like a shape (Format › Box)
    box_fill: str | None = None  # None -> white; "none" -> no fill
    box_fill_transparency: float | None = None  # %; None -> 8 for point labels, 0 for text boxes
    box_line: str | None = None  # border; None -> same as the text colour; "none" -> no border
    box_line_width: float | None = None  # pt; None -> 0.7 (point label) / 0.8 (text box)
    box_line_dash: str = "solid"  # key of DASH_STYLES
    box_corners: str | None = None  # "rounded" | "square"; None -> rounded label, square text box
    width: float = 2.0  # pen width (pt)
    alpha: float = 1.0  # < 1 for the highlighter


#: Every colour setting in a spec, by field name (StyleOptions, AxisOptions,
#: SeriesStyle, Annotation). Used by Invert Colors to swap black and white.
COLOR_FIELDS = frozenset({
    "title_color", "xlabel_color", "ylabel_color", "background", "plot_background",
    "tick_label_color", "line_color", "color", "marker_fill", "marker_edge", "fill",
    "error_color", "band_color", "ring_color", "ring_fill", "box_fill", "box_line",
    "legend_fill", "legend_border", "legend_text_color",
})


def flip_grey(color: str | None) -> str | None:
    """Black <-> white (and each grey to its opposite); real colours, None
    (automatic) and "none" stay as they are."""
    if not isinstance(color, str) or color.lower() == "none":
        return color
    from matplotlib.colors import to_hex, to_rgba

    try:
        r, g, b, a = to_rgba(color)
    except ValueError:
        return color
    if max(r, g, b) - min(r, g, b) > 0.06:
        return color
    return to_hex((1 - r, 1 - g, 1 - b, a), keep_alpha=a < 1)


def swap_black_and_white(spec: "ChartSpec") -> None:
    """Flip every black, white or grey colour setting of ``spec`` in place,
    so the settings show what the chart shows (Chart › Invert Colors)."""
    def walk(obj):
        if isinstance(obj, dict):
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for v in obj:
                walk(v)
        elif is_dataclass(obj):
            for f in fields(obj):
                v = getattr(obj, f.name)
                if f.name in COLOR_FIELDS and isinstance(v, str):
                    setattr(obj, f.name, flip_grey(v))
                elif isinstance(v, (dict, list)) or is_dataclass(v):
                    walk(v)
    walk([spec.style, spec.elements, spec.x_axis, spec.y_axis, spec.y2_axis, spec.series,
          spec.annotations])


@dataclass
class ChartSpec:
    """Everything needed to draw one chart, independent of any GUI."""

    chart_family: str = "Line"
    variant: str = "Line"
    dataset_key: str | None = None
    x: str | None = None
    y: list[str] = field(default_factory=list)
    group: str | None = None
    z: str | None = None  # Bubble size / 3D Z column (None = the last Y column)
    secondary_y: list[str] = field(default_factory=list)  # series on the right (Y2) axis
    # Series from other loaded files: dataset key -> its X column (None = row
    # number). Their columns are named "<column> (<dataset key>)" in y/series;
    # see graphsuite.sources.
    extra_datasets: dict[str, str | None] = field(default_factory=dict)
    transforms: dict[str, Any] = field(default_factory=dict)
    overlays: list[dict[str, Any]] = field(default_factory=list)  # reserved
    style: StyleOptions = field(default_factory=StyleOptions)
    elements: ChartElements = field(default_factory=ChartElements)
    x_axis: AxisOptions = field(default_factory=AxisOptions)
    y_axis: AxisOptions = field(default_factory=AxisOptions)
    y2_axis: AxisOptions = field(default_factory=AxisOptions)  # secondary (right) axis
    series: dict[str, SeriesStyle] = field(default_factory=dict)
    annotations: list[Annotation] = field(default_factory=list)

    # -- helpers -----------------------------------------------------------

    def series_style(self, name: str) -> SeriesStyle:
        """Return the style for series ``name``, creating it if needed."""
        if name not in self.series:
            self.series[name] = SeriesStyle()
        return self.series[name]

    # -- serialisation -----------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ChartSpec":
        kwargs = _filter(cls, data)
        for name, sub in (("style", StyleOptions), ("elements", ChartElements),
                          ("x_axis", AxisOptions), ("y_axis", AxisOptions),
                          ("y2_axis", AxisOptions)):
            if isinstance(kwargs.get(name), dict):
                kwargs[name] = sub(**_filter(sub, kwargs[name]))
        if isinstance(kwargs.get("series"), dict):
            kwargs["series"] = {
                k: SeriesStyle(**_filter(SeriesStyle, v)) if isinstance(v, dict) else v
                for k, v in kwargs["series"].items()
            }
        if isinstance(kwargs.get("annotations"), list):
            kwargs["annotations"] = [
                Annotation(**_filter(Annotation, a)) if isinstance(a, dict) else a
                for a in kwargs["annotations"]
            ]
        if isinstance(kwargs.get("y"), str):
            kwargs["y"] = [kwargs["y"]]
        return cls(**kwargs)

    def copy(self) -> "ChartSpec":
        return ChartSpec.from_dict(self.to_dict())

    # -- validation --------------------------------------------------------

    def validate(self, df: pd.DataFrame | None = None) -> list[str]:
        """Return a list of human-readable problems (empty list = OK)."""
        problems: list[str] = []
        if self.chart_family not in CHART_FAMILIES:
            problems.append(f"Unknown chart family '{self.chart_family}'.")
        elif self.variant not in CHART_FAMILIES[self.chart_family]:
            problems.append(f"'{self.variant}' is not a variant of {self.chart_family}.")
        elif self.chart_family not in IMPLEMENTED_FAMILIES:
            problems.append(f"{self.chart_family} charts are not implemented yet.")

        if not self.y:
            problems.append("Choose at least one Y column.")
        if self.group and len(self.y) > 1 and self.chart_family != "Ternary":
            problems.append("Use either a Group column or several Y columns, not both.")
        if self.chart_family == "Ternary" and len(self.y) < 3:
            problems.append("Ternary charts need three Y columns (components A, B and C).")

        agg = self.transforms.get("aggregate", "none")
        if agg not in AGGREGATIONS:
            problems.append(f"Unknown aggregation '{agg}'.")
        if self.elements.error_bars not in ERROR_BAR_KINDS:
            problems.append(f"Unknown error-bar kind '{self.elements.error_bars}'.")
        for name, st in self.series.items():
            if st.error_kind is not None and st.error_kind not in ERROR_BAR_KINDS:
                problems.append(f"Unknown error-bar kind '{st.error_kind}' for '{name}'.")
            if st.error_direction is not None and st.error_direction not in ERROR_DIRECTIONS:
                problems.append(f"Unknown error-bar direction '{st.error_direction}' for '{name}'.")
        if self.elements.legend not in LEGEND_POSITIONS:
            problems.append(f"Unknown legend position '{self.elements.legend}'.")

        if df is not None:
            cols = set(map(str, df.columns))
            for label, col in [("X", self.x), ("Group", self.group), ("Z", self.z)]:
                if col and col not in cols:
                    problems.append(f"{label} column '{col}' is not in the dataset.")
            for col in self.y:
                if col not in cols:
                    problems.append(f"Y column '{col}' is not in the dataset.")
                elif agg != "count" and not pd.api.types.is_numeric_dtype(df[col]):
                    problems.append(f"Y column '{col}' is not numeric.")
            if (self.chart_family in NUMERIC_X_FAMILIES and self.x and self.x in cols
                    and not pd.api.types.is_numeric_dtype(df[self.x])):
                problems.append(f"Scatter charts need a numeric X column; '{self.x}' is text.")
            for name, st in self.series.items():
                if (st.error_kind or self.elements.error_bars) == "custom":
                    if st.error_column and st.error_column not in cols:
                        problems.append(f"Error column '{st.error_column}' is not in the dataset.")
        return problems

    def summary(self) -> str:
        """Short one-line description for the status bar."""
        ys = ", ".join(self.y) if self.y else "—"
        parts = [f"{self.chart_family} › {self.variant}", f"x={self.x or 'index'}", f"y={ys}"]
        if self.group:
            parts.append(f"group={self.group}")
        agg = self.transforms.get("aggregate", "none")
        if agg != "none":
            parts.append(f"agg={agg}")
        return " | ".join(parts)


def _filter(cls: type, data: dict[str, Any]) -> dict[str, Any]:
    """Keep only keys that are fields of dataclass ``cls`` (tolerates old presets)."""
    assert is_dataclass(cls)
    known = {f.name for f in fields(cls)}
    return {k: v for k, v in data.items() if k in known}


def rename_dataset_in_spec(d: dict, old: str, new: str, columns: list[str]) -> None:
    """Point a spec dict at a renamed table (dataset key ``old`` -> ``new``).

    ``columns`` are the table's columns: a graph that pulls series from it
    names them ``"<column> (<table>)"``, and those names change too.
    """
    if d.get("dataset_key") == old:
        d["dataset_key"] = new
    extra = d.get("extra_datasets")
    if isinstance(extra, dict) and old in extra:
        d["extra_datasets"] = {(new if k == old else k): v for k, v in extra.items()}
        for c in columns:
            rename_column_in_spec(d, f"{c} ({old})", f"{c} ({new})")


def rename_column_in_spec(d: dict, old: str, new: str) -> None:
    """Point a spec dict (``ChartSpec.to_dict()``) at a renamed data column."""
    for key in ("x", "group", "z"):
        if d.get(key) == old:
            d[key] = new
    for key in ("y", "secondary_y"):
        if isinstance(d.get(key), list):
            d[key] = [new if c == old else c for c in d[key]]
    series = d.get("series")
    if isinstance(series, dict):
        if old in series and new not in series:
            series[new] = series.pop(old)
        for st in series.values():
            if isinstance(st, dict) and st.get("error_column") == old:
                st["error_column"] = new
    for a in d.get("annotations", []) or []:
        if isinstance(a, dict) and a.get("series") == old:
            a["series"] = new
