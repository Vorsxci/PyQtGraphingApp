import sys

import pytest
from matplotlib.figure import Figure

from graphsuite import plotter
from graphsuite.chart_spec import CHART_FAMILIES, ChartSpec


@pytest.mark.parametrize("family,variant",
                         [(f, v) for f in CHART_FAMILIES for v in CHART_FAMILIES[f]])
def test_every_variant_renders(wide_df, family, variant):
    x = "row" if family in ("X Y (Scatter)", "Method Comparison") else "month"
    df = wide_df.assign(row=range(1, len(wide_df) + 1), east=[3, 4, 5, 6])
    y = ["north", "south", "east"] if family == "Ternary" else ["north", "south"]
    spec = ChartSpec(chart_family=family, variant=variant, x=x, y=y)
    fig = plotter.render(df, spec)
    assert isinstance(fig, Figure)
    ax = fig.axes[0]
    if family == "Heatmap":
        assert len(fig.axes) == 2  # a colour scale instead of a legend
    elif family == "3D":
        assert ax.name == "3d"
    elif family == "Ternary":
        assert any(ln.get_gid() == "series:north" for ln in ax.lines)  # one set of points
    elif variant == "Stacked Panels (Shared X)":
        assert len(ax._pgs_panels) == 2  # one panel per series, names on their Y axes
    elif family == "Statistical" and not variant.startswith("Histogram"):
        assert ax.get_xticklabels()  # groups are named on the axis, not in a legend
    elif variant == "Bubble":
        assert ax.collections  # one series, sized by the other: no legend needed
    else:
        assert ax.get_legend() is not None  # two series -> legend
    fig.canvas.draw()  # full draw catches layout errors


def test_bar_counts_match_data(wide_df):
    spec = ChartSpec(chart_family="Bar/Column", variant="Clustered Column", x="month",
                     y=["north", "south"])
    ax = plotter.render(wide_df, spec).axes[0]
    assert len(ax.patches) == 8
    heights = sorted(p.get_height() for p in ax.patches)
    assert heights[-1] == 15.0


def test_horizontal_bar_swaps_axis_labels(wide_df):
    spec = ChartSpec(chart_family="Bar/Column", variant="Clustered Bar", x="month", y=["north"])
    ax = plotter.render(wide_df, spec).axes[0]
    assert ax.get_ylabel() == "month" and ax.get_xlabel() == "north"


def test_percent_stacked_tops_at_100(wide_df):
    spec = ChartSpec(chart_family="Bar/Column", variant="100% Stacked Column", x="month",
                     y=["north", "south"])
    ax = plotter.render(wide_df, spec).axes[0]
    tops = {round(p.get_y() + p.get_height(), 6) for p in ax.patches}
    assert 100.0 in tops and max(tops) == pytest.approx(100.0)


def test_grouped_line_with_error_band(long_df):
    spec = ChartSpec(x="t", y=["v"], group="cond", transforms={"aggregate": "mean"})
    spec.elements.error_bars = "std_dev"
    ax = plotter.render(long_df, spec).axes[0]
    assert len([ln for ln in ax.lines if (ln.get_gid() or "").startswith("series:")]) == 2
    assert {c.get_gid() for c in ax.collections} == {"errorbars:a", "errorbars:b"}


def test_style_applies_title_and_labels(wide_df):
    spec = ChartSpec(x="month", y=["north"])
    spec.style.title, spec.style.ylabel = "Sales", "Units"
    ax = plotter.render(wide_df, spec).axes[0]
    assert ax.get_title() == "Sales" and ax.get_ylabel() == "Units"


def test_invalid_spec_raises(wide_df):
    with pytest.raises(ValueError, match="not in the dataset"):
        plotter.render(wide_df, ChartSpec(x="month", y=["missing"]))


@pytest.mark.parametrize("ext", ["png", "svg", "pdf"])
def test_export(tmp_path, wide_df, ext):
    out = tmp_path / f"chart.{ext}"
    plotter.export(wide_df, ChartSpec(x="month", y=["north"]), str(out))
    assert out.stat().st_size > 0
    if ext == "svg":
        assert "<text" in out.read_text()  # text kept as text (editable)


def test_plot_modules_do_not_import_qt():
    for name in list(sys.modules):
        if name.startswith("graphsuite"):
            del sys.modules[name]
    qt_before = {m for m in sys.modules if m.startswith("PyQt")}
    import graphsuite.plotter  # noqa: F401
    import graphsuite.transforms  # noqa: F401
    import graphsuite.data_loader  # noqa: F401
    import graphsuite.chart_spec  # noqa: F401
    assert {m for m in sys.modules if m.startswith("PyQt")} == qt_before


@pytest.fixture
def reps():
    import pandas as pd
    return pd.DataFrame({"Time": [10, 60, 120, 180, 240], "S1": [20.0, 77, 45, 72, 39],
                         "S2": [14.0, 37, 88, 44, 23], "S1 stdev": [0.2, 0.1, 3.2, 1.5, 0.6],
                         "S2 stdev": [3.2, 0.4, 9.1, 0.6, 0.3]})


