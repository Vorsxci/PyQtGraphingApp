import numpy as np
import pytest

from graphsuite.chart_spec import ChartSpec
import pandas as pd

from graphsuite.transforms import fit_trendline, percent_of_total, prepare, smooth_curve


def test_wide_passthrough_keeps_row_order(wide_df):
    d = prepare(wide_df, ChartSpec(x="month", y=["north", "south"]))
    assert list(d.values.index) == ["Jan", "Feb", "Mar", "Apr"]
    assert list(d.values.columns) == ["north", "south"]
    assert not d.x_is_numeric and d.errors is None


def test_no_x_uses_row_numbers(wide_df):
    d = prepare(wide_df, ChartSpec(x=None, y=["north"]))
    assert list(d.values.index) == [1, 2, 3, 4]
    assert d.x_is_numeric


def test_group_with_mean_and_std(long_df):
    spec = ChartSpec(x="t", y=["v"], group="cond", transforms={"aggregate": "mean"})
    spec.elements.error_bars = "std_dev"
    d = prepare(long_df, spec)
    assert list(d.values.columns) == ["a", "b"]
    assert d.values.loc[0, "a"] == 2.0
    assert d.values.loc[1, "b"] == 21.0
    assert d.errors.loc[0, "b"] == pytest.approx(np.std([10, 12], ddof=1))


@pytest.mark.parametrize("how,expected", [("sum", 4.0), ("count", 2), ("max", 3.0), ("median", 2.0)])
def test_aggregations(long_df, how, expected):
    d = prepare(long_df, ChartSpec(x="t", y=["v"], group="cond", transforms={"aggregate": how}))
    assert d.values.loc[0, "a"] == expected


def test_sem_error_bars(long_df):
    spec = ChartSpec(x="t", y=["v"], group="cond", transforms={"aggregate": "mean"})
    spec.elements.error_bars = "std_error"
    d = prepare(long_df, spec)
    assert d.errors.loc[0, "a"] == pytest.approx(np.std([1, 3], ddof=1) / np.sqrt(2))


def test_categorical_aggregation_keeps_first_seen_order():
    import pandas as pd
    df = pd.DataFrame({"m": ["Mar", "Jan", "Mar", "Jan"], "v": [1.0, 2.0, 3.0, 4.0]})
    d = prepare(df, ChartSpec(x="m", y=["v"], transforms={"aggregate": "mean"}))
    assert list(d.values.index) == ["Mar", "Jan"]


def test_missing_values_dropped_and_counted(wide_df):
    df = wide_df.copy()
    df.loc[1, "north"] = np.nan
    d = prepare(df, ChartSpec(x="month", y=["north"]))
    assert d.dropped_rows == 1 and len(d.values) == 3


def test_sort_x():
    import pandas as pd
    df = pd.DataFrame({"x": [3, 1, 2], "y": [30.0, 10.0, 20.0]})
    d = prepare(df, ChartSpec(x="x", y=["y"], transforms={"sort_x": True}))
    assert list(d.values["y"]) == [10.0, 20.0, 30.0]


def test_percent_of_total(wide_df):
    pct = percent_of_total(wide_df.set_index("month"))
    assert np.allclose(pct.sum(axis=1), 100.0)


def test_custom_error_columns_and_direction():
    df = pd.DataFrame({"t": [1, 2, 3], "S1": [10.0, 20.0, 30.0], "S1 stdev": [1.0, 2.0, 3.0]})
    spec = ChartSpec(x="t", y=["S1"])
    spec.elements.error_bars = "custom"
    spec.series_style("S1").error_column = "S1 stdev"
    d = prepare(df, spec)
    assert list(d.values.columns) == ["S1"]  # error column is not a series
    assert d.errors_plus["S1"].tolist() == [1.0, 2.0, 3.0]
    spec.elements.error_direction = "plus"
    d = prepare(df, spec)
    assert d.errors_minus["S1"].tolist() == [0.0, 0.0, 0.0]


@pytest.mark.parametrize("kind,amount,expected", [("percentage", 10, [1.0, 2.0, 3.0]),
                                                  ("fixed", 2.5, [2.5, 2.5, 2.5])])
def test_percentage_and_fixed_errors(kind, amount, expected):
    df = pd.DataFrame({"t": [1, 2, 3], "y": [10.0, 20.0, 30.0]})
    spec = ChartSpec(x="t", y=["y"])
    spec.elements.error_bars, spec.elements.error_amount = kind, amount
    assert prepare(df, spec).errors_plus["y"].tolist() == pytest.approx(expected)


