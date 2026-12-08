import sys

import pytest
from matplotlib.figure import Figure

from graphsuite import plotter
from graphsuite.chart_spec import CHART_FAMILIES, ChartSpec


@pytest.mark.parametrize("family,variant",
                         [(f, v) for f in ("Line", "Bar/Column") for v in CHART_FAMILIES[f]])
def test_every_variant_renders(wide_df, family, variant):
    spec = ChartSpec(chart_family=family, variant=variant, x="month", y=["north", "south"])
    fig = plotter.render(wide_df, spec)
    assert isinstance(fig, Figure)
    ax = fig.axes[0]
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
    spec = ChartSpec(x="t", y=["v"], group="cond",
                     transforms={"aggregate": "mean", "error_bars": "std"})
    ax = plotter.render(long_df, spec).axes[0]
    assert len(ax.lines) == 2 and len(ax.collections) == 2  # two lines, two bands


def test_style_applies_title_and_labels(wide_df):
    spec = ChartSpec(x="month", y=["north"])
    spec.style.title, spec.style.ylabel = "Sales", "Units"
    ax = plotter.render(wide_df, spec).axes[0]
    assert ax.get_title(loc="left") == "Sales" and ax.get_ylabel() == "Units"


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