def test_scatter_smooth_with_custom_error_bars(reps):
    spec = ChartSpec(chart_family="X Y (Scatter)", variant="Scatter with Smooth Lines and Markers",
                     x="Time", y=["S1", "S2"])
    spec.elements.error_bars = "custom"
    spec.series_style("S1").error_column = "S1 stdev"
    spec.series_style("S2").error_column = "S2 stdev"
    ax = plotter.render(reps, spec).axes[0]
    smooth = [ln for ln in ax.lines if ln.get_gid() == "series:S1" and ln.get_linestyle() != "None"]
    assert len(smooth) == 1 and len(smooth[0].get_xdata()) > 50  # interpolated curve
    assert {c.get_gid() for c in ax.collections} == {"errorbars:S1", "errorbars:S2"}


def test_scatter_needs_numeric_x(wide_df):
    spec = ChartSpec(chart_family="X Y (Scatter)", variant="Scatter", x="month", y=["north"])
    with pytest.raises(ValueError, match="numeric X"):
        plotter.render(wide_df, spec)


def test_series_style_overrides(reps):
    spec = ChartSpec(chart_family="X Y (Scatter)", variant="Scatter with Straight Lines",
                     x="Time", y=["S1", "S2"])
    st = spec.series_style("S1")
    st.color, st.width, st.dash, st.transparency = "#ff0000", 3.0, "dash", 0.5
    st.marker, st.marker_shape = "built-in", "square"
    spec.series_style("S2").visible = False
    ax = plotter.render(reps, spec).axes[0]
    line = next(ln for ln in ax.lines if ln.get_gid() == "series:S1" and ln.get_linestyle() != "None")
    assert line.get_color() == "#ff0000" and line.get_linewidth() == 3.0 and line.get_alpha() == 0.5
    marks = next(ln for ln in ax.lines if ln.get_gid() == "series:S1" and ln.get_linestyle() == "None")
    assert marks.get_marker() == "s"
    assert not any(ln.get_gid() == "series:S2" for ln in ax.lines)


def test_chart_elements(reps):
    spec = ChartSpec(chart_family="X Y (Scatter)", variant="Scatter", x="Time", y=["S1", "S2"])
    el = spec.elements
    el.axis_title_x = False
    el.legend = "none"
    el.data_labels = "above"
    el.gridlines_major_x = True
    spec.style.title = "Hidden"
    el.chart_title = False
    spec.series_style("S1").trendline = "linear"
    spec.series_style("S1").trend_show_r2 = True
    ax = plotter.render(reps, spec).axes[0]
    assert ax.get_xlabel() == "" and ax.get_legend() is None and ax.get_title() == ""
    assert any(ln.get_gid() == "trendline:S1" for ln in ax.lines)
    texts = [t.get_text() for t in ax.texts]
    assert "77" in texts and any(t.startswith("R²") for t in texts)
    assert any(g.get_visible() for g in ax.xaxis.get_gridlines())


@pytest.mark.parametrize("pos", ["right", "top", "left", "bottom", "best"])
def test_legend_positions(reps, pos):
    spec = ChartSpec(chart_family="X Y (Scatter)", variant="Scatter", x="Time", y=["S1", "S2"])
    spec.elements.legend = pos
    assert plotter.render(reps, spec).axes[0].get_legend() is not None


def test_axis_options(reps):
    spec = ChartSpec(chart_family="X Y (Scatter)", variant="Scatter", x="Time", y=["S1"])
    spec.y_axis.minimum, spec.y_axis.maximum = 0, 100
    spec.x_axis.log_scale = True
    spec.y_axis.reverse = True
    ax = plotter.render(reps, spec).axes[0]
    assert ax.get_ylim() == (100, 0) and ax.get_xscale() == "log"


def test_hit_test_finds_elements(reps):
    spec = ChartSpec(chart_family="X Y (Scatter)", variant="Scatter with Straight Lines and Markers",
                     x="Time", y=["S1", "S2"])
    spec.style.title = "Title"
    spec.elements.legend = "right"
    fig = plotter.render(reps, spec)
    fig.canvas.draw()
    ax = fig.axes[0]
    bb = ax.title.get_window_extent()
    assert plotter.hit_test(fig, (bb.x0 + bb.x1) / 2, (bb.y0 + bb.y1) / 2) == "title"
    assert plotter.hit_test(fig, *ax.transData.transform((120, 88))) == "series:S2"
    bb = ax.get_legend().get_window_extent()
    assert plotter.hit_test(fig, (bb.x0 + bb.x1) / 2, (bb.y0 + bb.y1) / 2) == "legend"
    bb = ax.xaxis.label.get_window_extent()
    assert plotter.hit_test(fig, (bb.x0 + bb.x1) / 2, (bb.y0 + bb.y1) / 2) == "axis_title_x"
    assert plotter.hit_test(fig, *ax.transAxes.transform((0.5, 0.97))) == "plot_area"
    assert plotter.hit_test(fig, 2, 2) == "chart_area"


def test_render_png_thumbnail(reps):
    spec = ChartSpec(chart_family="X Y (Scatter)", variant="Scatter", x="Time", y=["S1"])
    png = plotter.render_png(reps, spec, 120, 80)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


