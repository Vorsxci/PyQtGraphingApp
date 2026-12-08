"""The Data sheet: editing, paste, functions, undo and how graphs follow."""

import pytest

pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtCore import QSettings, Qt  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from conftest import EXAMPLES  # noqa: E402
from graphsuite.data_functions import ColumnFunction  # noqa: E402


@pytest.fixture(scope="module")
def qapp(tmp_path_factory):
    QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope,
                      str(tmp_path_factory.mktemp("settings")))
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(qapp):
    from graphsuite.main_window import MainWindow

    w = MainWindow()
    w.load_path(EXAMPLES / "replicate_timecourse.csv")
    w.sheets.setCurrentIndex(w.DATA_SHEET)
    yield w
    w.close()


def _df(w):
    return w.registry.get("replicate_timecourse")


def test_edit_cells_and_undo(window):
    w, tab = window, window.data_tab
    m = tab.model
    assert m.setData(m.index(0, 1), "30")
    assert _df(w).iat[0, 1] == 30
    assert not m.setData(m.index(0, 1), "abc")  # numbers only in a numeric column
    assert m.setData(m.index(1, 1), "")  # blank -> missing
    assert _df(w)["S1"].isna().sum() == 1
    assert w.act_undo.isEnabled()
    w.undo()
    w.undo()
    assert _df(w).iat[0, 1] == 21.4 and _df(w)["S1"].notna().all()
    w.redo()
    assert _df(w).iat[0, 1] == 30
    # The graph redraws from the edited data.
    w.sheets.setCurrentIndex(w.GRAPH_SHEET)
    assert w.last_data.values["S1"].iloc[0] == 30


def test_rows_columns_and_rename_follow_graphs(window):
    w, tab = window, window.data_tab
    n = len(_df(w))
    tab.insert_rows(0, 2)
    assert len(_df(w)) == n + 2 and _df(w).iloc[:2].isna().all().all()
    tab.delete_rows([0, 1])
    assert len(_df(w)) == n
    tab.insert_column(1, "Blank")
    assert list(_df(w).columns)[1] == "Blank"
    tab.delete_columns([1])
    assert "Blank" not in _df(w).columns

    w.new_graph()
    tab.rename_column(1, "Rep 1")
    for doc in w.graphs:
        w.graph_bar.setCurrentIndex(w.graphs.index(doc))
        assert "Rep 1" in w.spec.y and "S1" not in w.spec.y
    assert w.render_label.text().startswith("Rendered")


def test_add_function_is_live_and_links_error_bars(window):
    w, tab = window, window.data_tab
    tab.add_function(at=3, functions=[ColumnFunction("Mean", "Average", ["S1", "S2", "S3"]),
                                      ColumnFunction("Mean stdev", "Standard deviation",
                                                     ["S1", "S2", "S3"])])
    df = _df(w)
    assert list(df.columns)[4:6] == ["Mean", "Mean stdev"]
    assert df["Mean"].iloc[0] == pytest.approx((21.4 + 15.2 + 18.1) / 3)
    col = list(df.columns).index("Mean")
    assert tab.model.is_function(col)
    assert not tab.model.flags(tab.model.index(0, col)) & Qt.ItemFlag.ItemIsEditable
    assert "ƒ" in tab.model.headerData(col, Qt.Orientation.Horizontal)
    assert w.spec.series["Mean"].error_column == "Mean stdev"

    tab.model.setData(tab.model.index(0, 1), "0")
    assert _df(w)["Mean"].iloc[0] == pytest.approx((15.2 + 18.1) / 3)

    tab.edit_function(col, ColumnFunction("Middle", "Median", ["S1", "S2", "S3"]))
    assert "Middle" in _df(w).columns and tab.function_for(col).func == "Median"
    tab.convert_to_values(col)
    assert not tab.model.is_function(col) and _df(w)["Middle"].notna().all()


def test_paste_and_copy_like_excel(window):
    w, tab = window, window.data_tab
    tab.table.setCurrentIndex(tab.model.index(5, 1))
    tab.paste("1\t2\n3\t4\n5\tx")
    df = _df(w)
    assert len(df) == 8  # grew by two rows
    assert df.iat[6, 1] == 3 and df.iat[7, 2] == "x"  # text pasted into numbers becomes text
    tab.table.selectAll()
    assert tab.copy_selection().splitlines()[0].split("\t")[:2] == ["10", "21.4"]
    tab.table.clearSelection()


def test_new_table_and_project_keeps_functions(window, tmp_path):
    from graphsuite.main_window import MainWindow

    w, tab = window, window.data_tab
    tab.add_function(functions=[ColumnFunction("Mean", "Average", ["S1", "S2"])])
    key = tab.new_table()
    assert key == "Table 1" and w.dataset_combo.findText(key) >= 0
    assert w._write_project(tmp_path / "p.pgs")
    w2 = MainWindow()
    try:
        w2.open_project(tmp_path / "p.pgs")
        ds = w2.registry.datasets["replicate_timecourse"]
        assert [f.name for f in ds.functions] == ["Mean"]
        ds.df.iat[0, 1] = 0.0
        w2.data_tab.refresh("replicate_timecourse")
        w2.data_tab.model.setData(w2.data_tab.model.index(0, 2), "10")
        assert ds.df["Mean"].iloc[0] == pytest.approx(5.0)
    finally:
        w2.close()


def test_function_over_a_cell_range(window, qapp):
    from graphsuite.data_view import FunctionDialog

    w, tab = window, window.data_tab
    df = _df(w)
    cols = tab.numeric_columns()
    # Select B2:D3 in the table, as a user dragging across cells would.
    from PyQt6.QtCore import QItemSelection, QItemSelectionModel
    sel = QItemSelection(tab.model.index(1, 1), tab.model.index(2, 3))
    tab.table.selectionModel().select(sel, QItemSelectionModel.SelectionFlag.ClearAndSelect)
    assert tab.selection_range() == "B2:D3"

    dlg = FunctionDialog(cols, list(map(str, df.columns)), n_rows=len(df),
                         selection_range=tab.selection_range())
    dlg.use_range.setChecked(True)
    assert dlg.picked() == ["S1", "S2", "S3"]
    dlg.with_sd.setChecked(False)
    f = dlg.results()[0]
    assert f.rows == [1, 2] and f.mode == "row"
    tab.add_function(functions=[f])
    mean = _df(w)[f.name]
    assert mean.isna().tolist() == [True, False, False, True, True, True]
    assert mean.iloc[1] == pytest.approx((74.8 + 39 + 36.2) / 3)

    dlg.range_edit.setText("B2:C3")
    dlg.range_result.setCurrentIndex(1)  # one value for the whole range
    dlg.name.setText("Total mean")
    dlg._name_edited = True
    t = dlg.results()[0]
    tab.add_function(functions=[t])
    total = _df(w)["Total mean"]
    assert total.iloc[1] == pytest.approx((74.8 + 39 + 47.1 + 86.5) / 4) and total.notna().sum() == 1

    dlg.range_edit.setText("Z1:Z2")
    assert dlg.picked() == [] and not dlg.ok.isEnabled() and "past the last column" in dlg.range_info.text()


def test_insert_column_without_a_cell_goes_after_the_last_column(window):
    tab = window.data_tab
    n = _df(window).shape[1]
    last = max(0, n - 1)
    tab.insert_column(last + 1, "New")  # what "Insert Column Right" does off the cells
    assert list(_df(window).columns)[-1] == "New"
