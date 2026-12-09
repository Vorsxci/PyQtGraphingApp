"""Excel-style selection boxes: select, drag, resize, delete (headless)."""

import pytest

pytest.importorskip("PyQt6.QtWidgets")

from matplotlib.backend_bases import MouseButton, MouseEvent  # noqa: E402
from matplotlib.patches import FancyArrowPatch  # noqa: E402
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
    w.resize(1200, 800)
    w.load_path(EXAMPLES / "replicate_timecourse.csv")
    w.spec.style.title = "Growth"
    w.render()
    w.canvas.draw()
    yield w
    w.close()


def _event(w, kind, x, y, button=MouseButton.LEFT):
    MouseEvent(kind, w.canvas, x, y, button)._process()


def drag(w, start, end, steps=4):
    _event(w, "button_press_event", *start)
    for k in range(1, steps + 1):
        _event(w, "motion_notify_event", start[0] + (end[0] - start[0]) * k / steps,
               start[1] + (end[1] - start[1]) * k / steps)
    _event(w, "button_release_event", *end)
    w.canvas.draw()


def center(box):
    return (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2


def overlay(w):
    from graphsuite.selection import OVERLAY_GID
    return [a for a in w.figure.get_children() if a.get_gid() == OVERLAY_GID]


def test_click_selects_with_handles_and_drag_moves_title(window):
    w = window
    box = w.selection.bbox("title")
    _event(w, "button_press_event", *center(box))
    _event(w, "button_release_event", *center(box))
    assert w.selection.target == "title" and w._selected_target == "title"
    assert len(overlay(w)) == 9  # dashed box + 8 handles

    drag(w, center(box), (center(box)[0] - 150, center(box)[1] - 40))
    assert w.spec.style.title_xy is not None
    moved = w.selection.bbox("title")
    assert moved.x0 < box.x0 - 100 and moved.y0 < box.y0 - 20
    assert len(overlay(w)) == 9  # still selected after the redraw

    # the overlay never reaches an export
    from graphsuite import plotter
    fig = plotter.render(w.registry.get(w.dataset_combo.currentText()), w.spec)
    assert not [a for a in fig.get_children() if a.get_gid() == "selection_overlay"]
    w.selection.reset_layout("title")
    assert w.spec.style.title_xy is None


def test_resize_legend_scales_font_and_plot_area_moves(window):
    w = window
    box = w.selection.bbox("legend")
    _event(w, "button_press_event", *center(box))
    _event(w, "button_release_event", *center(box))
    size = w.figure.axes[0].get_legend().get_texts()[0].get_fontsize()
    corner = w.selection._handle_points(box, 2 * w.selection._dpr())["br"]
    drag(w, corner, (corner[0] + box.width * 0.5, corner[1] - box.height * 0.5))
    assert w.spec.elements.legend_font_size == pytest.approx(size * 1.5, rel=0.15)

    ax_box = w.figure.axes[0].get_window_extent()
    w.selection.set_target("plot_area")
    corner = w.selection._handle_points(ax_box, 2 * w.selection._dpr())["tr"]
    drag(w, corner, (corner[0] - 100, corner[1] - 50))
    l, b, width, height = w.spec.style.plot_rect
    assert w.figure.axes[0].get_window_extent().width == pytest.approx(ax_box.width - 100, abs=3)


def test_point_label_is_a_movable_resizable_callout(window):
    from graphsuite.chart_spec import Annotation

    w = window
    w.spec.annotations.append(Annotation(kind="point", series="S1", x=60, y=74.8))
    w.render()
    w.canvas.draw()
    gid = "annotation:0"
    box = w.selection.bbox(gid)
    assert not [p for p in w.figure.axes[0].patches if isinstance(p, FancyArrowPatch)]
    drag(w, center(box), (center(box)[0] + 120, center(box)[1] - 80))
    a = w.spec.annotations[0]
    assert a.dx > 60 and a.dy < 0
    arrows = [p for p in w.figure.axes[0].patches if isinstance(p, FancyArrowPatch)]
    assert arrows and arrows[0].get_gid() == gid  # a connector back to the point

    box = w.selection.bbox(gid)
    corner = w.selection._handle_points(box, 2 * w.selection._dpr())["r"]
    drag(w, corner, (corner[0] + 60, corner[1]))
    assert a.box_width and a.box_width > box.width * 72 / w.figure.dpi + 30

    w.render()
    names = [act.text() for act in w.graph_context_menu(gid).actions()]
    assert "Connector" in names and "Reset Position and Size" in names
    a.connector = "triangle"
    w.render()
    a.connector = "arrow"
    w.render()


def test_text_box_and_drawing_move_and_delete_key(window):
    from graphsuite.chart_spec import Annotation

    w = window
    w.spec.annotations[:] = [
        Annotation(kind="text", text="note", x=0.1, y=0.9, coords="figure"),
        Annotation(kind="stroke", points=[[0.5, 0.5], [0.6, 0.6]], coords="figure")]
    w.render()
    w.canvas.draw()
    box = w.selection.bbox("annotation:0")
    drag(w, center(box), (center(box)[0] + 50, center(box)[1] - 30))
    moved = w.selection.bbox("annotation:0")
    assert moved.x0 == pytest.approx(box.x0 + 50, abs=2) and moved.y1 == pytest.approx(box.y1 - 30, abs=2)

    box = w.selection.bbox("annotation:1")
    w.selection.set_target("annotation:1")
    corner = w.selection._handle_points(box, 2 * w.selection._dpr())["tr"]
    drag(w, corner, (corner[0] + box.width, corner[1] + box.height))
    pts = w.spec.annotations[1].points
    assert pts[1][0] - pts[0][0] == pytest.approx(0.2, abs=0.02)

    w._selected_target = "annotation:1"
    w.act_delete_element.trigger()
    assert len(w.spec.annotations) == 1 and w.selection.target is None and not overlay(w)


def test_series_selection_shows_point_handles(window):
    w = window
    w.selection.set_target("series:S1")
    assert len(overlay(w)) == 6  # one per data point
    assert not w.selection.movable("series:S1")


def test_layout_follows_dragged_axis_title_both_ways(window):
    w = window
    w.y_list.clearSelection()
    w.y_list.item(1).setSelected(True)  # one series: the y axis gets a title
    w.render()
    w.canvas.draw()
    left = lambda: w.figure.axes[0].get_position().x0  # noqa: E731
    start = left()
    b = w.selection.bbox("axis_title_y")
    w.selection.set_target("axis_title_y")
    drag(w, center(b), (center(b)[0] - 25, center(b)[1]))
    assert left() < start - 0.01  # moved away from the axis: the plot grows
    b = w.selection.bbox("axis_title_y")
    drag(w, center(b), (center(b)[0] + 25, center(b)[1]))
    assert abs(left() - start) < 0.01  # dragged back: the plot shrinks again


def test_fit_to_figure_button(window):
    w = window
    acts = w.nav_toolbar.actions()
    zoom = w.nav_toolbar._actions["zoom"]
    assert acts.index(w.act_fit) == acts.index(zoom) + 1  # right after Zoom
    s = w.spec.style
    s.plot_rect = [0.3, 0.3, 0.3, 0.3]
    s.title_xy = [1.05, 1.1]  # dragged off the top-right corner
    w.spec.elements.legend_xy = [-0.2, 0.5]
    w.render()
    w.canvas.draw()
    w.act_fit.trigger()
    w.canvas.draw()
    assert s.plot_rect is None
    fig = w.figure.bbox
    for target in ("title", "legend"):
        box = w.selection.bbox(target)
        assert box.x0 >= fig.x0 - 1 and box.x1 <= fig.x1 + 1
        assert box.y0 >= fig.y0 - 1 and box.y1 <= fig.y1 + 1
    plot = w.figure.axes[0].get_window_extent(w.figure.canvas.get_renderer())
    assert not plot.overlaps(w.selection.bbox("title"))  # room was made for the title


def _point_label(w, dy=60.0):
    from graphsuite.chart_spec import Annotation
    df = w.registry.get(w.dataset_combo.currentText())
    col = w.spec.y[0]
    i = df[col].idxmax()
    w.spec.annotations.append(Annotation(kind="point", x=float(df[w.spec.x][i]), y=float(df[col][i]),
                                         series=col, dx=20, dy=dy, connector="arrow"))
    w.render()
    w.canvas.draw()
    return len(w.spec.annotations) - 1


def test_point_labels_stay_inside_the_chart_and_exports(window):
    import io

    from PIL import Image

    from graphsuite import plotter
    w = window
    i = _point_label(w, dy=80)
    box = w.selection.bbox(f"annotation:{i}")
    fig = w.figure.bbox
    assert box.y1 <= fig.y1 and box.x1 <= fig.x1  # the plot made room for it
    # the copied/exported picture includes the whole label
    df = w.registry.get(w.dataset_combo.currentText())
    buf = io.BytesIO()
    out = plotter.export(df, w.spec, buf, dpi=100, fmt="png")
    r = out._get_renderer()
    labels = plotter.label_artists(out)
    assert labels
    tight = out.get_tightbbox(r, bbox_extra_artists=labels)
    lab = plotter.mtransforms.Bbox.union([a.get_window_extent(r) for a in labels])
    width, height = Image.open(io.BytesIO(buf.getvalue())).size
    assert height >= tight.height * 100 / 72 - 2  # nothing of the label was cropped
    assert lab.y1 <= out.bbox.y1 + 1


def test_point_circle_is_an_editable_shape(window):
    w = window
    i = _point_label(w)
    ring = f"annotation:{i}:ring"
    box = w.selection.bbox(ring)
    assert box is not None
    from graphsuite import plotter
    assert plotter.hit_test(w.figure, *center(box)) == ring
    _event(w, "button_press_event", *center(box))
    _event(w, "button_release_event", *center(box))
    assert w.selection.target == ring and len(overlay(w)) == 9
    assert not w.selection.movable(ring) and w.selection.resizable(ring)
    hx, hy = w.selection._handle_points(box, 2)["tr"]
    drag(w, (hx, hy), (hx + 20, hy + 20))
    a = w.spec.annotations[i]
    assert a.ring_size and a.ring_size > w.spec.style.font_size * 0.7
    bigger = w.selection.bbox(ring)
    assert abs(center(bigger)[0] - center(box)[0]) < 2  # grows around the point
    assert w.selection.has_custom_layout(ring)
    w.selection.reset_layout(ring)
    assert a.ring_size is None
    menu = w.graph_context_menu(ring)
    assert any(act.text() == "Circle Line Width" for act in menu.actions())
    w._selected_target = ring
    assert w.delete_element(ring)
    assert a in w.spec.annotations and a.ring is False  # only the circle goes


def test_graph_canvas_shows_the_chart_at_its_real_size(window):
    w = window
    w.show()
    QApplication.processEvents()
    s = w.spec.style
    assert tuple(w.figure.get_size_inches()) == pytest.approx((s.figure_width_in, s.figure_height_in), abs=0.02)
    s.figure_width_in, s.figure_height_in = 5.0, 5.0
    w.render()
    QApplication.processEvents()
    assert abs(w.canvas.width() - w.canvas.height()) <= 2  # the canvas keeps the chart's shape
    assert tuple(w.figure.get_size_inches()) == pytest.approx((5.0, 5.0), abs=0.02)
    w.hide()  # closing a hidden window doesn't ask to save


def _ctrl_click(w, xy):
    MouseEvent("button_press_event", w.canvas, *xy, MouseButton.LEFT, key="control")._process()
    MouseEvent("button_release_event", w.canvas, *xy, MouseButton.LEFT, key="control")._process()
    w.canvas.draw()


def _visible_labels(pane):
    from PyQt6.QtWidgets import QCheckBox, QFormLayout, QLabel
    out = []
    for sec in pane._sections.values():  # noqa: SLF001
        if sec.isHidden():
            continue
        form = sec.form
        for row in range(form.rowCount()):
            if not form.isRowVisible(row):
                continue
            lab = form.itemAt(row, QFormLayout.ItemRole.LabelRole)
            field = form.itemAt(row, QFormLayout.ItemRole.FieldRole) or form.itemAt(
                row, QFormLayout.ItemRole.SpanningRole)
            if lab is not None and isinstance(lab.widget(), QLabel):
                out.append(lab.widget().text())
            elif field is not None and isinstance(field.widget(), QCheckBox):
                out.append(field.widget().text())
    return out


def test_ctrl_click_selects_both_axis_titles_and_formats_them_together(window):
    from PyQt6.QtWidgets import QCheckBox
    w = window
    w.spec.style.xlabel, w.spec.style.ylabel = "Time", "Signal"
    w.render()
    w.canvas.draw()
    w.format_dock.show()
    _event(w, "button_press_event", *center(w.selection.bbox("axis_title_x")))
    _event(w, "button_release_event", *center(w.selection.bbox("axis_title_x")))
    _ctrl_click(w, center(w.selection.bbox("axis_title_y")))
    assert w.selection.all_targets() == ["axis_title_x", "axis_title_y"]
    pane = w.format_pane
    assert pane.title.text() == "Format 2 Elements"
    labels = _visible_labels(pane)
    assert "Bold" in labels and "Size" in labels and "Color" in labels
    assert "Text" not in labels  # what each title says stays its own
    bold = [c for c in pane.findChildren(QCheckBox) if c.text() == "Bold" and c.isVisibleTo(pane)][0]
    bold.setChecked(True)
    assert w.spec.style.xlabel_bold and w.spec.style.ylabel_bold
    w.undo()  # one change, one undo step
    assert not w.spec.style.xlabel_bold and not w.spec.style.ylabel_bold

    _ctrl_click(w, center(w.selection.bbox("axis_title_y")))  # Ctrl+click again: out
    assert w.selection.all_targets() == ["axis_title_x"]
    assert pane.title.text() == "Format Axis Title"


def test_ctrl_click_two_point_labels_and_delete_both(window):
    from graphsuite.chart_spec import Annotation
    w = window
    w.spec.annotations += [Annotation(kind="point", x=60, y=74.8, series="S1"),
                           Annotation(kind="point", x=120, y=86.5, series="S2"),
                           Annotation(kind="text", x=0.1, y=0.9, coords="figure", text="keep")]
    w.render()
    w.canvas.draw()
    w.format_dock.show()
    _ctrl_click(w, center(w.selection.bbox("annotation:0")))
    _ctrl_click(w, center(w.selection.bbox("annotation:1")))
    assert w.selection.all_targets() == ["annotation:0", "annotation:1"]
    labels = _visible_labels(w.format_pane)
    assert "Connector" in labels and "Show circle" in labels
    assert w.delete_element()
    assert [a.text for a in w.spec.annotations] == ["keep"]
    assert w.selection.all_targets() == []