def test_annotations_draw_export_and_keep_axis_range(reps, tmp_path):
    from graphsuite.chart_spec import Annotation
    spec = ChartSpec(chart_family="X Y (Scatter)", variant="Scatter with Straight Lines",
                     x="Time", y=["S1", "S2"])
    before = plotter.render(reps, spec).axes[0].get_ylim()
    spec.annotations = [
        Annotation(kind="point", series="S2", x=120, y=88),
        Annotation(kind="text", x=150, y=95, text="far away note", box=True),
        Annotation(kind="text", x=0.02, y=0.02, coords="figure", text="n = 3"),
        Annotation(kind="stroke", points=[[50, -100], [200, 900]], width=8, alpha=0.4),
    ]
    fig = plotter.render(reps, spec)
    ax = fig.axes[0]
    assert ax.get_ylim() == before  # annotations never rescale the axes
    texts = {t.get_gid(): t.get_text() for t in ax.texts}
    assert texts["annotation:0"] == "(120, 88)"
    assert texts["annotation:1"] == "far away note" and texts["annotation:2"] == "n = 3"
    assert any(ln.get_gid() == "annotation:3" for ln in ax.lines)
    fig.canvas.draw()
    bb = [t for t in ax.texts if t.get_gid() == "annotation:1"][0].get_window_extent()
    assert plotter.hit_test(fig, (bb.x0 + bb.x1) / 2, (bb.y0 + bb.y1) / 2) == "annotation:1"
    out = tmp_path / "a.svg"
    plotter.export(reps, spec, str(out))
    svg = out.read_text()
    assert "far away note" in svg and "(120, 88)" in svg


def test_nearest_point_snaps_to_points_and_reads_curves(reps):
    from graphsuite.transforms import prepare
    spec = ChartSpec(chart_family="X Y (Scatter)", variant="Scatter with Straight Lines",
                     x="Time", y=["S1", "S2"])
    fig = plotter.render(reps, spec)
    fig.canvas.draw()
    ax, data = fig.axes[0], prepare(reps, spec)
    assert plotter.nearest_point(fig, *ax.transData.transform((120, 88)), data, spec) == ("S2", 120.0, 88.0)
    name, x, y = plotter.nearest_point(fig, *ax.transData.transform((90, 62.5)), data, spec)
    assert name == "S2" and x == pytest.approx(90, abs=3) and y == pytest.approx(62.5, abs=3)
    assert plotter.nearest_point(fig, *ax.transAxes.transform((0.03, 0.99)), data, spec) is None


def test_point_label_uses_category_names(wide_df):
    from graphsuite.transforms import prepare
    data = prepare(wide_df, ChartSpec(x="month", y=["north"]))
    assert plotter.format_point_label(2.0, 15.0, data) == "(Mar, 15)"


def test_transparent_backgrounds_export(reps, tmp_path):
    import matplotlib.image as mpimg
    spec = ChartSpec(chart_family="X Y (Scatter)", variant="Scatter", x="Time", y=["S1"])
    spec.style.background = "none"
    spec.style.plot_background = "none"
    out = tmp_path / "t.png"
    plotter.export(reps, spec, str(out))
    img = mpimg.imread(out)
    assert img.shape[2] == 4 and img[2, 2, 3] == 0  # corner pixel fully transparent
    spec.style.background = "#ffeecc"
    plotter.export(reps, spec, str(out))
    img = mpimg.imread(out)
    assert img[2, 2, 3] == 1 and abs(img[2, 2, 0] - 1.0) < 0.01 and abs(img[2, 2, 2] - 0.8) < 0.01


def test_wrap_text():
    out = plotter.wrap_text("The quick brown fox jumps over the lazy dog", 80, 10)
    assert "\n" in out and out.replace("\n", " ") == "The quick brown fox jumps over the lazy dog"


def test_error_band_and_bar_styles():
    import pandas as pd
    from matplotlib.collections import LineCollection
    from matplotlib.patches import Polygon

    from graphsuite import plotter
    from graphsuite.chart_spec import ChartSpec
    df = pd.DataFrame({"t": [10, 60, 120, 180, 240], "y": [17.0, 50, 67, 71, 40],
                       "sd": [1.3, 0.3, 4.8, 10.6, 0.4]})
    spec = ChartSpec(chart_family="X Y (Scatter)", variant="Scatter with Smooth Lines", x="t", y=["y"])
    spec.elements.error_bars = "custom"
    st = spec.series_style("y")
    st.error_column = "sd"
    st.error_style = "band"
    fig = plotter.render(df, spec)
    ax = fig.axes[0]
    bands = [p for p in ax.patches if isinstance(p, Polygon) and p.get_gid() == "errorbars:y"]
    assert len(bands) == 1
    assert not [c for c in ax.collections if c.get_gid() == "errorbars:y"]  # no bars
    assert plotter.hit_test(fig, *ax.transData.transform((180, 78))) == "errorbars:y"
    st.error_style = "bars"
    st.error_color, st.error_width, st.error_dash, st.error_cap_size = "#ff0000", 2.5, "dash", 6
    fig = plotter.render(df, spec)
    bars = [c for c in fig.axes[0].collections if isinstance(c, LineCollection)
            and c.get_gid() == "errorbars:y"]
    assert bars and bars[0].get_linewidth()[0] == 2.5
    assert tuple(bars[0].get_color()[0][:3]) == (1.0, 0.0, 0.0)


