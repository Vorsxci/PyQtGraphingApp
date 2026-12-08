"""Finding the data table inside instrument "CSV" exports."""

import pytest

from conftest import EXAMPLES
from graphsuite.data_loader import DatasetRegistry, detect_region, load_table
from graphsuite.table_finder import (
    TableRegion,
    extend_region,
    find_tables,
    read_lines,
    read_region,
)

PLATE = EXAMPLES / "plate_reader_export.csv"


def test_plate_reader_export_skips_metadata():
    df, region = load_table(PLATE)
    assert region.header_row == 14 and region.first_row == 15 and region.last_row == 18
    assert list(df.columns) == ["Time (min)", "T° 600", "A1", "A2", "A3"]
    assert df["Time (min)"].tolist() == [0, 10, 20, 30]  # h:mm:ss -> minutes
    assert df["A1"].tolist() == pytest.approx([0.091, 0.102, 0.131, 0.180])
    assert df["A2"].isna().sum() == 1  # OVRFLW is a gap, not text


def test_plain_csvs_are_untouched():
    for name in ("monthly_sales.csv", "long_format_experiment.csv", "replicate_timecourse.csv"):
        assert detect_region(EXAMPLES / name) is None
        df, region = load_table(EXAMPLES / name)
        assert region is None and len(df) > 3


def test_semicolon_file_with_decimal_commas(tmp_path):
    p = tmp_path / "nano.csv"
    p.write_text("Instrument;NanoDrop\nSample date;2026-12-08\n\n"
                 "Wavelength;Abs 1;Abs 2\n230;0,512;0,498\n260;1,204;1,190\n280;0,640;0,611\n")
    df, region = load_table(p)
    assert region.sep == ";" and list(df.columns) == ["Wavelength", "Abs 1", "Abs 2"]
    assert df["Abs 1"].tolist() == pytest.approx([0.512, 1.204, 0.640])


def test_two_tables_are_both_found_largest_first(tmp_path):
    p = tmp_path / "two.csv"
    p.write_text("Run,7\n\nWell,OD\nA1,0.1\nA2,0.2\n\nNotes\n\n"
                 "Time,S1,S2\n0,1,2\n1,2,3\n2,3,4\n3,4,5\n")
    tables = find_tables(read_lines(p))
    assert len(tables) == 2
    assert tables[0].header_row == 8 and tables[0].n_rows == 4
    assert tables[1].header_row == 2 and tables[1].n_rows == 2


def test_table_without_header_gets_generic_names(tmp_path):
    p = tmp_path / "nohead.csv"
    p.write_text("Exported by Reader 3000\nUser: LM\n0,1.5,2.5\n1,1.6,2.7\n2,1.8,2.9\n")
    df, region = load_table(p)
    assert region.header_row is None
    assert list(df.columns) == ["Column 1", "Column 2", "Column 3"]


def test_extend_region_and_reload_follow_new_rows(tmp_path):
    p = tmp_path / "grow.csv"
    p.write_text("Instrument,X\nDate,today\n\nt,a\n0,1\n1,2\n")
    reg = DatasetRegistry()
    ds = reg.load(p)
    assert len(ds.df) == 2 and ds.region.header_row == 3
    p.write_text("Instrument,X\nDate,today\n\nt,a\n0,1\n1,2\n2,3\n3,4\n")
    reg.reload(ds.key)
    assert ds.df["a"].tolist() == [1, 2, 3, 4]


def test_hand_picked_region(tmp_path):
    p = tmp_path / "pick.csv"
    p.write_text("Instrument,X\nDate,today\n\nt,a\n0,1\n1,2\n")
    lines = read_lines(p)
    region = extend_region(lines, None, 4)  # skip the header: generic names
    assert (region.first_row, region.last_row) == (4, 5)
    df = read_region(lines, region)
    assert list(df.columns) == ["Column 1", "Column 2"]
    assert TableRegion.from_dict(region.to_dict()) == region
