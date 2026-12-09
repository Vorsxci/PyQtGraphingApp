"""The Figure sheet: live graphs, items, undo, export and saving."""

import pytest

pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtCore import QPointF, QRectF, QSettings  # noqa: E402
from PyQt6.QtGui import QImage  # noqa: E402
from PyQt6.QtWidgets import QApplication, QToolButton  # noqa: E402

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
    w.load_path(EXAMPLES / "replicate_timecourse.csv")
    w.sheets.setCurrentIndex(w.FIGURE_SHEET)
    yield w
    w.close()


def test_live_graph_follows_edits_and_resizes(window):
    from graphsuite.figure_canvas import MM, GraphItem

    w, f = window, window.figure_tab
    item = f.add_graph(w.graphs[0].uid)
    assert isinstance(item, GraphItem) and item.svg and item.svg.lstrip().startswith(b"<?xml")
    first = item.svg
    w.sheets.setCurrentIndex(w.GRAPH_SHEET)
    w.set_chart_type("Bar/Column", "Clustered Column")
    w.sheets.setCurrentIndex(w.FIGURE_SHEET)
    assert item.svg != first  # redrawn from the edited graph
    second = item.svg
    item.set_geometry(0, 0, 60 * MM, 40 * MM)
    f._after_mouse()  # what releasing the mouse after a resize does
    assert item.svg != second and b'width="170.' in item.svg  # drawn at the new size (60 mm)

    w.data_tab.paste("999")  # data edits show too
    f.refresh_graphs()
    assert item.svg != second

    w.close_graph(0) if len(w.graphs) > 1 else None
    w.new_graph()
    w.close_graph(0)
    w.sheets.setCurrentIndex(w.FIGURE_SHEET)
    assert item.svg is None and "closed" in item.missing


def test_items_undo_and_layers(window):
    from graphsuite.figure_canvas import LineItem, ShapeItem, TextItem

    f = window.figure_tab
    t = f.add_text("Panel A", 12)
    s = f.add_shape("ellipse")
    ln = f.add_line(arrow=True)
    assert isinstance(t, TextItem) and isinstance(s, ShapeItem) and isinstance(ln, LineItem)
    assert [i.kind for i in f.items()] == ["text", "shape", "line"]
    f.scene.clearSelection()
    t.setSelected(True)
    f.restack(front=True)
    assert [i.kind for i in f.items()] == ["shape", "line", "text"]
    f.delete_selected()
    assert [i.kind for i in f.items()] == ["shape", "line"]
    window.undo()
    assert [i.kind for i in f.items()] == ["shape", "line", "text"]
    assert f.items()[-1].toPlainText() == "Panel A"
    window.redo()
    assert len(f.items()) == 2
    s2 = f.items()[0]
    s2.setSelected(True)
    f.duplicate_selected()
    assert len(f.items()) == 3


def test_resize_handles_and_aspect(window):
    from graphsuite.figure_canvas import ShapeItem

    f = window.figure_tab
    s = f.add_shape("rect")
    s.set_geometry(10, 10, 100, 50)
    s.resize_to("br", QRectF(10, 10, 100, 50), 50, 50)
    assert (s.w, s.h) == (150, 100)
    s.resize_to("tl", QRectF(10, 10, 100, 50), 20, 10)
    assert (s.pos().x(), s.pos().y(), s.w, s.h) == (30, 20, 80, 40)
    s.resize_to("br", QRectF(10, 10, 100, 50), 100, 0, keep=True)
    assert s.w / s.h == pytest.approx(2.0)
    assert isinstance(s, ShapeItem)


def test_page_presets_scale_and_crop(window):
    from graphsuite.figure_canvas import MM

    f = window.figure_tab
    f.set_page_size(100, 100)
    s = f.add_shape("rect")
    s.set_geometry(10 * MM, 10 * MM, 40 * MM, 40 * MM)
    f.set_page_size(50, 80, scale_content=True)
    assert s.w == pytest.approx(20 * MM)
    f.fit_page_to_content(margin_mm=2)
    w_mm, h_mm = f.page_size_mm()
    assert w_mm == pytest.approx(24) and h_mm == pytest.approx(24)


