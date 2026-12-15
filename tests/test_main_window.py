"""Smoke tests of the Qt window (run headless; skipped when PyQt6 is missing)."""

import pytest

pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtCore import QSettings  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from conftest import EXAMPLES  # noqa: E402


@pytest.fixture(scope="module")
def qapp(tmp_path_factory):
    QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope,
                      str(tmp_path_factory.mktemp("settings")))
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(qapp):
    from graphsuite.main_window import MainWindow

    w = MainWindow()
    yield w
    w.close()


class _Click:
    def __init__(self, x, y, dbl=False):
        self.x, self.y, self.dblclick = x, y, dbl


def test_loads_csv_and_changes_chart_type(window, tmp_path):
    w = window
    w.load_path(EXAMPLES / "monthly_sales.csv")
    spec = w.current_spec()
    assert spec.x == "month" and spec.y == ["north", "south", "east", "west"]
    assert w.render_label.text().startswith("Rendered")

    w.set_chart_type("Bar/Column", "Stacked Column")
    assert w.render_label.text().startswith("Rendered")
    assert len(w.figure.axes[0].patches) == 24

    from graphsuite import plotter
    out = tmp_path / "out.svg"
    plotter.export(w.registry.get("monthly_sales"), w.current_spec(), str(out))
    assert out.exists()


def test_replicates_default_mapping_and_custom_error_bars(window):
    w = window
    w.load_path(EXAMPLES / "replicate_timecourse.csv")
    assert w.spec.x == "Time" and w.spec.y == ["S1", "S2", "S3"]  # stdev columns left out
    assert w.spec.series["S2"].error_column == "S2 stdev"
    w.set_chart_type("X Y (Scatter)", "Scatter with Smooth Lines and Markers")
    w._set_element("error_bars", "custom")
    assert w.render_label.text().startswith("Rendered"), w.render_label.text()
    gids = {c.get_gid() for c in w.figure.axes[0].collections}
    assert gids == {"errorbars:S1", "errorbars:S2", "errorbars:S3"}


def test_elements_menu_and_click_to_format(window, qapp):
    w = window
    w.load_path(EXAMPLES / "replicate_timecourse.csv")
    w.set_chart_type("X Y (Scatter)", "Scatter with Straight Lines and Markers")
    w._populate_elements_menu()
    names = [a.text() for a in w.elements_menu.actions()]
    assert names == ["Axes", "Axis Titles", "Chart Title", "Data Labels", "Error Bars",
                     "Gridlines", "Legend", "Trendline"]
    w._set_chart_title(True)
    assert w.spec.style.title == "Chart Title"
    assert w.format_pane.current_target() == "title"

    w.canvas.draw()
    ax = w.figure.axes[0]
    w._canvas_clicked(_Click(*ax.transData.transform((60, 74.8)), dbl=True))
    assert w.format_pane.current_target() == "series:S1"

    # Edit through the pane: the colour button writes into the spec and re-renders.
    from graphsuite.widgets import ColorButton
    btn = w.format_pane.findChildren(ColorButton)[0]
    btn.set_color("#ff0000", emit=True)
    assert w.spec.series["S1"].color == "#ff0000"
    w.render()
    line = next(ln for ln in w.figure.axes[0].lines if ln.get_gid() == "series:S1")
    assert line.get_color() == "#ff0000"


def test_change_chart_type_dialog_previews(window, qapp):
    from graphsuite.chart_type_dialog import ChangeChartTypeDialog

    w = window
    w.load_path(EXAMPLES / "replicate_timecourse.csv")
    d = ChangeChartTypeDialog(w.registry.get("replicate_timecourse"), w.spec, w)
    d.family_list.setCurrentRow(1)  # X Y (Scatter)
    assert d.selection()[0] == "X Y (Scatter)"
    d.finish_drawing()
    assert all(not b.icon().isNull() for b in d.variant_group.buttons())
    d.variant_group.buttons()[2].click()
    assert d.selection() == ("X Y (Scatter)", "Scatter with Smooth Lines")
    d.finish_drawing()
    assert d.preview.pixmap() is not None and not d.preview.pixmap().isNull()


def test_change_chart_type_dialog_large_data_is_quick(window, qapp):
    """A .sif-sized table (1024 pixels x 300 frames) opens without drawing
    everything up front, and previews are drawn from a reduced copy."""
    import time

    import numpy as np
    import pandas as pd

    from graphsuite.chart_spec import ChartSpec
    from graphsuite.chart_type_dialog import ChangeChartTypeDialog

    x = np.linspace(500, 700, 1024)
    df = pd.DataFrame({"Wavelength": x, **{f"Frame {i}": np.sin(x / 7 + i) for i in range(300)}})
    spec = ChartSpec(chart_family="X Y (Scatter)", variant="Scatter with Straight Lines",
                     x="Wavelength", y=[f"Frame {i}" for i in range(300)])
    t = time.perf_counter()
    d = ChangeChartTypeDialog(df, spec, window)
    assert time.perf_counter() - t < 2.0  # nothing heavy happens before it shows
    assert d.preview.text() == "Drawing preview…"
    d.finish_drawing()
    assert not d.preview.pixmap().isNull()
    assert "8 of 300 series" in d.note.text()
    assert all(not b.icon().isNull() for b in d.variant_group.buttons()
               if b.text() != "n/a")
    # a second dialog on the same data and settings reuses the drawn previews
    d2 = ChangeChartTypeDialog(df, spec, window)
    assert not d2.preview.pixmap().isNull() and not d2._pending


def test_grouped_long_format(window):
    w = window
    w.load_path(EXAMPLES / "long_format_experiment.csv")
    w.x_combo.setCurrentText("time_h")
    w.group_combo.setCurrentText("condition")
    w.agg_combo.setCurrentText("mean")
    w.spec.elements.error_bars = "std_error"
    w.render()
    spec = w.current_spec()
    assert spec.group == "condition" and spec.y == ["signal"]
    assert w.render_label.text().startswith("Rendered"), w.render_label.text()


