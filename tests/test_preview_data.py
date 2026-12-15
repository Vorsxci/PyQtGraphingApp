import numpy as np
import pandas as pd

from graphsuite import plotter
from graphsuite.chart_spec import ChartSpec
from graphsuite.preview_data import fingerprint, reduce


def _spectra(n=5000, k=40):
    x = np.linspace(0, 100, n)
    cols = {"x": x}
    for i in range(k):
        y = np.zeros(n)
        y[(1234 + i) % n] = 1000.0  # a one-point spike must survive
        cols[f"s{i}"] = y
    return pd.DataFrame(cols)


def test_lines_keep_peaks_and_cap_series():
    df = _spectra()
    spec = ChartSpec(chart_family="X Y (Scatter)", variant="Scatter with Straight Lines",
                     x="x", y=[f"s{i}" for i in range(40)])
    r = reduce(df, spec)
    assert r.spec.y == [f"s{i}" for i in range(8)]
    assert len(r.df) < 1000
    for i in range(8):
        assert r.df[f"s{i}"].max() == 1000.0
    assert r.df["x"].is_monotonic_increasing
    assert "8 of 40 series" in r.note and "of 5,000 points" in r.note
    plotter.render_png(r.df, r.spec, 120, 80)


def test_small_data_untouched():
    df = pd.DataFrame({"x": [1, 2, 3], "y": [4.0, 5.0, 6.0]})
    spec = ChartSpec(x="x", y=["y"])
    r = reduce(df, spec)
    assert r.df is df and r.note == ""


def test_row_number_x_keeps_real_positions():
    df = pd.DataFrame({"y": np.arange(3000, dtype=float)})
    spec = ChartSpec(chart_family="X Y (Scatter)", variant="Scatter", y=["y"])
    r = reduce(df, spec)
    assert r.df["Row"].iloc[-1] == 3000
    plotter.render_png(r.df, r.spec, 120, 80)


def test_heatmap_keeps_evenly_spaced_rows():
    df = _spectra(k=200)
    spec = ChartSpec(chart_family="Heatmap", variant="Heatmap", x="x",
                     y=[f"s{i}" for i in range(200)])
    r = reduce(df, spec)
    assert len(r.spec.y) == 64 and r.spec.y[0] == "s0" and r.spec.y[-1] == "s199"
    assert len(r.df) <= 400
    plotter.render_png(r.df, r.spec, 120, 80)


def test_bars_keep_few_categories():
    df = _spectra(n=1000, k=3)
    spec = ChartSpec(chart_family="Bar/Column", variant="Clustered Column", x="x",
                     y=["s0", "s1", "s2"])
    assert len(reduce(df, spec).df) <= 24


def test_fingerprint_follows_data_and_settings_not_type():
    df = _spectra(n=100, k=2)
    a = ChartSpec(x="x", y=["s0"])
    b = a.copy()
    b.chart_family, b.variant = "Bar/Column", "Clustered Column"
    assert fingerprint(df, a) == fingerprint(df, b)
    c = a.copy()
    c.style.line_width = 3
    assert fingerprint(df, a) != fingerprint(df, c)
    df2 = df.copy()
    df2.iloc[5, 1] = 7.0
    assert fingerprint(df, a) != fingerprint(df2, a)