def test_smooth_curve_passes_through_points():
    x = np.array([0.0, 1.0, 2.0, 3.0])
    y = np.array([0.0, 2.0, 1.0, 3.0])
    xs, ys = smooth_curve(x, y, points_per_segment=10)
    assert len(xs) == 31
    for xi, yi in zip(x, y):
        assert np.min(np.hypot(xs - xi, ys - yi)) < 1e-9


def test_smooth_curve_too_few_points_is_unchanged():
    xs, ys = smooth_curve(np.array([0.0, 1.0]), np.array([1.0, 2.0]))
    assert xs.tolist() == [0.0, 1.0]


@pytest.mark.parametrize("kind", ["linear", "exponential", "logarithmic", "polynomial", "power"])
def test_trendlines_fit_exact_data(kind):
    x = np.linspace(1, 10, 12)
    y = {"linear": 2 * x + 1, "exponential": 3 * np.exp(0.2 * x),
         "logarithmic": 4 * np.log(x) + 2, "polynomial": x ** 2 - 3 * x + 2,
         "power": 2 * x ** 1.5}[kind]
    tl = fit_trendline(x, y, kind)
    assert tl is not None and tl.r2 == pytest.approx(1.0)


def test_trendline_rules_and_moving_average():
    x = np.arange(6, dtype=float)
    assert fit_trendline(x, x - 3, "exponential") is None  # needs y > 0
    tl = fit_trendline(x, np.array([1, 3, 5, 7, 9, 11.0]), "moving_average", period=2)
    assert tl.y.tolist() == [2, 4, 6, 8, 10]
    assert fit_trendline(x, x, "none") is None


def test_smooth_curve_never_loops_back_on_uneven_x():
    # Lucas's time points: a long gap at the end used to bend the curve backwards
    x = np.array([10, 60, 120, 180, 240, 1440.0])
    y = np.array([17.15, 49.92, 67.30, 71.01, 40.27, 127.9])
    xs, ys = smooth_curve(x, y)
    assert (np.diff(xs) > 0).all()
    for xi, yi in zip(x, y):
        assert np.isclose(ys[np.argmin(abs(xs - xi))], yi)
    # Excel-like: a gentle overshoot at the peak, no wild swings
    between = ys[(xs > 120) & (xs < 240)]
    assert 71 < between.max() < 76 and between.min() > 39


def test_smooth_curve_back_and_forth_x_has_no_loops():
    x = np.array([0, 1, 2, 1.5, 3.0])
    y = np.array([0, 1, 0, 2, 1.0])
    xs, ys = smooth_curve(x, y)
    assert np.isfinite(xs).all() and xs.min() >= -0.2 and xs.max() <= 3.2


def test_each_series_has_its_own_error_bars():
    df = pd.DataFrame({"t": [1, 2, 3], "S1": [10.0, 20.0, 30.0], "S2": [5.0, 5.0, 5.0],
                       "S3": [1.0, 1.0, 1.0], "S1 stdev": [1.0, 2.0, 3.0]})
    spec = ChartSpec(x="t", y=["S1", "S2", "S3"])
    spec.elements.error_bars, spec.elements.error_amount = "fixed", 0.5  # chart default
    s1 = spec.series_style("S1")
    s1.error_kind, s1.error_column = "custom", "S1 stdev"
    s2 = spec.series_style("S2")
    s2.error_kind, s2.error_amount, s2.error_direction = "percentage", 20, "minus"
    d = prepare(df, spec)
    assert d.errors_plus["S1"].tolist() == [1.0, 2.0, 3.0]
    assert d.errors_minus["S2"].tolist() == pytest.approx([1.0, 1.0, 1.0])
    assert d.errors_plus["S2"].fillna(0).tolist() == [0.0, 0.0, 0.0]
    assert d.errors_plus["S3"].tolist() == pytest.approx([0.5, 0.5, 0.5])  # follows chart
    assert spec.validate(df) == []


def test_series_errors_without_chart_errors_and_series_opt_out():
    df = pd.DataFrame({"t": [1, 2, 3], "a": [10.0, 20.0, 30.0], "b": [1.0, 2.0, 3.0]})
    spec = ChartSpec(x="t", y=["a", "b"])  # chart has no error bars
    st = spec.series_style("a")
    st.error_kind, st.error_amount = "fixed", 2.0
    d = prepare(df, spec)
    assert d.errors_plus["a"].tolist() == [2.0, 2.0, 2.0]
    assert d.errors_plus["b"].isna().all()
    spec.elements.error_bars = "fixed"
    spec.elements.error_amount = 1.0
    st.error_kind = "none"
    d = prepare(df, spec)
    assert d.errors_plus["a"].isna().all()
    assert d.errors_plus["b"].tolist() == [1.0, 1.0, 1.0]
    st.error_kind = "bogus"
    assert any("bogus" in p for p in spec.validate(df))