def _fire(w, name, xy, button=1):
    from matplotlib.backend_bases import MouseEvent
    w.canvas.callbacks.process(name, MouseEvent(name, w.canvas, xy[0], xy[1], button=button))
    w.canvas.draw()


def test_tools_pin_points_add_text_and_draw(window):
    w = window
    w.load_path(EXAMPLES / "replicate_timecourse.csv")
    w.set_chart_type("X Y (Scatter)", "Scatter with Smooth Lines and Markers")
    w.canvas.draw()
    px = lambda x, y: w.figure.axes[0].transData.transform((x, y))  # noqa: E731

    w.tool_palette.set_active("crosshair")
    _fire(w, "motion_notify_event", px(120, 86.5))
    assert w.selection_label.text().startswith("S2: (120, 86.5)")
    _fire(w, "button_press_event", px(120, 86.5))
    assert [(a.kind, a.series, a.x, a.y) for a in w.spec.annotations] == [("point", "S2", 120, 86.5)]
    label = next(t for t in w.figure.axes[0].texts if t.get_gid() == "annotation:0")
    bb = label.get_window_extent()
    _fire(w, "button_press_event", ((bb.x0 + bb.x1) / 2, (bb.y0 + bb.y1) / 2))  # click again: unpin
    assert w.spec.annotations == []

    w.tool_palette.set_active("text")
    _fire(w, "button_press_event", px(200, 60))
    QApplication.processEvents()  # the box opens right after the click is handled
    ed = w.annotator.editor
    assert ed is not None and not ed.isHidden()  # floating box, typed into live
    assert ed.edit.hasFocus() or not w.isVisible()
    ed.edit.setPlainText("Note")
    ed.finished.emit()  # Esc / Ctrl+Enter
    assert w.annotator.editor is None
    a = w.spec.annotations[-1]
    assert (a.kind, a.text, a.coords) == ("text", "Note", "data") and a.box_width > 0

    w.tool_palette.set_active("pen")
    w.tool_palette.highlighter.setChecked(True)
    _fire(w, "button_press_event", px(60, 30))
    _fire(w, "motion_notify_event", px(100, 35))
    _fire(w, "button_release_event", px(140, 30))
    stroke = w.spec.annotations[-1]
    assert stroke.kind == "stroke" and len(stroke.points) >= 2 and stroke.alpha < 1

    w.undo()
    assert [a.kind for a in w.spec.annotations] == ["text"]
    w.annotator.clear()
    assert w.spec.annotations == []
    w.tool_palette.set_active(None)
    assert w.annotator.tool is None


def test_text_box_move_resize_and_wrap(window):
    w = window
    w.load_path(EXAMPLES / "replicate_timecourse.csv")
    w.canvas.draw()
    px = lambda x, y: w.figure.axes[0].transData.transform((x, y))  # noqa: E731
    w.tool_palette.set_active("text")
    _fire(w, "button_press_event", px(100, 60))
    ed = w.annotator.editor
    ed.edit.setPlainText("A rather long note that should wrap inside the box")
    first = (w.spec.annotations[-1].x, w.spec.annotations[-1].y)
    ed._press_geom = ed.geometry()
    ed._apply_drag("move", 40, 30)  # drag the border
    ed._press_geom = ed.geometry()
    ed._apply_drag("e", -80, 0)  # narrower: the text wraps
    w.annotator.commit_text()
    a = w.spec.annotations[-1]
    assert a.x > first[0] and a.y < first[1]  # moved right and down
    text = next(t for t in w.figure.axes[0].texts if t.get_gid() == "annotation:0")
    assert "\n" in text.get_text()  # wrapped to the box width

    # Clicking the text again with the text tool reopens it for editing.
    w.canvas.draw()
    bb = text.get_window_extent()
    _fire(w, "button_press_event", ((bb.x0 + bb.x1) / 2, (bb.y0 + bb.y1) / 2))
    assert w.annotator.editor is not None and "rather long" in w.annotator.editor.text()
    w.annotator.editor.edit.setPlainText("")
    w.annotator.commit_text()  # emptied: deleted
    assert w.spec.annotations == []


def test_click_to_format_toggle(window):
    w = window
    w.load_path(EXAMPLES / "replicate_timecourse.csv")
    w.set_chart_type("X Y (Scatter)", "Scatter with Straight Lines and Markers")
    w.canvas.draw()
    px = lambda x, y: w.figure.axes[0].transData.transform((x, y))  # noqa: E731
    w.format_pane.select("chart_area")
    w.act_click_format.setChecked(False)
    _fire(w, "button_press_event", px(60, 74.8))
    assert w.format_pane.current_target() == "chart_area"  # misclick does nothing
    w.act_click_format.setChecked(True)
    _fire(w, "button_press_event", px(60, 74.8))
    assert w.format_pane.current_target() == "series:S1"
    w.tool_palette.set_active("crosshair")
    assert not w.act_click_format.isEnabled()  # paused while a tool is active
    w.tool_palette.set_active(None)
    assert w.act_click_format.isEnabled()