def test_error_bar_ends_and_transparency():
    import pandas as pd

    from graphsuite import plotter
    from graphsuite.chart_spec import ChartSpec
    df = pd.DataFrame({"t": [1, 2, 3], "y": [5.0, 6, 7], "sd": [1.0, 1, 1]})
    spec = ChartSpec(chart_family="X Y (Scatter)", variant="Scatter with Straight Lines", x="t", y=["y"])
    spec.elements.error_bars = "custom"
    st = spec.series_style("y")
    st.error_column = "sd"
    st.error_transparency = 0.5
    st.error_dash = "dot"

    def caps():
        ax = plotter.render(df, spec).axes[0]
        bars = [c for c in ax.collections if c.get_gid() == "errorbars:y"]
        ends = [ln for ln in ax.lines if ln.get_gid() == "errorbars:y"]
        return bars, ends

    bars, ends = caps()
    assert abs(bars[0].get_alpha() - 0.5) < 1e-6
    assert {ln.get_marker() for ln in ends} == {"_"}  # Excel's cap
    assert bars[0].get_capstyle() == "butt"  # dots of a dotted bar don't change
    st.error_end = "arrow"
    _, ends = caps()
    assert {ln.get_marker() for ln in ends} == {"^", "v"}
    st.error_end = "round"
    _, ends = caps()
    assert {ln.get_marker() for ln in ends} == {"o"}
    st.error_end = "none"
    _, ends = caps()
    assert not ends or all(ln.get_markersize() == 0 for ln in ends)


def test_axis_titles_have_their_own_text_format():
    import pandas as pd
    from matplotlib.colors import to_hex

    from graphsuite import plotter
    from graphsuite.chart_spec import ChartSpec
    df = pd.DataFrame({"t": [1, 2, 3], "y": [5.0, 6, 7]})
    spec = ChartSpec(chart_family="Line", variant="Line", x="t", y=["y"])
    s = spec.style
    s.ylabel_color, s.ylabel_size, s.ylabel_italic, s.ylabel_bold = "#c00000", 14, True, True
    s.xlabel_font = "serif"
    spec.y_axis.tick_label_color = "#7f7f7f"
    ax = plotter.render(df, spec).axes[0]
    yl = ax.yaxis.label
    assert to_hex(yl.get_color()) == "#c00000" and yl.get_fontsize() == 14
    assert yl.get_fontstyle() == "italic" and yl.get_fontweight() == "bold"
    assert "serif" in ax.xaxis.label.get_fontfamily()
    assert to_hex(ax.xaxis.label.get_color()) != "#c00000"  # each title on its own
    tick = ax.yaxis.get_ticklabels()[0]
    assert to_hex(tick.get_color()) == "#7f7f7f"
    assert tick.get_fontsize() != 14  # tick labels keep their own size
    s.ylabel_xy = [0.05, 0.5]  # a dragged title keeps its format
    ax = plotter.render(df, spec).axes[0]
    moved = [t for t in ax.texts if t.get_gid() == "axis_title_y"][0]
    assert to_hex(moved.get_color()) == "#c00000"


def test_text_box_font_italic_and_alignment():
    import pandas as pd

    from graphsuite import plotter
    from graphsuite.chart_spec import Annotation, ChartSpec
    df = pd.DataFrame({"t": [1, 2, 3], "y": [5.0, 6, 7]})
    spec = ChartSpec(chart_family="Line", variant="Line", x="t", y=["y"])
    spec.annotations.append(Annotation(kind="text", x=0.2, y=0.8, coords="figure", text="Note",
                                       box_width=120, italic=True, font="serif", align="center"))
    ax = plotter.render(df, spec).axes[0]
    t = [t for t in ax.texts if t.get_gid() == "annotation:0"][0]
    assert t.get_fontstyle() == "italic" and "serif" in t.get_fontfamily()
    assert t.get_horizontalalignment() == "center"


def test_axis_line_color_and_width():
    import pandas as pd
    from matplotlib.colors import to_hex

    from graphsuite import plotter
    from graphsuite.chart_spec import ChartSpec
    df = pd.DataFrame({"t": [1, 2, 3], "y": [5.0, 6, 7]})
    spec = ChartSpec(chart_family="Line", variant="Line", x="t", y=["y"])
    spec.style.background = spec.style.plot_background = "#000000"
    spec.x_axis.line_color = "#ffffff"
    spec.x_axis.line_width = 2.0
    ax = plotter.render(df, spec).axes[0]
    assert to_hex(ax.spines["bottom"].get_edgecolor()) == "#ffffff"
    assert ax.spines["bottom"].get_linewidth() == 2.0
    tick = ax.xaxis.get_major_ticks()[0]
    assert to_hex(tick.tick1line.get_color()) == "#ffffff"
    assert to_hex(ax.spines["left"].get_edgecolor()) != "#ffffff"  # each axis on its own


