import numpy as np
import pytest

from graphsuite.chart_spec import ChartSpec
from graphsuite.transforms import percent_of_total, prepare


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
    spec = ChartSpec(x="t", y=["v"], group="cond",
                     transforms={"aggregate": "mean", "error_bars": "std"})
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
    spec = ChartSpec(x="t", y=["v"], group="cond", transforms={"aggregate": "mean", "error_bars": "sem"})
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