def test_app_wide_undo_redo(window):
    w = window
    w.load_path(EXAMPLES / "replicate_timecourse.csv")
    w.set_chart_type("X Y (Scatter)", "Scatter")
    w._last_push = 0
    w.set_chart_type("Bar/Column", "Clustered Column")
    w._last_push = 0
    w._set_element("legend", "top")
    w.spec.series_style("S1").color = "#ff0000"  # a Format pane edit
    w._last_push = 0  # don't fold with the previous step
    w.render()
    w.agg_combo.setCurrentText("mean")  # data mapping edit
    w._last_push = 0
    w.render()

    w.undo()
    assert w.spec.transforms["aggregate"] == "none" and w.agg_combo.currentText() == "none"
    w.undo()
    assert w.spec.series["S1"].color is None
    w.undo()
    assert w.spec.elements.legend == "best"
    w.undo()
    assert (w.spec.chart_family, w.spec.variant) == ("X Y (Scatter)", "Scatter")
    w.redo()
    assert w.spec.chart_family == "Bar/Column"
    assert w.chart_label.text() == "Bar/Column › Clustered Column"

    # zoom/pan: undo restores the previous view
    ax = w.figure.axes[0]
    before = (ax.get_xlim(), ax.get_ylim())
    w._view_before = before
    ax.set_xlim(0, 2)
    w._canvas_released(None)
    w.undo()
    assert (w.figure.axes[0].get_xlim(), w.figure.axes[0].get_ylim()) == before


def test_text_box_handles_resize_in_every_direction(window, qapp):
    w = window
    w.load_path(EXAMPLES / "replicate_timecourse.csv")
    w.canvas.draw()
    w.tool_palette.set_active("text")
    _fire(w, "button_press_event", w.figure.axes[0].transData.transform((100, 60)))
    qapp.processEvents()
    ed = w.annotator.editor
    ed.edit.setPlainText("Hi")
    g0 = ed.geometry()

    def drag(zone, dx, dy):
        ed._press_geom = ed.geometry()
        ed._apply_drag(zone, dx, dy)
        return ed.geometry()

    g = drag("se", 30, 40)  # corner: both directions at once
    assert g.width() == g0.width() + 30 and g.height() == g0.height() + 40 and g.topLeft() == g0.topLeft()
    g1 = drag("s", 0, 20)  # bottom: height only
    assert g1.height() == g.height() + 20 and g1.width() == g.width()
    g2 = drag("n", 0, -10)  # top: grows upward, bottom edge stays
    assert g2.height() == g1.height() + 10 and g2.bottom() == g1.bottom()
    g3 = drag("nw", -15, 5)  # opposite corner
    assert g3.right() == g2.right() and g3.bottom() == g2.bottom()
    assert g3.width() == g2.width() + 15 and g3.height() == g2.height() - 5
    w.annotator.commit_text()
    a = w.spec.annotations[-1]
    assert a.box_height and a.box_height > 0 and a.box_width > 0


def test_graph_sub_tabs_keep_their_own_chart_and_undo(window):
    w = window
    w.load_path(EXAMPLES / "replicate_timecourse.csv")
    w.set_chart_type("X Y (Scatter)", "Scatter with Smooth Lines and Markers")
    assert w.act_undo.isEnabled()

    w.new_graph()
    assert w.graph_bar.count() == 2 and w.active_graph == 1
    assert w.spec.chart_family == "Line" and w.spec.y == ["S1", "S2", "S3"]
    assert not w.act_undo.isEnabled()  # a new graph starts with its own history
    w.set_chart_type("Bar/Column", "Clustered Column")
    w.rename_graph(1, "Bars")
    assert w.graph_bar.tabText(1) == "Bars"

    w.graph_bar.setCurrentIndex(0)
    assert w.active_graph == 0 and w.spec.chart_family == "X Y (Scatter)"
    w.undo()
    assert w.spec.chart_family == "Line"
    w.graph_bar.setCurrentIndex(1)
    assert w.spec.chart_family == "Bar/Column"
    assert w.render_label.text().startswith("Rendered")

    w.duplicate_graph(1)
    assert [g.name for g in w.graphs] == ["Graph 1", "Bars", "Bars (copy)"]
    assert w.active_graph == 2 and w.spec.chart_family == "Bar/Column"
    w.close_graph(0)
    assert [g.name for g in w.graphs] == ["Bars", "Bars (copy)"]
    w.close_graph(0)
    w.close_graph(0)  # the last graph cannot be closed
    assert len(w.graphs) == 1


def test_sheets_hide_format_pane_off_the_graph_tab(window):
    w = window
    w.load_path(EXAMPLES / "replicate_timecourse.csv")
    w.format_dock.show()
    w.sheets.setCurrentIndex(w.DATA_SHEET)
    assert w.format_dock.isHidden() and not w.act_chart_type.isEnabled()
    assert w.data_tab.model.rowCount() == len(w.registry.get("replicate_timecourse"))
    assert w.data_tab.model.headerData(1, __import__("PyQt6.QtCore").QtCore.Qt.Orientation.Horizontal) \
        == "B\nS1"
    w.sheets.setCurrentIndex(w.FIGURE_SHEET)
    w.sheets.setCurrentIndex(w.GRAPH_SHEET)
    assert not w.format_dock.isHidden() and w.act_chart_type.isEnabled()


def test_project_save_and_open_round_trip(window, tmp_path, qapp):
    from graphsuite.main_window import MainWindow

    w = window
    w.load_path(EXAMPLES / "replicate_timecourse.csv")
    w.set_chart_type("X Y (Scatter)", "Scatter with Smooth Lines and Markers")
    w.spec.style.title = "Growth"
    w.render()
    w.new_graph()
    w.set_chart_type("Bar/Column", "Clustered Column")
    assert w._dirty and w.windowTitle().startswith("*")
    assert w._write_project(tmp_path / "study")
    assert w.project_path == tmp_path / "study.pgs" and not w._dirty

    w2 = MainWindow()
    try:
        w2.open_project(tmp_path / "study.pgs")
        assert [g.name for g in w2.graphs] == ["Graph 1", "Graph 2"]
        assert w2.active_graph == 1 and w2.spec.chart_family == "Bar/Column"
        assert w2.registry.get("replicate_timecourse").shape == w.registry.get("replicate_timecourse").shape
        assert w2.render_label.text().startswith("Rendered")
        w2.graph_bar.setCurrentIndex(0)
        assert w2.spec.style.title == "Growth" and w2.spec.series["S2"].error_column == "S2 stdev"
        assert not w2._dirty and w2.windowTitle() == "study - PubliGraph Studio"
        w2.new_project()
        assert len(w2.registry) == 0 and len(w2.graphs) == 1
    finally:
        w2.close()