def test_invert_colors_makes_a_black_chart_with_white_text():
    import pandas as pd
    from matplotlib.colors import to_hex

    from graphsuite import plotter
    from graphsuite.chart_spec import Annotation, ChartSpec
    df = pd.DataFrame({"t": [1, 2, 3], "y": [5.0, 6, 7]})
    spec = ChartSpec(chart_family="Line", variant="Line", x="t", y=["y"])
    spec.style.title = "Growth"
    spec.annotations.append(Annotation(kind="text", x=0.2, y=0.8, coords="figure", text="Note", box=True))
    spec.style.inverted = True
    fig = plotter.render(df, spec)
    ax = fig.axes[0]
    assert to_hex(fig.get_facecolor()) == "#000000" and to_hex(ax.get_facecolor()) == "#000000"
    assert to_hex(ax.title.get_color()) == "#ffffff"
    assert to_hex(ax.xaxis.label.get_color()) == "#ffffff"
    assert to_hex(ax.spines["left"].get_edgecolor()) == "#ffffff"
    fig.canvas.draw()  # ticks made at draw time are white too
    assert to_hex(ax.yaxis.get_ticklabels()[0].get_color()) == "#ffffff"
    line = [ln for ln in ax.lines if ln.get_gid() == "series:y"][0]
    assert to_hex(line.get_color()) == plotter.palette_colors(spec.style.palette)[0].lower()  # colours kept
    note = [t for t in ax.texts if t.get_gid() == "annotation:0"][0]
    assert to_hex(note.get_color()) == "#ffffff"
    assert to_hex(note.get_bbox_patch().get_facecolor()) == "#000000"


@pytest.mark.parametrize("family,variant", [("X Y (Scatter)", "Scatter with Smooth Lines"),
                                            ("Line", "Line with Markers"),
                                            ("Bar/Column", "Clustered Column")])
def test_per_series_error_bars_draw_only_where_set(family, variant):
    import pandas as pd

    from graphsuite import plotter
    from graphsuite.chart_spec import ChartSpec
    df = pd.DataFrame({"t": [1, 2, 3], "a": [10.0, 20.0, 30.0], "b": [5.0, 6.0, 7.0],
                       "sd": [1.0, 2.0, 3.0]})
    spec = ChartSpec(chart_family=family, variant=variant, x="t", y=["a", "b"])
    st = spec.series_style("a")
    st.error_kind, st.error_column = "custom", "sd"
    spec.series_style("b").error_kind = "none"
    for style in ("bars", "band", "both"):
        st.error_style = style
        fig = plotter.render(df, spec)
        gids = {a.get_gid() for a in [*fig.axes[0].collections, *fig.axes[0].patches,
                                      *fig.axes[0].lines]}
        assert "errorbars:a" in gids and "errorbars:b" not in gids


def test_callout_tail_joins_box_like_a_chat_bubble():
    import pandas as pd
    from matplotlib.patches import FancyArrowPatch, Polygon

    from graphsuite import plotter
    from graphsuite.chart_spec import Annotation, ChartSpec
    df = pd.DataFrame({"x": [1.0, 2.0, 3.0], "y": [1.0, 3.0, 2.0]})
    spec = ChartSpec(chart_family="X Y (Scatter)", variant="Scatter", x="x", y=["y"])
    for dx, dy in [(20, 50), (-90, 40), (30, -30), (-90, -10)]:
        spec.annotations.append(Annotation(kind="point", x=2.0, y=3.0, series="y",
                                           connector="triangle", dx=dx, dy=dy))
    fig = plotter.render(df, spec)
    ax = fig.axes[0]
    assert not [p for p in ax.patches if isinstance(p, FancyArrowPatch)]
    tails = [p for p in ax.patches if isinstance(p, Polygon) and p.get_gid().startswith("annotation:")]
    assert len(tails) == 4
    for tail in tails:  # the tip ends at the ring, the base sits on (and just inside) the box
        xy = tail.get_xy()
        assert len(xy) >= 5


def _peaks():
    import numpy as np
    import pandas as pd
    x = np.linspace(200, 800, 61)
    return pd.DataFrame({"x": x, "a": 0.2 + np.exp(-((x - 400) / 30) ** 2),
                         "b": 50 + 40 * np.exp(-((x - 600) / 40) ** 2),
                         "w": np.linspace(1, 10, 61)})


def test_two_y_axes_puts_series_on_the_right():
    import numpy as np
    df = _peaks()
    spec = ChartSpec(chart_family="X Y (Scatter)", variant="Two Y Axes", x="x", y=["a", "b"])
    fig = plotter.render(df, spec)
    fig.canvas.draw()
    ax, ax2 = fig.axes[0], plotter.secondary_axes(fig)
    assert ax2 is not None and ax2.get_ylim()[1] > 80 and ax.get_ylim()[1] < 2
    assert ax2.yaxis.label.get_text() == "b" and ax2.yaxis.label.get_gid() == "axis_title_y2"
    assert {ln.get_gid() for ln in ax2.lines} == {"series:b"}
    # Clicking the right-hand line or axis selects them
    px, py = ax2.transData.transform((600, 90))
    assert plotter.hit_test(fig, px, py) == "series:b"
    bb = ax2.yaxis.get_tightbbox(fig._get_renderer())  # noqa: SLF001
    assert plotter.hit_test(fig, bb.x0 + 2, (bb.y0 + bb.y1) / 2) in ("y2_axis", "axis_title_y2")
    # The crosshair reads true values off the right-hand scale
    data = plotter.prepare(df, spec)
    hit = plotter.nearest_point(fig, px, py, data, spec)
    assert hit[0] == "b" and abs(hit[1] - 600) < 1 and abs(hit[2] - 90) < 1
    # Explicit choice instead of the variant's default
    spec2 = ChartSpec(chart_family="Line", variant="Line", x="x", y=["a", "b"], secondary_y=["a"])
    fig = plotter.render(df, spec2)
    assert {ln.get_gid() for ln in plotter.secondary_axes(fig).lines} == {"series:a"}
    assert np.isclose(plotter.series_transform(fig, "b").transform((0, 0)),
                      fig.axes[0].transData.transform((0, 0))).all()