def test_export_png_jpg_svg(window, tmp_path):
    from graphsuite.figure_canvas import MM

    w, f = window, window.figure_tab
    f.set_page_size(100, 60)
    g = f.add_graph(w.graphs[0].uid)
    g.set_geometry(0, 0, 100 * MM, 60 * MM)
    f.add_text("A", 12).setPos(QPointF(2, 2))
    f.set_background("none")
    png = f.export(tmp_path / "fig.png", dpi=300)
    img = QImage(str(png))
    assert (img.width(), img.height()) == (round(100 / 25.4 * 300), round(60 / 25.4 * 300))
    assert img.hasAlphaChannel()
    jpg = f.export(tmp_path / "fig.jpg", dpi=150)
    assert QImage(str(jpg)).width() == round(100 / 25.4 * 150)
    svg = f.export(tmp_path / "fig.svg").read_text()
    assert 'width="100.000mm"' in svg and "<svg" not in svg[svg.find("<svg") + 4:]  # one root, no nesting
    assert svg.count('id="graph') == 1 and ">A<" in svg  # text stays text


def test_figure_saved_in_project(window, tmp_path):
    from graphsuite.main_window import MainWindow

    w, f = window, window.figure_tab
    f.set_page_size(89, 70)
    f.add_graph(w.graphs[0].uid)
    f.add_text("Hello", 9)
    assert w._write_project(tmp_path / "fig.pgs")
    w2 = MainWindow()
    try:
        w2.open_project(tmp_path / "fig.pgs")
        f2 = w2.figure_tab
        assert [i.kind for i in f2.items()] == ["graph", "text"]
        assert f2.items()[0].uid == w2.graphs[0].uid and f2.items()[0].svg
        assert f2.page_size_mm() == pytest.approx((89, 70), abs=1e-3)
        assert not f2.can_undo()
    finally:
        w2.close()


def test_align_distribute_and_nudge(window):
    f = window.figure_tab
    a, b, c = (f.add_shape("rect") for _ in range(3))
    a.set_geometry(10, 10, 20, 20)
    b.set_geometry(50, 40, 30, 10)
    c.set_geometry(200, 70, 10, 10)
    f.scene.clearSelection()
    for i in (a, b, c):
        i.setSelected(True)
    f.align("left")
    assert {i.pos().x() for i in (a, b, c)} == {10}
    f.align("bottom")
    assert {i.pos().y() + i.h for i in (a, b, c)} == {80}
    a.setPos(0, 0)
    b.setPos(10, 0)
    c.setPos(100, 0)
    f.distribute("h")  # widths 20, 30, 10 across 0..110 -> equal 25 pt gaps
    assert (a.pos().x(), b.pos().x(), c.pos().x()) == (0, 45, 100)
    f.align("hcenter", to_page=True)
    assert all(abs(f.item_rect(i).center().x() - f.page.rect().center().x()) < 1e-6 for i in (a, b, c))
    x0 = a.pos().x()
    f.nudge(10, -1)
    assert a.pos().x() == x0 + 10
    f.same_size()
    assert {(i.w, i.h) for i in (a, b, c)} == {(a.w, a.h)}


def test_layout_template_and_panel_labels(window):
    from graphsuite.figure_canvas import GraphItem, TextItem

    w, f = window, window.figure_tab
    w.new_graph()
    w.new_graph()
    w.sheets.setCurrentIndex(w.FIGURE_SHEET)
    f.set_page_size(180, 120)
    f.arrange_grid(2, 2)  # fills cells from the open graphs
    graphs = [i for i in f.items() if isinstance(i, GraphItem)]
    assert len(graphs) == 3 and all(g.svg for g in graphs)
    assert len({round(g.w, 3) for g in graphs}) == 1
    labels = f.add_panel_labels("(a)")
    assert [t.toPlainText() for t in labels] == ["(a)", "(b)", "(c)"]
    assert labels[1].pos().x() > labels[0].pos().x() and labels[2].pos().y() > labels[0].pos().y()
    f.add_panel_labels("A")  # relabelling replaces the old labels
    texts = sorted(i.toPlainText() for i in f.items() if isinstance(i, TextItem))
    assert texts == ["A", "B", "C"]
    f.remove_panel_labels()
    assert not any(isinstance(i, TextItem) for i in f.items())
    w.undo()
    assert len([i for i in f.items() if isinstance(i, TextItem) and i.panel_label]) == 3


