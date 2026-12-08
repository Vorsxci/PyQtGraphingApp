import pandas as pd
import pytest

from graphsuite.data_loader import DatasetRegistry, load_csv, numeric_columns, summarize


def test_load_comma_csv_strips_bom_and_whitespace(tmp_path):
    p = tmp_path / "a.csv"
    p.write_text("﻿ x , y\n1,2\n3,4\n", encoding="utf-8")
    df = load_csv(p)
    assert list(df.columns) == ["x", "y"]
    assert df["y"].tolist() == [2, 4]


@pytest.mark.parametrize("sep", [";", "\t"])
def test_load_sniffs_delimiter(tmp_path, sep):
    p = tmp_path / "b.csv"
    p.write_text(f"a{sep}b\n1{sep}2\n5{sep}6\n")
    assert list(load_csv(p).columns) == ["a", "b"]


def test_numeric_columns_and_summary(wide_df):
    assert numeric_columns(wide_df) == ["north", "south"]
    assert summarize(wide_df).startswith("4 rows × 3 cols (2 numeric)")
    df = wide_df.copy()
    df.loc[0, "north"] = None
    assert "1 missing" in summarize(df)


def test_registry_keys_reload_and_recent(tmp_path):
    p1 = tmp_path / "data.csv"
    p1.write_text("x,y\n1,2\n")
    sub = tmp_path / "other"
    sub.mkdir()
    p2 = sub / "data.csv"
    p2.write_text("x,y\n1,2\n")

    store = tmp_path / "recent.json"
    reg = DatasetRegistry(recent_store=store)
    a = reg.load(p1)
    b = reg.load(p2)
    assert (a.key, b.key) == ("data", "data (2)")

    # Loading the same path again replaces data instead of adding a dataset.
    p1.write_text("x,y\n1,2\n3,4\n")
    again = reg.load(p1)
    assert again.key == "data" and len(reg) == 2 and len(reg.get("data")) == 2

    p1.write_text("x,y\n1,2\n3,4\n5,6\n")
    assert len(reg.reload("data").df) == 3

    assert reg.recent_files[0] == str(p1.resolve())
    assert DatasetRegistry(recent_store=store).recent_files == reg.recent_files


def test_example_files_load():
    from conftest import EXAMPLES
    for p in EXAMPLES.glob("*.csv"):
        assert isinstance(load_csv(p), pd.DataFrame)


def test_guess_error_and_x_columns():
    from graphsuite.data_loader import guess_error_column, guess_x_column, is_error_column
    cols = ["S1", "S2", "S3", "Time", "S1 stdev", "S2_sd", "sem S3"]
    assert guess_error_column(cols, "S1") == "S1 stdev"
    assert guess_error_column(cols, "S2") == "S2_sd"
    assert guess_error_column(cols, "S3") == "sem S3"
    assert guess_error_column(cols, "Time") is None
    assert is_error_column(cols, "S1 stdev") and not is_error_column(cols, "S1")
    assert guess_x_column(pd.DataFrame(columns=cols)) == "Time"
    assert guess_x_column(pd.DataFrame(columns=["a", "b"])) == "a"