def test_copy_graph_to_clipboard_and_export_options(window, tmp_path, qapp):
    from PyQt6.QtGui import QGuiApplication

    from graphsuite import plotter
    from graphsuite.export_dialog import ExportDialog

    w = window
    w.load_path(EXAMPLES / "replicate_timecourse.csv")
    assert w.copy_graph()
    md = QGuiApplication.clipboard().mimeData()
    assert md.hasImage() and bytes(md.data("image/png")).startswith(b"\x89PNG")
    assert w.act_copy_graph.shortcut().toString() == "Ctrl+C"

    dlg = ExportDialog(["png", "jpg", "svg", "pdf"], (6.4, 4.0))
    dlg.fmt.setCurrentIndex(dlg.fmt.findData("jpg"))
    dlg.dpi.setValue(600)
    assert dlg.quality.isEnabled() and "3,840" in dlg.pixels.text()
    dlg.fmt.setCurrentIndex(dlg.fmt.findData("svg"))
    assert not dlg.dpi.isEnabled()

    out = tmp_path / "g.jpg"
    plotter.export(w.registry.get("replicate_timecourse"), w.current_spec(), str(out), dpi=100, quality=70)
    assert out.read_bytes()[:2] == b"\xff\xd8"


def test_instrument_csv_asks_which_table(window, tmp_path):
    from graphsuite.import_dialog import ImportDialog

    asked = []

    def chooser(path, parent):
        dlg = ImportDialog(path, parent)
        asked.append(dlg)
        return dlg.region()

    w = window
    w.import_chooser = chooser
    w.load_path(EXAMPLES / "monthly_sales.csv")  # plain: no dialog
    assert not asked
    w.load_path(EXAMPLES / "plate_reader_export.csv")
    assert len(asked) == 1
    dlg = asked[0]
    assert dlg.preview_model.frame().shape == (4, 5)
    ds = w.registry.datasets["plate_reader_export"]
    assert list(ds.df.columns)[:3] == ["Time (min)", "T° 600", "A1"]
    assert w.current_spec().x == "Time (min)"

    # clicking a line uses it as the header; custom choice shows in the combo
    dlg._raw_clicked(14, 0)
    assert dlg.region().header_row == 14
    dlg.header_check.setChecked(False)
    assert dlg.region().header_row is None
    assert dlg.table_combo.currentIndex() == len(dlg.tables)  # "Custom"

    # the region survives a project round trip
    path = tmp_path / "p.pgs"
    w._write_project(path)
    w.open_project(path)
    assert w.registry.datasets["plate_reader_export"].region.header_row == 14

    # cancelling the dialog loads nothing
    w.import_chooser = lambda path, parent: None
    n = len(w.registry)
    w.load_path(EXAMPLES / "plate_reader_export.csv", ask=True)
    assert len(w.registry) == n


def test_settings_menu_language_theme_and_about(window):
    from graphsuite import __version__, i18n, theme

    w = window
    titles = [a.text() for a in w.menuBar().actions()]
    assert titles[-1] == "&Settings" and titles[-2] == "&Chart"
    assert __version__ in w.about_panel.rows["Version"].text()
    assert "Python" in w.about_panel.rows and w.about_panel.rows["Python"].text()

    w.show()
    try:
        w.set_language("ja")
        i18n._translator.translate_tree(w)
        titles = [a.text() for a in w.menuBar().actions()]
        assert titles[0] == "ファイル(&F)" and titles[-1] == "設定(&S)"
        assert w.sheets.tabText(0) == "データ"
        assert w.act_open.text() == "データを開く…"
        w.set_language("zh")
        assert w.act_open.text() == "打开数据…"
        w.set_language("en")
        assert w.act_open.text() == "Open Data…" and w.sheets.tabText(1) == "Graph"
        assert w.graph_bar.tabText(0) == "Graph 1"  # graph names are never translated

        w.set_theme(theme.DARK)
        assert theme.is_dark() and w.dark_switch.isChecked()
        w.set_theme(theme.LIGHT)
        assert not theme.is_dark() and not w.dark_switch.isChecked()
    finally:
        w.hide()


def test_summarize_moved_to_chart_menu(window):
    w = window
    w.load_path(EXAMPLES / "long_format_experiment.csv")
    w._populate_agg_menu()
    mean = next(a for a in w.agg_menu.actions() if a.text() == "Mean")
    mean.trigger()
    assert w.current_spec().transforms["aggregate"] == "mean"
    w.act_sort_x.setChecked(True)
    assert w.current_spec().transforms["sort_x"] is True
    assert not w.agg_combo.isVisible()
    # the drawing tools sit in the row above the chart
    assert w.tool_palette.parent() is not None and set(w.tool_palette.buttons) == {"crosshair", "text", "pen"}


def test_autorecover_backup_and_restore(window, tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QMessageBox

    from graphsuite.main_window import MainWindow

    rec = tmp_path / "AutoRecover" / "recovered.pgs"
    monkeypatch.setattr(MainWindow, "recovery_path", staticmethod(lambda: rec))
    w = window
    w.load_path(EXAMPLES / "monthly_sales.csv")
    assert w._dirty
    w._autorecover()
    assert rec.exists()

    w2 = MainWindow()
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Open)
    assert w2.offer_recovery()
    assert "monthly_sales" in w2.registry and w2._dirty
    w2._write_project(tmp_path / "saved.pgs")
    assert not rec.exists()  # saving removes the backup
    w2.close()


