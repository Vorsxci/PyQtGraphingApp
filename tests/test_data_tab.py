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
    tab.add_function(functions=[ColumnFunction("Mean", "Average", ["S1", "S2"])])  # one per row
    tab.add_function(functions=[ColumnFunction("S1", "Max", ["S1"], [0, 5], "total", 6)])  # one cell
    key = tab.new_table()
    assert key == "Table 1" and w.dataset_combo.findText(key) >= 0
    assert w._write_project(tmp_path / "p.pgs")
    w2 = MainWindow()
    try:
        w2.open_project(tmp_path / "p.pgs")
        ds = w2.registry.datasets["replicate_timecourse"]
        assert [(f.name, f.mode) for f in ds.functions] == [("Mean", "row"), ("S1", "total")]
        assert ds.functions[1].cell == 6 and len(ds.df) == 7
        ds.df.iat[0, 1] = 0.0
        w2.data_tab.refresh("replicate_timecourse")
        w2.data_tab.model.setData(w2.data_tab.model.index(0, 2), "10")
        assert ds.df["Mean"].iloc[0] == pytest.approx(5.0)
    finally:
        w2.close()


def test_insert_column_without_a_cell_goes_after_the_last_column(window):
    tab = window.data_tab
    n = _df(window).shape[1]
    last = max(0, n - 1)
    tab.insert_column(last + 1, "New")  # what "Insert Column Right" does off the cells
    assert list(_df(window).columns)[-1] == "New"


def _select(tab, r1, c1, r2, c2):
    from PyQt6.QtCore import QItemSelection, QItemSelectionModel
    tab.table.selectionModel().select(QItemSelection(tab.model.index(r1, c1), tab.model.index(r2, c2)),
                                      QItemSelectionModel.SelectionFlag.ClearAndSelect)


def test_function_result_goes_in_one_cell_and_stays_live(window):
    from graphsuite.data_view import FunctionDialog

    w, tab = window, window.data_tab
    tab.insert_column(7, "Summary")  # an empty column H to hold results
    df = _df(w)
    # Pick H1 as the result cell; the range is typed (or dragged) as B1:B6.
    dlg = FunctionDialog(list(map(str, df.columns)), tab.numeric_columns(), len(df), "Summary", 0, "B1:B6")
    assert dlg.picked() == ["S1"] and "H1" in dlg.where.text()
    tab.add_function(functions=dlg.results())
    df = _df(w)
    assert df["Summary"].iloc[0] == pytest.approx(df["S1"].mean())
    assert df["Summary"].iloc[1:].isna().all()  # only the one cell is filled
    assert tab.model.function_at(0, 7) is not None and tab.model.function_at(1, 7) is None
    tip = tab.model.data(tab.model.index(0, 7), Qt.ItemDataRole.ToolTipRole)
    assert tip == "= Average(B1:B6)"

    tab.model.setData(tab.model.index(0, 1), "0")  # live: edit an input
    assert _df(w)["Summary"].iloc[0] == pytest.approx(_df(w)["S1"].mean())

    # Inserting a row above keeps the reference on the same data (like Excel).
    tab.insert_rows(0)
    f = tab.model.function_at(1, 7)
    assert f is not None and f.rows == [1, 6] and f.cell == 1
    tab.delete_rows([0])
    assert tab.model.function_at(0, 7).rows == [0, 5]

    # Typing over the result replaces the function; undo brings it back.
    assert tab.model.setData(tab.model.index(0, 7), "5")
    assert tab.model.function_at(0, 7) is None and _df(w)["Summary"].iloc[0] == 5
    w.undo()
    assert tab.model.function_at(0, 7) is not None


def test_autosum_guess_and_selected_block(window):
    w, tab = window, window.data_tab
    tab.insert_rows(6)  # an empty row 7 under the data
    assert tab._autosum_range(6, 1) == "B1:B6"  # numbers above
    tab.insert_column(7, "H")
    assert tab._autosum_range(2, 7) == "A3:G3"  # nothing above: the row to the left

    _select(tab, 0, 1, 5, 3)  # B1:D6 selected: summarise it, result underneath
    assert tab.selection_range() == "B1:D6"
    tab.add_function()
    dlg = tab._dialog
    assert dlg.range_edit.text() == "B1:D6" and dlg.target_col == "S1" and dlg.target_row == 6
    _select(tab, 0, 2, 5, 2)  # dragging in the table while it is open changes the range
    assert dlg.range_edit.text() == "C1:C6"
    dlg.func.setCurrentText("Max")
    dlg._accept()
    assert _df(w)["S1"].iloc[6] == _df(w)["S2"].iloc[:6].max()


def test_one_per_row_and_range_errors(window):
    from graphsuite.data_view import FunctionDialog

    w, tab = window, window.data_tab
    df = _df(w)
    dlg = FunctionDialog(list(map(str, df.columns)), tab.numeric_columns(), len(df), None, 1, "B2:D3")
    dlg.result.setCurrentIndex(dlg.result.findData("row"))
    assert dlg.name.text() == "Mean" and "H2:H3" in dlg.where.text()
    tab.add_function(functions=dlg.results())
    mean = _df(w)["Mean"]
    assert mean.isna().tolist() == [True, False, False, True, True, True]
    assert mean.iloc[1] == pytest.approx((74.8 + 39 + 36.2) / 3)
    assert not tab.model.setData(tab.model.index(1, 7), "1")  # part of a per-row result

    dlg.range_edit.setText("Z1:Z2")
    assert dlg.picked() == [] and not dlg.ok.isEnabled() and "past the last column" in dlg.range_info.text()
    inside = FunctionDialog(list(map(str, df.columns)), tab.numeric_columns(), len(df), "S1", 2, "B1:B6")
    inside._accept()
    assert "inside the range" in inside.msg.text()


def test_delete_table_button(window):
    w, tab = window, window.data_tab
    key = tab.new_table()
    assert key in w.registry and w.dataset_combo.findText(key) >= 0
    assert any(a.text() == "Delete Table" for a in tab.toolbar.actions())
    assert tab.delete_table(key, confirm=False)
    assert key not in w.registry
    assert w.dataset_combo.findText(key) < 0 and tab.combo.findText(key) < 0
    # deleting the table the graph shows leaves an empty graph, not an error
    assert tab.delete_table("replicate_timecourse", confirm=False)
    assert w.registry.keys() == [] and not w.figure.axes