def test_waterfall_offsets_traces_but_reads_true_values():
    df = _peaks()
    spec = ChartSpec(chart_family="X Y (Scatter)", variant="Offset Lines (Waterfall)", x="x",
                     y=["a", "b"])
    spec.style.waterfall_offset = 100.0
    fig = plotter.render(df, spec)
    ax = fig.axes[0]
    assert ax.get_ylim()[1] > 140  # the second trace sits 100 higher
    assert list(ax.get_yticks()) == []
    data = plotter.prepare(df, spec)
    px, py = plotter.series_transform(fig, "b").transform((600, 90))
    hit = plotter.nearest_point(fig, px, py, data, spec)
    assert hit[0] == "b" and abs(hit[2] - 90) < 1  # not 190


@pytest.mark.parametrize("variant", ["Stem (Drop Lines)", "Stem with Markers"])
def test_stem_draws_drop_lines(variant):
    from matplotlib.collections import LineCollection
    df = _peaks()
    spec = ChartSpec(chart_family="X Y (Scatter)", variant=variant, x="x", y=["a", "b"])
    ax = plotter.render(df, spec).axes[0]
    stems = [c for c in ax.collections if isinstance(c, LineCollection)
             and c.get_gid() == "series:a"]
    assert stems and len(stems[0].get_segments()) == 61
    assert len(ax.get_legend().get_lines()) == 2


def test_area_fills_under_each_curve_and_range_between_two():
    from matplotlib.collections import PolyCollection
    df = _peaks()
    for variant, n in (("Area", 2), ("Range Area (Between Two Series)", 1)):
        spec = ChartSpec(chart_family="Line", variant=variant, x="x", y=["a", "b"])
        ax = plotter.render(df, spec).axes[0]
        fills = [c for c in ax.collections if isinstance(c, PolyCollection)]
        assert len(fills) == n, variant


def test_bubble_size_from_z_or_last_series():
    import numpy as np
    df = _peaks()
    spec = ChartSpec(chart_family="X Y (Scatter)", variant="Bubble", x="x", y=["a", "w"])
    ax = plotter.render(df, spec).axes[0]
    sc = [c for c in ax.collections if c.get_gid() == "series:a"]
    sizes = sc[0].get_sizes()
    assert len(sc) == 1 and np.isclose(sizes.max(), spec.style.bubble_size ** 2)
    assert sizes[0] < sizes[-1]  # w grows along x
    assert not [c for c in ax.collections if c.get_gid() == "series:w"]
    spec = ChartSpec(chart_family="X Y (Scatter)", variant="Bubble", x="x", y=["a", "b"], z="w")
    ax = plotter.render(df, spec).axes[0]
    assert {c.get_gid() for c in ax.collections} >= {"series:a", "series:b"}


@pytest.mark.parametrize("variant,xlog,ylog", [("Log-Log", True, True),
                                               ("Semi-Log (Log Y)", False, True),
                                               ("Semi-Log (Log X)", True, False)])
def test_log_variants(variant, xlog, ylog):
    df = _peaks()
    spec = ChartSpec(chart_family="X Y (Scatter)", variant=variant, x="x", y=["a"])
    ax = plotter.render(df, spec).axes[0]
    assert (ax.get_xscale() == "log") == xlog and (ax.get_yscale() == "log") == ylog


def test_ternary_coordinates():
    import numpy as np
    x, y = plotter.ternary_xy([100, 0, 0, 1], [0, 100, 0, 1], [0, 0, 100, 1])
    assert np.allclose(x, [0.5, 0.0, 1.0, 0.5]) and np.allclose(y[:3], [np.sqrt(3) / 2, 0, 0])
    assert np.isclose(y[3], np.sqrt(3) / 6)  # equal parts sit at the centre


def test_panels_share_x_and_click_to_select():
    df = _peaks()
    spec = ChartSpec(chart_family="X Y (Scatter)", variant="Stacked Panels (Shared X)", x="x",
                     y=["a", "b"])
    fig = plotter.render(df, spec)
    fig.canvas.draw()
    top, bottom = fig.axes[0]._pgs_panels
    assert top.get_ylabel() == "a" and bottom.get_ylabel() == "b"
    assert bottom.get_xlabel() == "x" and top.get_shared_x_axes().joined(top, bottom)
    px, py = bottom.transData.transform((600, 90))
    assert plotter.hit_test(fig, px, py) == "series:b"
    hit = plotter.nearest_point(fig, px, py, plotter.prepare(df, spec), spec)
    assert hit[0] == "b" and abs(hit[2] - 90) < 1