def test_toolbars_follow_the_sheet(window):
    w = window
    w.show()
    try:
        def bars(v):
            return v if isinstance(v, tuple) else (v,)

        for sheet, tbs in w.sheet_toolbars.items():
            w.sheets.setCurrentIndex(sheet)
            assert all(tb.isVisible() for tb in bars(tbs))
            assert all(not other.isVisible() for s2, o in w.sheet_toolbars.items() if s2 != sheet
                       for other in bars(o))
            assert w.act_open.isVisible() and w.act_undo.isVisible()  # shared toolbar stays
    finally:
        w.hide()


def test_graph_delete_elements_and_context_menu(window):
    from graphsuite.chart_spec import Annotation

    w = window
    w.load_path(EXAMPLES / "replicate_timecourse.csv")
    w.spec.style.title = "Growth"
    w.spec.elements.error_bars = "custom"
    w.spec.elements.trendline = "linear"
    w.spec.annotations.append(Annotation(kind="text", text="note", x=0.5, y=0.5, coords="figure"))
    w.render()

    menu = w.graph_context_menu("title")
    names = [a.text() for a in menu.actions()]
    assert names[0] == "Format Chart Title…" and "Delete" in names and "Paste Series" in names
    assert "Change Chart Type…" in names and "Add Chart Element" in names
    assert not next(a for a in w.graph_context_menu("plot_area").actions()
                    if a.text() == "Delete").isEnabled()

    assert w.delete_element("title") and not w.spec.elements.chart_title
    assert w.delete_element("legend") and w.spec.elements.legend == "none"
    assert w.delete_element("axis_title_y") and not w.spec.elements.axis_title_y
    assert w.delete_element("annotation:0") and not w.spec.annotations
    assert w.delete_element("errorbars:S1") and not w.spec.series["S1"].error_bars_visible
    assert w.delete_element("trendline:S2") and w.spec.series["S2"].trendline == "none"
    assert not any(gid == "errorbars:S1" for gid in _gids(w))
    w._set_element("error_bars", "custom")
    assert w.spec.series["S1"].error_bars_visible
    assert w.delete_element("series:S3") and "S3" not in w.current_spec().y
    assert not w.delete_element("chart_area")

    # Delete key acts on the last clicked element
    w._selected_target = "x_axis"
    w.act_delete_element.trigger()
    assert not w.spec.elements.axis_x


def _gids(w):
    ax = w.figure.axes[0]
    return [a.get_gid() for a in [*ax.lines, *ax.collections] if a.get_gid()]


def test_paste_series(window):
    w = window
    # nothing open: the paste becomes a new table, first column = X
    assert w.paste_series("Time\tA\tB\n0\t1\t2\n1\t3\t4\n2\t5\t6\n")
    spec = w.current_spec()
    assert spec.x == "Time" and spec.y == ["A", "B"]
    # pasting more columns adds series; a matching X column is skipped
    assert w.paste_series("Time\tC\n0\t7\n1\t8\n2\t9\n3\t10\n")
    df = w.registry.get(w.dataset_combo.currentText())
    assert "C" in df.columns and len(df) == 4 and "Time (2)" not in df.columns
    assert w.current_spec().y == ["A", "B", "C"]
    # no header: generic names
    assert w.paste_series("1\n2\n")
    assert w.current_spec().y[-1].startswith("Series ")


def test_copy_keeps_no_fill_transparent(window):
    import io

    from PIL import Image
    from PyQt6.QtGui import QGuiApplication

    from graphsuite.widgets import WINDOWS_PNG_MIME
    w = window
    w.load_path(EXAMPLES / "replicate_timecourse.csv")
    w.spec.style.background = "none"
    w.render()
    assert w.copy_graph()
    md = QGuiApplication.clipboard().mimeData()
    assert md.hasFormat("image/png") and WINDOWS_PNG_MIME in md.formats()
    im = Image.open(io.BytesIO(bytes(md.data("image/png"))))
    assert im.mode == "RGBA" and im.getpixel((1, 1))[3] == 0


def test_excel_style_color_picker(window):
    from graphsuite.widgets import OFFICE_THEME, ColorButton, ColorPalette, _Swatch, theme_shades

    picker = ColorPalette(True, True, "#0072B2")
    swatches = picker.findChildren(_Swatch)
    assert len(swatches) >= 10 * 6 + 10 + 10  # theme + 5 shade rows, standard, chart colours
    assert [c for c, _ in theme_shades("#4472C4")][0] == "#dae3f3"  # Blue, Lighter 80%
    assert len(theme_shades(OFFICE_THEME[0][0])) == 5
    got = []
    button = ColorButton("#000000")
    button.colorChanged.connect(got.append)
    button._fill_menu()
    button._picked("#ff0000")
    assert got == ["#ff0000"] and button.color() == "#ff0000"
    button._picked("none")
    assert got[-1] == "none"
    from graphsuite import widgets
    assert widgets._RECENT[0] == "#ff0000"  # Recent Colors remembers it


def test_axis_title_has_its_own_format_pane(window):
    w = window
    w.load_path(EXAMPLES / "replicate_timecourse.csv")
    w.open_format("axis_title_y")
    pane = w.format_pane
    assert pane.current_target() == "axis_title_y"
    assert {"Title Options", "Text"} <= set(pane._sections)


