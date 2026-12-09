import numpy as np
import pandas as pd
import pytest

from graphsuite import distributions as dist
from graphsuite import plotter
from graphsuite.chart_spec import CHART_FAMILIES, ChartSpec


def _df():
    rng = np.random.default_rng(3)
    return pd.DataFrame({"A": rng.normal(5, 1, 60), "B": rng.normal(8, 2, 60)})


def test_box_stats_tukey():
    v = np.array([1, 2, 3, 4, 5, 6, 7, 8, 9, 100.0])
    st = dist.box_stats(v)
    assert st.median == 5.5 and st.q1 == pytest.approx(3.25) and st.q3 == pytest.approx(7.75)
    assert st.whisker_hi == 9 and st.whisker_lo == 1
    assert st.outliers.tolist() == [100.0]


def test_kde_integrates_to_one():
    v = np.random.default_rng(0).normal(0, 1, 200)
    grid = dist.kde_grid(v, 400)
    area = np.trapezoid(dist.kde(v, grid), grid) if hasattr(np, "trapezoid") else np.trapz(dist.kde(v, grid), grid)
    assert area == pytest.approx(1.0, abs=0.01)


def test_groups_from_columns_or_group_column():
    df = _df()
    assert list(dist.distribution_groups(df, ["A", "B"], None)) == ["A", "B"]
    long = df.melt(var_name="T", value_name="y")
    g = dist.distribution_groups(long, ["y"], "T")
    assert list(g) == ["A", "B"] and len(g["A"]) == 60


@pytest.mark.parametrize("variant", CHART_FAMILIES["Statistical"])
def test_each_distribution_chart_draws_every_group(variant):
    df = _df()
    spec = ChartSpec(chart_family="Statistical", variant=variant, x=None, y=["A", "B"])
    fig = plotter.render(df, spec)
    ax = fig.axes[0]
    gids = {a.get_gid() for a in [*ax.patches, *ax.lines, *ax.collections]}
    assert {"series:A", "series:B"} <= gids
    if variant.startswith("Histogram"):
        assert ax.get_ylabel() == "Count" and ax.get_legend() is not None
    else:
        assert [t.get_text() for t in ax.get_xticklabels()] == ["A", "B"]
    fig.canvas.draw()


def test_histogram_bins_and_box_points():
    df = _df()
    spec = ChartSpec(chart_family="Statistical", variant="Histogram", x=None, y=["A"])
    spec.style.hist_bins = 7
    ax = plotter.render(df, spec).axes[0]
    assert len(ax.patches) == 7
    spec = ChartSpec(chart_family="Statistical", variant="Box and Whisker", x=None, y=["A"])
    spec.style.dist_points = True
    ax = plotter.render(df, spec).axes[0]
    dots = [ln for ln in ax.lines if ln.get_marker() == "o" and len(ln.get_xdata()) == 60]
    assert dots
    # The crosshair has nothing to read on a distribution chart
    assert plotter.nearest_point(ax.figure, 10, 10, plotter.distribution_data(df, spec), spec) is None