def test_energy_diagram_levels_and_connectors():
    import pandas as pd
    df = pd.DataFrame({"State": ["R", "TS", "P"], "E": [0.0, 20.0, -5.0]})
    for variant, n_conn_pts in (("Energy Levels", 2), ("Energy Levels (Curved Connectors)", 40)):
        spec = ChartSpec(chart_family="Energy Diagram", variant=variant, x="State", y=["E"])
        ax = plotter.render(df, spec).axes[0]
        levels = [ln for ln in ax.lines if len(ln.get_xdata()) == 2 and ln.get_ydata()[0] == ln.get_ydata()[1]]
        conns = [ln for ln in ax.lines if len(ln.get_xdata()) == n_conn_pts and ln not in levels]
        assert len(levels) == 3 and len(conns) == 2
        assert [t.get_text() for t in ax.get_xticklabels()] == ["R", "TS", "P"]


def test_parity_and_bland_altman():
    import numpy as np
    import pandas as pd
    ref = np.linspace(1, 10, 20)
    df = pd.DataFrame({"ref": ref, "new": ref + 0.5})
    ax = plotter.render(df, ChartSpec(chart_family="Method Comparison", variant="Parity Plot",
                                      x="ref", y=["new"])).axes[0]
    assert ax.get_xlim() == ax.get_ylim()  # square, equal ranges around y = x
    assert any("R²" in t.get_text() for t in ax.texts)
    ax = plotter.render(df, ChartSpec(chart_family="Method Comparison", variant="Bland-Altman",
                                      x="ref", y=["new"])).axes[0]
    texts = [t.get_text() for t in ax.texts]
    assert "Mean 0.5" in texts and ax.get_ylabel().startswith("Difference")


@pytest.mark.parametrize("variant", ["Radar", "Filled Radar"])
def test_radar_spokes_are_the_x_values(variant):
    import pandas as pd
    df = pd.DataFrame({"p": ["a", "b", "c", "d", "e"], "s1": [1, 2, 3, 4, 5], "s2": [5, 4, 3, 2, 1]})
    ax = plotter.render(df, ChartSpec(chart_family="Polar", variant=variant, x="p",
                                      y=["s1", "s2"])).axes[0]
    assert ax.name == "polar"
    assert [t.get_text() for t in ax.get_xticklabels()] == ["a", "b", "c", "d", "e"]
    outline = [ln for ln in ax.lines if ln.get_gid() == "series:s1" and len(ln.get_xdata()) == 6]
    assert outline  # closed back to the first spoke


def test_3d_charts_follow_the_saved_view_and_z_column():
    import numpy as np
    import pandas as pd
    t = np.linspace(0, 10, 30)
    df = pd.DataFrame({"x": np.cos(t), "y": np.sin(t), "z": t, "w": t * 2})
    spec = ChartSpec(chart_family="3D", variant="3D Scatter", x="x", y=["y"], z="z")
    spec.style.view_elev, spec.style.view_azim = 40.0, 10.0
    ax = plotter.render(df, spec).axes[0]
    assert (ax.elev, ax.azim) == (40.0, 10.0) and ax.get_zlabel() == "z"
    assert ax.get_zlim()[1] >= 10
    # Without a Z column the last series is Z
    spec = ChartSpec(chart_family="3D", variant="3D Line", x="x", y=["y", "w"])
    ax = plotter.render(df, spec).axes[0]
    assert ax.get_zlabel() == "w" and ax.get_zlim()[1] >= 20
    # Surface from one Y column per row (like Heatmap), or from long X, Y, Z data
    wide = pd.DataFrame({"x": [1.0, 2, 3], "10": [1.0, 2, 3], "20": [2.0, 3, 4]})
    ax = plotter.render(wide, ChartSpec(chart_family="3D", variant="3D Surface", x="x",
                                        y=["10", "20"])).axes[0]
    assert ax.get_ylim()[1] >= 20  # numeric series names become Y positions
    long = pd.DataFrame([(a, b, a * b) for a in range(4) for b in range(3)], columns=list("abc"))
    ax = plotter.render(long, ChartSpec(chart_family="3D", variant="3D Wireframe", x="a",
                                        y=["b"], z="c")).axes[0]
    assert ax.get_zlabel() == "c"


def test_inverted_chart_shows_chosen_colours_as_chosen():
    import pandas as pd
    from matplotlib.colors import to_hex

    from graphsuite import plotter
    from graphsuite.chart_spec import ChartSpec, swap_black_and_white
    df = pd.DataFrame({"t": [1, 2, 3], "y": [5.0, 6, 7]})
    spec = ChartSpec(chart_family="Line", variant="Line", x="t", y=["y"])
    spec.style.title = "Growth"
    swap_black_and_white(spec)  # what Chart › Invert Colors does to the settings
    spec.style.inverted = spec.style.inverted_settings = True
    assert spec.style.background == "#000000"  # the setting says what shows
    spec.style.title_color = "#ffffff"
    spec.series_style("y").color = "#000000"
    fig = plotter.render(df, spec)
    ax = fig.axes[0]
    assert to_hex(fig.get_facecolor()) == "#000000"
    assert to_hex(ax.title.get_color()) == "#ffffff"  # white picked -> white shown
    line = [ln for ln in ax.lines if ln.get_gid() == "series:y"][0]
    assert to_hex(line.get_color()) == "#000000"
    assert spec.style.title_color == "#ffffff"  # drawing left the settings alone