def test_font_toolbar_edits_the_selected_text(window):
    from graphsuite.text_toolbar import step_size
    w = window
    w.load_path(EXAMPLES / "replicate_timecourse.csv")
    w.spec.style.title = "Growth"
    w.render()
    bar = w.text_bar
    w.selection.set_target("axis_title_y")
    assert bar.font_box.isEnabled() and bar.act_bold.isEnabled()
    assert not bar.align_acts["left"].isEnabled()  # axis titles have no alignment
    bar.act_bold.trigger()
    assert w.spec.style.ylabel_bold is True
    size = float(bar.size_box.currentText())
    bar.act_grow.trigger()
    assert w.spec.style.ylabel_size == step_size(size, True)
    bar.color_btn._choose("#c00000")
    assert w.spec.style.ylabel_color == "#c00000"
    assert w.spec.style.xlabel_color is None  # only the selected text changes
    w.selection.set_target("title")
    bar.align_acts["left"].trigger()
    bar.act_italic.trigger()
    assert w.spec.style.title_loc == "left" and w.spec.style.title_italic
    w.selection.set_target("x_axis")
    assert not bar.act_bold.isEnabled()
    bar.size_box.setEditText("13")
    bar._size_typed()
    assert w.spec.x_axis.tick_label_size == 13
    w.undo()
    assert w.spec.x_axis.tick_label_size != 13  # undoable like any change
    w.selection.clear()  # nothing selected: no text to format, so no Font toolbar
    assert bar.props == {}
    assert step_size(10, True) == 10.5 and step_size(10, False) == 9


def test_font_toolbar_shows_only_for_text_and_edits_only_that_text(window):
    from graphsuite.chart_spec import Annotation
    w = window
    w.load_path(EXAMPLES / "replicate_timecourse.csv")
    w.spec.annotations.append(Annotation(kind="text", x=0.3, y=0.7, coords="figure", text="Note"))
    w.render()
    w.show()
    try:
        bar = w.text_bar
        w.selection.set_target("plot_area")
        assert not bar.isVisible()  # not text
        w.selection.set_target("annotation:0")
        assert bar.isVisible()
        # typing in the box: the toolbar still edits the box, never the whole chart
        w.selection.clear()
        w.annotator.edit_text(0)
        assert bar.isVisible() and "font" in bar.props
        bar.font_box.setEditText("serif")
        bar.font_box.lineEdit().editingFinished.emit()
        assert w.spec.annotations[0].font == "serif"
        assert w.spec.style.font_family == "sans-serif" and w.spec.x_axis.tick_label_font is None
        assert w.selection.target == "annotation:0"  # the box stays selected after typing
        w.sheets.setCurrentIndex(w.DATA_SHEET)
        assert not bar.isVisible()
    finally:
        w._dirty = False
        w.hide()


def test_invert_colors_toggle_in_chart_menu(window):
    w = window
    w.load_path(EXAMPLES / "replicate_timecourse.csv")
    assert not w.act_invert.isChecked()
    w.act_invert.trigger()
    assert w.spec.style.inverted and w.act_invert.isChecked()
    assert w.spec.style.background == "#000000"  # settings swapped with the look
    w.undo()
    assert not w.spec.style.inverted and not w.act_invert.isChecked()


def test_opens_sif_spectrum_and_ccd_heatmap(window, tmp_path):
    import numpy as np

    from sif_fixture import write_sif

    w = window
    data = np.random.default_rng(2).random((1, 5, 40)).astype("f4")
    w.load_path(write_sif(tmp_path / "raman.sif", data))
    assert set(w.registry.keys()) == {"raman", "raman CCD"}
    # the first graph shows the spectrum against Raman shift
    first = w.graphs[0].spec if w.active_graph else w.current_spec().to_dict()
    assert first["x"] == "Raman shift (cm⁻¹)" and first["y"] == ["Counts (sum of rows)"]
    # and a new graph shows the camera image as a heatmap of every CCD row
    spec = w.current_spec()
    assert w.graphs[w.active_graph].name == "raman CCD"
    assert spec.chart_family == "Heatmap" and spec.dataset_key == "raman CCD"
    assert spec.y == [f"Row {i}" for i in range(1, 6)]
    assert w.render_label.text().startswith(("Rendered", "Opened"))
    project = w.to_project()
    assert [d.part for d in project.datasets] == ["spectra", "image:0"]
    w._populate_elements_menu()
    assert "Color Scale" in [a.text() for a in w.elements_menu.actions()]
    w.open_format("chart_area")


def test_error_bars_per_series_in_format_pane(window):
    from PyQt6.QtWidgets import QComboBox
    w = window
    w.load_path(EXAMPLES / "replicate_timecourse.csv")
    w.set_chart_type("X Y (Scatter)", "Scatter with Smooth Lines and Markers")
    w._set_element("error_bars", "custom")
    w.open_format("errorbars:S2")
    types = [c for c in w.format_pane.findChildren(QComboBox) if c.findData("chart") >= 0
             and c.findData("std_dev") >= 0]
    assert len(types) == 1 and types[0].currentData() == "chart"
    types[0].setCurrentIndex(types[0].findData("none"))
    assert w.spec.series["S2"].error_kind == "none"
    w.render()
    gids = {c.get_gid() for c in w.figure.axes[0].collections}
    assert gids == {"errorbars:S1", "errorbars:S3"}
    w._set_element("error_bars", "std_error")  # the chart-wide choice resets every series
    assert w.spec.series["S2"].error_kind is None


def test_no_stray_windows_flash(window, qapp):
    """Selecting elements, undo/redo and tools must not show parentless windows
    (on Windows they flashed on screen for an instant)."""
    from PyQt6.QtCore import QEvent, QObject
    w = window
    w.load_path(EXAMPLES / "replicate_timecourse.csv")
    w.show()
    shown = []

    class Spy(QObject):
        def eventFilter(self, obj, ev):
            if ev.type() == QEvent.Type.Show and getattr(obj, "isWindow", lambda: False)() \
                    and obj is not w:
                shown.append(type(obj).__name__)
            return False

    spy = Spy()
    qapp.installEventFilter(spy)
    try:
        for t in ("series:S1", "errorbars:S2", "x_axis", "title", "legend", "chart_area"):
            w.open_format(t)
        w.undo()
        w.redo()
        for tool in ("crosshair", "pen", None):
            w.tool_palette.set_active(tool)
        w.render()
        qapp.processEvents()
    finally:
        qapp.removeEventFilter(spy)
        w._dirty = False
        w.hide()
    assert shown == []


