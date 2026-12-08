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
    assert all(not b.icon().isNull() for b in d.variant_group.buttons())
    d.variant_group.buttons()[2].click()
    assert d.selection() == ("X Y (Scatter)", "Scatter with Smooth Lines")
    assert d.preview.pixmap() is not None and not d.preview.pixmap().isNull()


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


def test_tools_pin_points_add_text_and_draw(window, monkeypatch):
    import graphsuite.tools as tools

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
    monkeypatch.setattr(tools.QInputDialog, "getMultiLineText", staticmethod(lambda *a, **k: ("Note", True)))
    _fire(w, "button_press_event", px(200, 60))
    a = w.spec.annotations[-1]
    assert (a.kind, a.text, a.coords) == ("text", "Note", "data")
    assert w.format_pane.current_target() == "annotation:0"

    w.tool_palette.set_active("pen")
    w.tool_palette.highlighter.setChecked(True)
    _fire(w, "button_press_event", px(60, 30))
    _fire(w, "motion_notify_event", px(100, 35))
    _fire(w, "button_release_event", px(140, 30))
    stroke = w.spec.annotations[-1]
    assert stroke.kind == "stroke" and len(stroke.points) >= 2 and stroke.alpha < 1

    w.annotator.undo()
    assert [a.kind for a in w.spec.annotations] == ["text"]
    w.annotator.clear()
    assert w.spec.annotations == []
    w.tool_palette.set_active(None)
    assert w.annotator.tool is None