def test_figure_context_menu_copy_paste_flip_and_arrange(window):
    from PyQt6.QtCore import QPoint

    from graphsuite.figure_canvas import ShapeItem

    f = window.figure_tab
    texts = [a.text() for a in f.toolbar.actions()] + [
        w.text() for w in f.toolbar.findChildren(QToolButton)]
    assert "Paste" not in texts and "Align" in texts and "Arrange" in texts
    assert "Bring to Front" not in texts  # now inside Arrange

    a, b, c = f.add_shape("rect"), f.add_shape("ellipse"), f.add_shape("rounded")
    f.scene.clearSelection()
    a.setSelected(True)
    f.restack_step(up=True)
    assert [i for i in f.items()] == [b, a, c]
    f.restack_step(up=False)
    assert [i for i in f.items()] == [a, b, c]

    f.flip_selected(True)
    assert a.flip_h and a.to_dict()["flip_h"] is True
    f.flip_selected(False)
    assert a.flip_v
    n = len(f.items())
    f.copy_selected()
    f.paste()
    pasted = f.selected()
    assert len(f.items()) == n + 1 and isinstance(pasted[0], ShapeItem) and pasted[0].flip_h
    f.cut_selected()
    assert len(f.items()) == n

    # right-click on an item selects it and offers item commands
    f.scene.clearSelection()
    f.view.resize(800, 600)
    f.view.centerOn(b)
    pos = f.view.mapFromScene(b.sceneBoundingRect().center())
    hit = f._content_item_at(QPoint(pos.x(), pos.y()))
    menu = f.context_menu(QPoint(pos.x(), pos.y()))
    names = [act.text() for act in menu.actions()]
    assert hit is not None and hit.isSelected() and f.selected() == [hit] and {"Cut", "Copy", "Paste", "Delete", "Arrange", "Align",
                                "Flip Horizontal", "Flip Vertical"} <= set(names)
    # on empty page: insert commands
    menu = f.context_menu(QPoint(2, 2))
    names = [act.text() for act in menu.actions()]
    assert not f.selected() and "Insert Graph" in names


def test_flipped_graph_exports_to_svg(window, tmp_path):
    f = window.figure_tab
    item = f.add_graph(window.graphs[0].uid)
    item.flip_h = True
    f.export(tmp_path / "flip.svg", dpi=72)
    assert "scale(-1 1)" in (tmp_path / "flip.svg").read_text()


def test_added_graph_looks_like_the_graph_sheet(window):
    w, f = window, window.figure_tab
    s = w.spec.style
    f.set_page_size(400, 300)  # room for the whole graph: added at its own size
    item = f.add_graph(w.graphs[0].uid)
    assert item.scale == 1.0
    assert abs(item.w - s.figure_width_in * 72) < 0.5 and abs(item.h - s.figure_height_in * 72) < 0.5
    f.set_page_size(89, 70)  # a small page: the next one is scaled down whole
    small = f.add_graph(w.graphs[0].uid)
    assert small.scale < 1.0
    assert abs(small.w / small.h - s.figure_width_in / s.figure_height_in) < 0.01
    assert item_roundtrip(small)


def item_roundtrip(item):
    from graphsuite.figure_canvas import item_from_dict
    return abs(item_from_dict(item.to_dict()).scale - item.scale) < 1e-3


def test_figure_font_toolbar_follows_text_selection(window):
    from graphsuite.figure_canvas import TextItem, item_from_dict
    w, f = window, window.figure_tab
    w.show()
    try:
        bar = f.text_bar
        assert not bar.isVisible()  # nothing selected
        f.add_text("Hello")
        texts = [i for i in f.items() if isinstance(i, TextItem)]
        f.scene.clearSelection()
        texts[0].setSelected(True)
        assert bar.isVisible() and bar.act_italic.isEnabled()
        bar.act_italic.trigger()
        bar.align_acts["center"].trigger()
        bar.act_grow.trigger()
        t = texts[0]
        assert t.italic and t.align == "center" and t.font().italic()
        again = item_from_dict(t.to_dict())
        assert again.italic and again.align == "center" and again.size == t.size
        f.scene.clearSelection()
        assert not bar.isVisible()
    finally:
        w._dirty = False
        w.hide()