def test_switching_data_asks_to_keep_or_clear_annotations(window, qapp):
    from graphsuite.chart_spec import Annotation
    w = window
    w.load_path(EXAMPLES / "replicate_timecourse.csv")
    w.spec.annotations.append(Annotation(kind="point", x=60, y=70, series="S1"))
    asked = []
    answer = ["cancel"]
    w.ask_keep_annotations = lambda n: (asked.append(n), answer[0])[1]

    def pick(names):  # one click's worth of selection change
        from PyQt6.QtCore import QItemSelection, QItemSelectionModel
        sel = QItemSelection()
        for i in range(w.y_list.count()):
            if w.y_list.item(i).text() in names:
                idx = w.y_list.model().index(i, 0)
                sel.select(idx, idx)
        w.y_list.selectionModel().select(sel, QItemSelectionModel.SelectionFlag.ClearAndSelect)

    pick(["S1"])  # cancel: the graph keeps its series and the list goes back
    qapp.processEvents()
    assert asked == [1] and w.spec.y == ["S1", "S2", "S3"]
    assert w._selected_y() == ["S1", "S2", "S3"]
    answer[0] = "keep"
    pick(["S1"])
    assert w.spec.y == ["S1"] and len(w.spec.annotations) == 1
    pick(["S1", "S2"])  # already kept: no second question
    assert len(asked) == 2 and w.spec.y == ["S1", "S2"]
    w.spec.annotations.append(Annotation(kind="text", x=0.5, y=0.5, coords="figure", text="hi"))
    w.render()
    answer[0] = "clear"
    pick(["S2"])
    w.render()
    assert len(asked) == 3 and w.spec.annotations == [] and w.spec.y == ["S2"]
    pick(["S3"])  # nothing left to ask about
    assert len(asked) == 3
    w.render()
    w.undo()  # back to S2 alone
    w.undo()  # back before the clear
    assert len(w.spec.annotations) == 2  # undo brings cleared ones back
    w._dirty = False


def test_secondary_axis_and_bubble_size_in_the_ui(window):
    from PyQt6.QtWidgets import QComboBox
    w = window
    w.load_path(EXAMPLES / "replicate_timecourse.csv")
    w.set_chart_type("X Y (Scatter)", "Scatter with Straight Lines and Markers")
    w.open_format("series:S3")
    on = [c for c in w.format_pane.findChildren(QComboBox) if c.findData("secondary") >= 0]
    assert len(on) == 1 and on[0].currentData() == "primary"
    on[0].setCurrentIndex(on[0].findData("secondary"))
    assert w.spec.secondary_y == ["S3"]
    w.render()
    from graphsuite import plotter
    assert plotter.secondary_axes(w.figure) is not None
    assert w.format_pane.target_combo.findData("y2_axis") >= 0
    w.open_format("y2_axis")
    assert w.format_pane.current_target() == "y2_axis"
    # Bubble: the size picker shows only for Bubble charts
    assert w.z_combo.isHidden()
    w.set_chart_type("X Y (Scatter)", "Bubble")
    assert not w.z_combo.isHidden()
    w.z_combo.setCurrentText("S1 stdev")
    assert w.spec.z == "S1 stdev"
    w.render()
    assert w.render_label.text().startswith("Rendered"), w.render_label.text()
    w._dirty = False


def test_turning_a_3d_chart_keeps_the_view(window):
    w = window
    w.load_path(EXAMPLES / "replicate_timecourse.csv")
    w.set_chart_type("3D", "3D Surface")
    assert w.render_label.text().startswith("Rendered"), w.render_label.text()
    assert not w.z_combo.isHidden() and w.z_label.text() == "Z values"
    ax = w.figure.axes[0]
    ax.figure.canvas.draw()
    x, y = ax.transAxes.transform((0.5, 0.5))
    _fire(w, "button_press_event", (x, y))
    ax.view_init(elev=55, azim=30)  # what dragging the mouse does
    _fire(w, "button_release_event", (x, y))
    assert (w.spec.style.view_elev, w.spec.style.view_azim) == (55, 30)
    w.undo()
    assert w.spec.style.view_elev == 25.0
    w._dirty = False


