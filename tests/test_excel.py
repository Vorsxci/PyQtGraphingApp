"""Excel workbooks open like CSV files, one sheet at a time, read-only."""

import datetime as dt

import openpyxl
import pytest

from graphsuite import excel_reader
from graphsuite.data_loader import DatasetRegistry, detect_region


def make_workbook(path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Results"
    ws.append(["Sample", "Date", "Time", "S1", "S1 stdev"])
    for i in range(5):
        ws.append([f"s{i}", dt.date(2026, 1, i + 1), i, i * 1.5, 0.1 + i / 3])
    ws["F1"] = "=SUM(D2:D6)"  # formula without a saved result: read as empty
    inst = wb.create_sheet("Plate reader")
    inst.append(["Instrument", "Reader X; v2"])
    inst.append(["Run date", dt.datetime(2026, 1, 2, 3, 4)])
    inst.append([])
    inst.append(["Time", "A1", "A2"])
    for i in range(4):
        inst.append([dt.time(0, i * 5), i, i * 2])
    wb.create_sheet("Empty")
    wb.save(path)
    return path


def test_sheets_become_csv_lines(tmp_path):
    p = make_workbook(tmp_path / "book.xlsx")
    book = excel_reader.read_workbook(p)
    assert list(book) == ["Results", "Plate reader", "Empty"]
    assert excel_reader.data_sheets(book) == ["Results", "Plate reader"]
    assert book["Results"][1] == '"s0","2026-01-01","0","0","0.1"'
    assert book["Plate reader"][0] == '"Instrument","Reader X; v2",'  # padded to 3 columns


def test_load_first_sheet_and_named_sheet(tmp_path):
    p = make_workbook(tmp_path / "book.xlsx")
    before = p.read_bytes()
    reg = DatasetRegistry()
    ds = reg.load(p)
    assert ds.key == "book [Results]" and ds.part == "sheet:Results" and ds.region is None
    assert list(ds.df.columns) == ["Sample", "Date", "Time", "S1", "S1 stdev"]
    assert ds.df["S1"].tolist() == [0, 1.5, 3, 4.5, 6]
    assert ds.df["S1 stdev"].iloc[1] == pytest.approx(0.1 + 1 / 3, abs=1e-12)

    assert detect_region(p, "Plate reader") is not None
    inst = reg.load(p, sheet="Plate reader")
    assert inst.key == "book [Plate reader]" and inst.region.header_row == 3
    assert list(inst.df.columns) == ["Time (min)", "A1", "A2"]
    assert inst.df["Time (min)"].tolist() == [0, 5, 10, 15]

    # reopening a sheet replaces its table instead of adding another
    assert reg.load(p, sheet="Plate reader") is inst and len(reg) == 2
    with pytest.raises(KeyError):
        reg.load(p, sheet="Nope")
    assert p.read_bytes() == before  # the workbook is never written


def test_reload_follows_added_rows(tmp_path):
    p = make_workbook(tmp_path / "book.xlsx")
    reg = DatasetRegistry()
    inst = reg.load(p, sheet="Plate reader")
    wb = openpyxl.load_workbook(p)
    wb["Plate reader"].append([dt.time(0, 20), 4, 8])
    wb.save(p)
    assert len(reg.reload(inst.key).df) == 5


def test_single_sheet_keeps_plain_name(tmp_path):
    p = tmp_path / "one.xlsx"
    wb = openpyxl.Workbook()
    wb.active.append(["x", "y"])
    wb.active.append([1, 2])
    wb.active.append([3, 4])
    wb.save(p)
    ds = DatasetRegistry().load(p)
    assert ds.key == "one" and ds.df["y"].tolist() == [2, 4]


@pytest.fixture
def window(tmp_path_factory):
    pytest.importorskip("PyQt6.QtWidgets")
    from PyQt6.QtCore import QSettings
    from PyQt6.QtWidgets import QApplication

    QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope,
                      str(tmp_path_factory.mktemp("settings")))
    app = QApplication.instance() or QApplication([])  # noqa: F841 - keep it alive
    from graphsuite.main_window import MainWindow

    w = MainWindow()
    yield w
    w.close()
    del app


def test_window_asks_for_sheet(window, tmp_path):
    from graphsuite.import_dialog import ImportDialog

    p = make_workbook(tmp_path / "book.xlsx")
    dialogs = []

    def chooser(path, parent):
        dlg = ImportDialog(path, parent)
        dialogs.append(dlg)
        assert dlg.sheets == ["Results", "Plate reader"]
        assert dlg.region().header_row == 0  # the first sheet's table
        dlg.sheet_combo.setCurrentText("Plate reader")
        assert dlg.region().header_row == 3
        assert dlg.preview_model.frame().shape == (4, 3)
        return dlg.sheet(), dlg.region()

    window.sheet_chooser = chooser
    window.load_path(p)
    assert len(dialogs) == 1
    assert window.dataset_combo.currentText() == "book [Plate reader]"
    assert window.current_spec().x == "Time (min)"

    # the sheet survives a project round trip and Reload
    proj = tmp_path / "p.pgs"
    window._write_project(proj)
    window.open_project(proj)
    ds = window.registry.datasets["book [Plate reader]"]
    assert ds.part == "sheet:Plate reader"
    assert window.registry.reload(ds.key).df.shape == (4, 3)

    window.sheet_chooser = lambda path, parent: None  # cancel loads nothing
    n = len(window.registry)
    window.load_path(p, ask=True)
    assert len(window.registry) == n