def test_callout_box_has_its_own_fill_and_border():
    import pandas as pd
    from matplotlib.colors import to_hex
    from matplotlib.patches import FancyBboxPatch

    from graphsuite import plotter
    from graphsuite.chart_spec import Annotation, ChartSpec
    df = pd.DataFrame({"t": [1, 2, 3], "y": [5.0, 6, 7]})
    spec = ChartSpec(chart_family="X Y (Scatter)", variant="Scatter", x="t", y=["y"])
    spec.annotations.append(Annotation(kind="point", x=2, y=6, series="y", color="#ff0000",
                                       box_fill="#ffff00", box_fill_transparency=50,
                                       box_line="#0000ff", box_line_width=2, box_corners="square"))
    fig = plotter.render(df, spec)
    box = [p for p in fig.axes[0].artists + fig.axes[0].patches
           if isinstance(p, FancyBboxPatch) and p.get_gid() == "annotation:0"][0]
    assert to_hex(box.get_facecolor()) == "#ffff00" and abs(box.get_facecolor()[3] - 0.5) < 1e-6
    assert to_hex(box.get_edgecolor()) == "#0000ff" and box.get_linewidth() == 2
    text = [t for t in fig.axes[0].texts if t.get_gid() == "annotation:0"][0]
    assert to_hex(text.get_color()) == "#ff0000"
    spec.annotations[0].box_line = None  # back to "same colour as text"
    fig = plotter.render(df, spec)
    box = [p for p in fig.findobj(FancyBboxPatch) if p.get_gid() == "annotation:0"][0]
    assert to_hex(box.get_edgecolor()) == "#ff0000"


@pytest.mark.parametrize("style", ["plain", "box", "rounded", "shadow", "shaded", "outline", "dark"])
def test_every_legend_quick_style_draws(style):
    import pandas as pd

    from graphsuite import plotter
    from graphsuite.chart_spec import ChartSpec
    df = pd.DataFrame({"t": [1, 2, 3], "a": [5.0, 6, 7], "b": [3.0, 4, 2]})
    spec = ChartSpec(chart_family="Line", variant="Line", x="t", y=["a", "b"])
    spec.elements.legend_style = style
    fig = plotter.render(df, spec)
    fig.canvas.draw()
    leg = fig.axes[0].get_legend()
    assert leg is not None and leg.get_frame_on() == (style != "plain")


def test_legend_settings_override_the_quick_style():
    import pandas as pd
    from matplotlib.colors import to_hex

    from graphsuite import plotter
    from graphsuite.chart_spec import ChartSpec
    df = pd.DataFrame({"t": [1, 2, 3], "a": [5.0, 6, 7], "b": [3.0, 4, 2]})
    spec = ChartSpec(chart_family="Line", variant="Line", x="t", y=["a", "b"])
    el = spec.elements
    el.legend_style = "dark"
    el.legend_border, el.legend_border_width = "#ff0000", 2.0
    el.legend_fill_transparency = 50
    el.legend_columns, el.legend_reverse, el.legend_bold = 2, True, True
    el.legend_title = "Samples"
    fig = plotter.render(df, spec)
    leg = fig.axes[0].get_legend()
    frame = leg.get_frame()
    assert to_hex(frame.get_edgecolor()) == "#ff0000" and frame.get_linewidth() == 2.0
    assert to_hex(frame.get_facecolor()) == "#262626" and abs(frame.get_facecolor()[3] - 0.5) < 1e-6
    texts = leg.get_texts()
    assert [t.get_text() for t in texts] == ["b", "a"]
    assert to_hex(texts[0].get_color()) == "#ffffff" and texts[0].get_fontweight() == "bold"
    assert leg._ncols == 2 and leg.get_title().get_text() == "Samples"  # noqa: SLF001
    el.legend_title = ""  # no title
    leg = plotter.render(df, spec).axes[0].get_legend()
    assert leg.get_title().get_text() == ""


def test_export_keeps_a_legend_outside_the_plot(tmp_path, monkeypatch):
    import pandas as pd
    from matplotlib.figure import Figure

    from graphsuite import plotter
    from graphsuite.chart_spec import ChartSpec
    seen = {}
    real = Figure.savefig

    def spy(self, *args, **kwargs):
        seen["extra"] = kwargs.get("bbox_extra_artists")
        seen["legend"] = self.axes[0].get_legend()
        return real(self, *args, **kwargs)
    monkeypatch.setattr(Figure, "savefig", spy)
    df = pd.DataFrame({"t": [1, 2, 3], "a": [5.0, 6, 7], "b": [3.0, 4, 2]})
    spec = ChartSpec(chart_family="Line", variant="Line", x="t", y=["a", "b"])
    spec.elements.legend = "right"
    plotter.export(df, spec, tmp_path / "with.png", dpi=60)
    # the tight crop must measure the legend too, or one beside the plot is cut off
    assert seen["legend"] is not None and seen["legend"] in seen["extra"]