def test_one_graph_takes_series_from_two_files(window, tmp_path, qapp):
    from PyQt6.QtCore import Qt

    from graphsuite.main_window import MainWindow

    a = tmp_path / "run_a.csv"
    a.write_text("Wavelength,S1,S1 stdev\n400,1,0.1\n410,2,0.2\n420,3,0.3\n")
    b = tmp_path / "run_b.csv"
    b.write_text("Wavelength,S1,S1 stdev\n405,0.9,0.5\n415,0.8,0.4\n")
    w = window
    w.load_path(b)
    w.load_path(a)
    assert w.spec.dataset_key == "run_a" and w.spec.x == "Wavelength"

    def rows():
        return [w.y_list.item(i) for i in range(w.y_list.count())]
    # every open table is listed: its own first, then run_b under a heading with an X picker
    names = [r.data(Qt.ItemDataRole.UserRole) or r.text() for r in rows()]
    assert names[:5] == ["run_a", "Wavelength", "S1", "S1 stdev", ""]
    heading = w.y_list.itemWidget(rows()[4])
    assert heading.name.text() == "run_b" and heading.x_combo.currentText() == "Wavelength"
    assert names[5:] == ["S1 (run_b)", "S1 stdev (run_b)"]  # its X column is not a series
    assert rows()[5].isHidden()  # closed until opened or used
    heading.arrow.setChecked(True)
    assert not rows()[5].isHidden()

    # Ctrl-click a series of the other table: no extra step
    rows()[5].setSelected(True)
    assert w.spec.y == ["S1", "S1 (run_b)"]
    assert w.spec.extra_datasets == {"run_b": "Wavelength"}
    assert w.spec.series["S1 (run_b)"].error_column == "S1 stdev (run_b)"
    w.render()
    assert w.render_label.text().startswith("Rendered"), w.render_label.text()
    xs = {ln.get_gid(): list(ln.get_xdata()) for ln in w.figure.axes[0].lines if ln.get_gid()}
    assert xs["series:S1 (run_b)"] == [405, 415]  # its own wavelengths, not another column
    labels = [t.get_text() for t in w.figure.axes[0].get_legend().get_texts()]
    assert labels == ["S1 (run_a)", "S1 (run_b)"]

    # change that table's X right on its heading
    w.y_list.itemWidget(rows()[4]).x_combo.setCurrentText("S1 stdev")
    qapp.processEvents()
    assert w.spec.extra_datasets == {"run_b": "S1 stdev"}
    w.set_table_x("run_b", "Wavelength")
    assert w.spec.extra_datasets == {"run_b": "Wavelength"} and w.spec.y == ["S1", "S1 (run_b)"]

    # deselecting its last series takes the table out of the graph
    [r for r in rows() if r.data(Qt.ItemDataRole.UserRole) == "S1 (run_b)"][0].setSelected(False)
    assert w.spec.y == ["S1"] and w.spec.extra_datasets == {}
    w._select_table("run_b", True)  # right-click › Select All Series
    assert w.spec.y == ["S1", "S1 (run_b)"]

    # renaming a column in the other file follows into the graph
    w.data_tab.refresh("run_b")
    w.data_tab.rename_column(1, "Sample 1")
    assert w.spec.y == ["S1", "Sample 1 (run_b)"]
    assert w.spec.series["Sample 1 (run_b)"].error_column == "S1 stdev (run_b)"

    # saved and reopened as a project
    assert w._write_project(tmp_path / "two")
    w2 = MainWindow()
    try:
        w2.open_project(tmp_path / "two.pgs")
        assert w2.spec.extra_datasets == {"run_b": "Wavelength"}
        assert w2.spec.y == ["S1", "Sample 1 (run_b)"]
        assert w2.render_label.text().startswith("Rendered"), w2.render_label.text()
    finally:
        w2.close()

    # removing the other table takes its series and heading out
    w.data_tab.delete_table("run_b", confirm=False)
    assert w.spec.extra_datasets == {} and w.spec.y == ["S1"]
    assert w.last_data is not None and list(w.last_data.values.columns) == ["S1"]
    assert w.y_list.count() == 3



def test_large_sif_opens_quickly(window, tmp_path):
    """Lab .sif files of 1-5 MB froze the app (hundreds of CCD-row columns)."""
    import time

    import numpy as np

    from sif_fixture import write_sif

    w = window
    w.load_path(EXAMPLES / "monthly_sales.csv")  # another open table adds its columns to the list
    t = time.perf_counter()
    w.load_path(write_sif(tmp_path / "big.sif", np.ones((2, 256, 1024), "f4")))  # 2 MB
    assert time.perf_counter() - t < 15
    assert w.current_spec().chart_family == "Heatmap" and len(w.current_spec().y) == 256


def test_rename_tables_for_the_legend(window, tmp_path):
    """Table names are the app's own: renaming one renames it in every graph and
    legend (the file on disk keeps its name), and the legend can drop them."""
    from PyQt6.QtCore import Qt

    a = tmp_path / "Exp5_TPPS_raw_export.csv"
    a.write_text("Wavelength,100x\n400,1\n410,2\n420,3\n")
    b = tmp_path / "20261119_Calibration.csv"
    b.write_text("Wavelength,10 uM,50 uM\n405,0.9,1.5\n415,0.8,1.2\n")
    w = window
    w.load_path(b)
    w.load_path(a)
    rows = [w.y_list.item(i) for i in range(w.y_list.count())]
    [r for r in rows if r.data(Qt.ItemDataRole.UserRole) == "10 uM (20261119_Calibration)"][0].setSelected(True)
    w.spec.series_style("10 uM (20261119_Calibration)").color = "#ff0000"
    w.render()

    def legend():
        return [t.get_text() for t in w.figure.axes[0].get_legend().get_texts()]
    assert legend() == ["100x (Exp5_TPPS_raw_export)", "10 uM (20261119_Calibration)"]

    assert w.data_tab.rename_table("20261119_Calibration", "Calibration")
    assert w.data_tab.rename_table("Exp5_TPPS_raw_export", "TPPS@MOF-808")
    assert not w.data_tab.rename_table("Calibration", "TPPS@MOF-808")  # names stay unique
    assert w.registry.keys() == ["Calibration", "TPPS@MOF-808"]
    assert w.spec.dataset_key == "TPPS@MOF-808"
    assert w.spec.extra_datasets == {"Calibration": "Wavelength"}
    assert w.spec.series["10 uM (Calibration)"].color == "#ff0000"  # styles follow
    w.render()
    assert legend() == ["100x (TPPS@MOF-808)", "10 uM (Calibration)"]
    assert b.exists() and a.exists()  # files untouched

    w._set_element("legend_sources", False)
    w.render()
    assert legend() == ["100x", "10 uM"]
    w.undo()  # undo keeps working with the new names
    w.render()
    assert legend() == ["100x (TPPS@MOF-808)", "10 uM (Calibration)"]
    project = w.to_project()
    assert [d.key for d in project.datasets] == ["Calibration", "TPPS@MOF-808"]
