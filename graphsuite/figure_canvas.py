"""The Figure sheet: lay out graphs, images, text and shapes on a page, then export.

Everything on the page is measured in points (1/72 inch), so the page size
and font sizes are the real printed sizes.

* Graphs are **live**: each graph item names a graph by id and is redrawn
  from it (as SVG, at the item's exact size, so its fonts keep their true
  point size) whenever the graph or its data has changed.
* Graphs stay vector all the way to an SVG export; PNG/JPG exports are
  rendered from the same vectors at the chosen DPI.
* Undo/redo is per sheet, using snapshots of the layout.
"""

from __future__ import annotations

import base64
import json
import math
import re
from pathlib import Path

from PyQt6.QtCore import (
    QBuffer,
    QByteArray,
    QIODevice,
    QMimeData,
    QPointF,
    QRectF,
    QSize,
    Qt,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QFont,
    QGuiApplication,
    QImage,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPainterPathStroker,
    QPen,
    QPolygonF,
)
from PyQt6.QtSvg import QSvgGenerator, QSvgRenderer
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGraphicsItem,
    QGraphicsObject,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsTextItem,
    QGraphicsView,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .icons import set_icon
from .text_toolbar import Prop, TextToolbar
from .widgets import ColorButton, checkerboard, put_picture_on_mime

MM = 72 / 25.4  # points per millimetre
MAX_UNDO = 60
HANDLE_PX = 7

# name -> (width mm, height mm)
PAGE_PRESETS: dict[str, tuple[float, float]] = {
    "Single column (89 mm)": (89, 70),
    "1.5 column (120 mm)": (120, 90),
    "Double column (183 mm)": (183, 120),
    "Square (100 mm)": (100, 100),
    "A4 portrait": (210, 297),
    "US Letter portrait": (215.9, 279.4),
    "Slide 16:9": (338.7, 190.5),
}


# ----------------------------------------------------------------------
# Scene, page and view
# ----------------------------------------------------------------------

class FigureScene(QGraphicsScene):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.px = 1.0  # scene units per screen pixel (for handle sizes)
        self.exporting = False


class PageItem(QGraphicsRectItem):
    """The page: white (or a checkerboard when transparent) with a shadow."""

    def __init__(self) -> None:
        super().__init__(0, 0, 183 * MM, 120 * MM)
        self.setZValue(-1e9)
        self.background = "#ffffff"
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

    def boundingRect(self) -> QRectF:  # noqa: N802
        return self.rect().adjusted(-2, -2, 6, 6)

    def paint(self, p: QPainter, _opt, _widget=None) -> None:
        r = self.rect()
        scene = self.scene()
        if scene is not None and scene.exporting:
            if self.background != "none":
                p.fillRect(r, QColor(self.background))
            return
        p.fillRect(r.translated(3, 3), QColor(0, 0, 0, 50))
        if self.background == "none":
            p.fillRect(r, QBrush(checkerboard(16, 8)))
        else:
            p.fillRect(r, QColor(self.background))
        p.setPen(QPen(QColor("#9a9a9a"), 0))
        p.drawRect(r)


class FigureView(QGraphicsView):
    released = pyqtSignal()
    filesDropped = pyqtSignal(list)
    menuRequested = pyqtSignal(object, object)  # view pos, global pos

    def __init__(self, scene: FigureScene) -> None:
        super().__init__(scene)
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
                            | QPainter.RenderHint.TextAntialiasing)
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setBackgroundBrush(QColor("#d6d6d6"))
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setAcceptDrops(True)

    def set_zoom(self, factor: float) -> None:
        factor = max(0.05, min(factor, 20.0))
        self.resetTransform()
        self.scale(factor, factor)
        self.scene().px = 1 / factor
        self.scene().update()

    def zoom(self) -> float:
        return self.transform().m11()

    def zoom_fit(self, rect: QRectF) -> None:
        vp = self.viewport().rect()
        if rect.isEmpty() or vp.width() < 20:
            return
        f = 0.94 * min(vp.width() / rect.width(), vp.height() / rect.height())
        self.set_zoom(f)
        self.centerOn(rect.center())

    def contextMenuEvent(self, e) -> None:  # noqa: N802
        item = self.itemAt(e.pos())
        if isinstance(item, TextItem) and item.textInteractionFlags() != Qt.TextInteractionFlag.NoTextInteraction:
            super().contextMenuEvent(e)  # typing in a text box: its own Cut/Copy/Paste menu
            return
        self.menuRequested.emit(e.pos(), e.globalPos())

    def wheelEvent(self, e) -> None:  # noqa: N802
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.set_zoom(self.zoom() * (1.15 if e.angleDelta().y() > 0 else 1 / 1.15))
        else:
            super().wheelEvent(e)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        super().mouseReleaseEvent(e)
        self.released.emit()

    nudged = pyqtSignal(float, float)

    def keyPressEvent(self, e) -> None:  # noqa: N802
        focus = self.scene().focusItem()
        editing = isinstance(focus, QGraphicsTextItem) and \
            focus.textInteractionFlags() != Qt.TextInteractionFlag.NoTextInteraction
        step = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0),
                Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1)}.get(e.key())
        if step and not editing and self.scene().selectedItems():
            n = 10.0 if e.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1.0
            self.nudged.emit(step[0] * n, step[1] * n)  # points: 1 pt, or 10 pt with Shift
            return
        super().keyPressEvent(e)

    def dragEnterEvent(self, e) -> None:  # noqa: N802
        if e.mimeData().hasUrls() or e.mimeData().hasImage():
            e.acceptProposedAction()

    dragMoveEvent = dragEnterEvent

    def dropEvent(self, e) -> None:  # noqa: N802
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.filesDropped.emit(paths)
            e.acceptProposedAction()


# ----------------------------------------------------------------------
# Items
# ----------------------------------------------------------------------

def _qcolor(c: str | None) -> QColor:
    return QColor(0, 0, 0, 0) if c in (None, "none") else QColor(c)


class BoxItem(QGraphicsObject):
    """A movable box with eight resize handles (Shift keeps the proportions)."""

    kind = "box"
    keep_aspect = False

    def __init__(self, w: float = 100, h: float = 70) -> None:
        super().__init__()
        self.w, self.h = float(w), float(h)
        self.flip_h = self.flip_v = False
        self._drag = None
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsMovable
                      | QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
                      | QGraphicsItem.GraphicsItemFlag.ItemIsFocusable)
        self.setAcceptHoverEvents(True)

    # geometry ---------------------------------------------------------
    def rect(self) -> QRectF:
        return QRectF(0, 0, self.w, self.h)

    def _hs(self) -> float:
        return HANDLE_PX * (self.scene().px if self.scene() else 1.0)

    def boundingRect(self) -> QRectF:  # noqa: N802
        m = self._hs()
        return self.rect().adjusted(-m, -m, m, m)

    def set_geometry(self, x: float, y: float, w: float, h: float) -> None:
        self.prepareGeometryChange()
        self.setPos(x, y)
        self.w, self.h = max(2.0, w), max(2.0, h)
        self.update()

    def handles(self) -> dict[str, QPointF]:
        w, h = self.w, self.h
        return {"tl": QPointF(0, 0), "t": QPointF(w / 2, 0), "tr": QPointF(w, 0),
                "r": QPointF(w, h / 2), "br": QPointF(w, h), "b": QPointF(w / 2, h),
                "bl": QPointF(0, h), "l": QPointF(0, h / 2)}

    def zone_at(self, pos: QPointF) -> str | None:
        hs = self._hs()
        for zone, pt in self.handles().items():
            if abs(pos.x() - pt.x()) <= hs and abs(pos.y() - pt.y()) <= hs:
                return zone
        return None

    # painting ---------------------------------------------------------
    def paint_content(self, p: QPainter, r: QRectF) -> None:
        raise NotImplementedError

    def paint(self, p: QPainter, _opt, _widget=None) -> None:
        if self.flip_h or self.flip_v:
            p.save()
            c = self.rect().center()
            p.translate(c)
            p.scale(-1 if self.flip_h else 1, -1 if self.flip_v else 1)
            p.translate(-c)
            self.paint_content(p, self.rect())
            p.restore()
        else:
            self.paint_content(p, self.rect())
        scene = self.scene()
        if self.isSelected() and not (scene and scene.exporting):
            px = scene.px if scene else 1.0
            pen = QPen(QColor("#1a73e8"), 1.2 * px, Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(self.rect())
            s = self._hs() * 0.8
            p.setPen(QPen(QColor("#1a73e8"), 1.2 * px))
            p.setBrush(QColor("white"))
            for pt in self.handles().values():
                p.drawRect(QRectF(pt.x() - s / 2, pt.y() - s / 2, s, s))

    # mouse ------------------------------------------------------------
    _CURSORS = {"tl": Qt.CursorShape.SizeFDiagCursor, "br": Qt.CursorShape.SizeFDiagCursor,
                "tr": Qt.CursorShape.SizeBDiagCursor, "bl": Qt.CursorShape.SizeBDiagCursor,
                "t": Qt.CursorShape.SizeVerCursor, "b": Qt.CursorShape.SizeVerCursor,
                "l": Qt.CursorShape.SizeHorCursor, "r": Qt.CursorShape.SizeHorCursor}

    def hoverMoveEvent(self, e) -> None:  # noqa: N802
        zone = self.zone_at(e.pos()) if self.isSelected() else None
        self.setCursor(self._CURSORS.get(zone, Qt.CursorShape.SizeAllCursor))
        super().hoverMoveEvent(e)

    def mousePressEvent(self, e) -> None:  # noqa: N802
        zone = self.zone_at(e.pos()) if self.isSelected() else None
        if zone and e.button() == Qt.MouseButton.LeftButton:
            self._drag = (zone, e.scenePos(), QRectF(self.pos().x(), self.pos().y(), self.w, self.h))
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        if self._drag is None:
            super().mouseMoveEvent(e)
            return
        zone, start, r0 = self._drag
        d = e.scenePos() - start
        self.resize_to(zone, r0, d.x(), d.y(),
                       keep=self.keep_aspect != bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier))

    def resize_to(self, zone: str, r0: QRectF, dx: float, dy: float, keep: bool = False) -> None:
        r = QRectF(r0)
        if "l" in zone:
            r.setLeft(min(r0.left() + dx, r0.right() - 4))
        if "r" in zone:
            r.setRight(max(r0.right() + dx, r0.left() + 4))
        if "t" in zone:
            r.setTop(min(r0.top() + dy, r0.bottom() - 4))
        if "b" in zone:
            r.setBottom(max(r0.bottom() + dy, r0.top() + 4))
        if keep and len(zone) == 2 and r0.height() > 0:
            aspect = r0.width() / r0.height()
            if r.width() / max(r.height(), 1e-6) > aspect:
                w = r.height() * aspect
                r.setLeft(r.right() - w) if "l" in zone else r.setWidth(w)
            else:
                h = r.width() / aspect
                r.setTop(r.bottom() - h) if "t" in zone else r.setHeight(h)
        self.set_geometry(r.x(), r.y(), r.width(), r.height())

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if self._drag is not None:
            self._drag = None
            e.accept()
            return
        super().mouseReleaseEvent(e)

    # data -------------------------------------------------------------
    def base_dict(self) -> dict:
        d = {"type": self.kind, "x": round(self.pos().x(), 3), "y": round(self.pos().y(), 3),
             "w": round(self.w, 3), "h": round(self.h, 3)}
        if self.flip_h:
            d["flip_h"] = True
        if self.flip_v:
            d["flip_v"] = True
        return d


class GraphItem(BoxItem):
    """A live graph, drawn from SVG so it stays sharp and vector."""

    kind = "graph"

    def __init__(self, uid: str, w: float = 260, h: float = 170, scale: float = 1.0) -> None:
        super().__init__(w, h)
        self.uid = uid
        # The graph is drawn at (w, h) / scale and shrunk by ``scale``: added at
        # its own size it looks exactly as on the Graph sheet, and when the page
        # is too small for it, it is scaled down whole instead of re-flowed.
        self.scale = max(0.05, float(scale))
        self.svg: bytes | None = None
        self.render_key = None
        self._renderer: QSvgRenderer | None = None
        self.missing = ""
        # Drawing the SVG is the slow part: cache it at screen resolution
        # (turned off while exporting so exports use the vectors).
        self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)

    def set_svg(self, svg: bytes | None, key=None, missing: str = "") -> None:
        self.svg = svg
        self.render_key = key
        self.missing = missing
        self._renderer = QSvgRenderer(QByteArray(svg)) if svg else None
        self.update()

    def paint_content(self, p: QPainter, r: QRectF) -> None:
        if self._renderer is not None and self._renderer.isValid():
            self._renderer.render(p, r)
            return
        scene = self.scene()
        if scene is not None and scene.exporting:
            return
        p.fillRect(r, QColor("#f4f4f4"))
        p.setPen(QPen(QColor("#999999"), 0, Qt.PenStyle.DashLine))
        p.drawRect(r)
        p.drawText(r.adjusted(6, 6, -6, -6),
                   int(Qt.AlignmentFlag.AlignCenter) | int(Qt.TextFlag.TextWordWrap),
                   self.missing or "Graph")

    def to_dict(self) -> dict:
        return {**self.base_dict(), "graph": self.uid, "scale": round(self.scale, 4)}


class ImageItem(BoxItem):
    kind = "image"
    keep_aspect = True

    def __init__(self, data: bytes, w: float | None = None, h: float | None = None) -> None:
        self.data = data  # the original file bytes (PNG/JPG/...)
        self.image = QImage.fromData(data)
        if w is None or h is None:
            iw, ih = max(1, self.image.width()), max(1, self.image.height())
            scale = min(1.0, 220 / iw, 220 / ih)  # start small enough to fit
            w, h = iw * scale, ih * scale
        super().__init__(w, h)

    def paint_content(self, p: QPainter, r: QRectF) -> None:
        if self.image.isNull():
            p.fillRect(r, QColor("#fde"))
            return
        p.drawImage(r, self.image)

    def to_dict(self) -> dict:
        return {**self.base_dict(), "data": base64.b64encode(self.data).decode("ascii")}


class ShapeItem(BoxItem):
    kind = "shape"

    def __init__(self, shape: str = "rect", w: float = 120, h: float = 80) -> None:
        super().__init__(w, h)
        self.shape_kind = shape  # rect | ellipse | rounded
        self.fill = "none"
        self.stroke = "#000000"
        self.stroke_width = 1.0

    def paint_content(self, p: QPainter, r: QRectF) -> None:
        pen = QPen(_qcolor(self.stroke), self.stroke_width) if self.stroke not in (None, "none") \
            else QPen(Qt.PenStyle.NoPen)
        pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        p.setPen(pen)
        p.setBrush(QBrush(_qcolor(self.fill)) if self.fill not in (None, "none") else Qt.BrushStyle.NoBrush)
        inset = r.adjusted(self.stroke_width / 2, self.stroke_width / 2,
                           -self.stroke_width / 2, -self.stroke_width / 2)
        if self.shape_kind == "ellipse":
            p.drawEllipse(inset)
        elif self.shape_kind == "rounded":
            rad = min(inset.width(), inset.height()) * 0.15
            p.drawRoundedRect(inset, rad, rad)
        else:
            p.drawRect(inset)

    def to_dict(self) -> dict:
        return {**self.base_dict(), "shape": self.shape_kind, "fill": self.fill,
                "stroke": self.stroke, "stroke_width": self.stroke_width}


class LineItem(QGraphicsObject):
    """A line or arrow with a handle at each end."""

    kind = "line"

    def __init__(self, x1=0.0, y1=0.0, x2=120.0, y2=0.0, arrow: bool = False) -> None:
        super().__init__()
        self.p1, self.p2 = QPointF(x1, y1), QPointF(x2, y2)
        self.arrow = arrow
        self.stroke = "#000000"
        self.stroke_width = 1.25
        self._drag = None
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsMovable
                      | QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
                      | QGraphicsItem.GraphicsItemFlag.ItemIsFocusable)
        self.setAcceptHoverEvents(True)

    def _hs(self) -> float:
        return HANDLE_PX * (self.scene().px if self.scene() else 1.0)

    def _head(self) -> float:
        return 3.5 * self.stroke_width + 3

    def boundingRect(self) -> QRectF:  # noqa: N802
        m = max(self._hs(), self._head()) + self.stroke_width
        return QRectF(self.p1, self.p2).normalized().adjusted(-m, -m, m, m)

    def shape(self) -> QPainterPath:
        path = QPainterPath(self.p1)
        path.lineTo(self.p2)
        st = QPainterPathStroker()
        st.setWidth(max(self.stroke_width, 2 * self._hs()))
        return st.createStroke(path)

    def paint(self, p: QPainter, _opt, _widget=None) -> None:
        color = _qcolor(self.stroke)
        pen = QPen(color, self.stroke_width)
        pen.setCapStyle(Qt.PenCapStyle.FlatCap if self.arrow else Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        end = QPointF(self.p2)
        dx, dy = self.p2.x() - self.p1.x(), self.p2.y() - self.p1.y()
        length = math.hypot(dx, dy) or 1.0
        ux, uy = dx / length, dy / length
        if self.arrow:
            hl = self._head()
            end = QPointF(self.p2.x() - ux * hl * 0.8, self.p2.y() - uy * hl * 0.8)
        p.drawLine(self.p1, end)
        if self.arrow:
            hl, hw = self._head(), self._head() * 0.45
            base = QPointF(self.p2.x() - ux * hl, self.p2.y() - uy * hl)
            tri = QPolygonF([self.p2, QPointF(base.x() - uy * hw, base.y() + ux * hw),
                             QPointF(base.x() + uy * hw, base.y() - ux * hw)])
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawPolygon(tri)
        scene = self.scene()
        if self.isSelected() and not (scene and scene.exporting):
            s = self._hs() * 0.8
            p.setPen(QPen(QColor("#1a73e8"), 1.2 * (scene.px if scene else 1)))
            p.setBrush(QColor("white"))
            for pt in (self.p1, self.p2):
                p.drawEllipse(QRectF(pt.x() - s / 2, pt.y() - s / 2, s, s))

    def _end_at(self, pos: QPointF) -> str | None:
        hs = self._hs()
        for name, pt in (("p1", self.p1), ("p2", self.p2)):
            if abs(pos.x() - pt.x()) <= hs and abs(pos.y() - pt.y()) <= hs:
                return name
        return None

    def hoverMoveEvent(self, e) -> None:  # noqa: N802
        end = self._end_at(e.pos()) if self.isSelected() else None
        self.setCursor(Qt.CursorShape.CrossCursor if end else Qt.CursorShape.SizeAllCursor)
        super().hoverMoveEvent(e)

    def mousePressEvent(self, e) -> None:  # noqa: N802
        end = self._end_at(e.pos()) if self.isSelected() else None
        if end and e.button() == Qt.MouseButton.LeftButton:
            self._drag = end
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        if self._drag is None:
            super().mouseMoveEvent(e)
            return
        pt = e.pos()
        other = self.p1 if self._drag == "p2" else self.p2
        if e.modifiers() & Qt.KeyboardModifier.ShiftModifier:  # snap to 45°
            dx, dy = pt.x() - other.x(), pt.y() - other.y()
            ang = round(math.atan2(dy, dx) / (math.pi / 4)) * (math.pi / 4)
            r = math.hypot(dx, dy)
            pt = QPointF(other.x() + r * math.cos(ang), other.y() + r * math.sin(ang))
        self.set_end(self._drag, pt)

    def set_end(self, which: str, pt: QPointF) -> None:
        self.prepareGeometryChange()
        setattr(self, which, QPointF(pt))
        self.update()

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if self._drag is not None:
            self._drag = None
            e.accept()
            return
        super().mouseReleaseEvent(e)

    def to_dict(self) -> dict:
        o = self.pos()
        return {"type": "line", "x1": round(o.x() + self.p1.x(), 3), "y1": round(o.y() + self.p1.y(), 3),
                "x2": round(o.x() + self.p2.x(), 3), "y2": round(o.y() + self.p2.y(), 3),
                "arrow": self.arrow, "stroke": self.stroke, "stroke_width": self.stroke_width}


class TextItem(QGraphicsTextItem):
    """Text you can type straight onto the page (double-click to edit)."""

    kind = "text"
    editingFinished = pyqtSignal()

    def __init__(self, text: str = "Text", size: float = 10.0) -> None:
        super().__init__(text)
        self.color = "#000000"
        self.size = size
        self.bold = False
        self.italic = False
        self.align = "left"  # left | center | right (within the text's width)
        self.family = "Arial"
        self.panel_label = False  # made by "Panel Labels"; replaced when relabelling
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsMovable
                      | QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
                      | QGraphicsItem.GraphicsItemFlag.ItemIsFocusable)
        self.apply_style()

    def apply_style(self) -> None:
        f = QFont(self.family)
        # Scene units are points; Qt lays text out at the screen's logical DPI,
        # so convert to keep ``size`` the printed point size.
        f.setPointSizeF(self.size * 72 / _layout_dpi())
        f.setBold(self.bold)
        f.setItalic(self.italic)
        self.setFont(f)
        self.setDefaultTextColor(QColor(self.color))
        doc = self.document()
        doc.setDocumentMargin(1.0)
        opt = doc.defaultTextOption()
        opt.setAlignment({"center": Qt.AlignmentFlag.AlignHCenter,
                          "right": Qt.AlignmentFlag.AlignRight}.get(self.align, Qt.AlignmentFlag.AlignLeft))
        doc.setDefaultTextOption(opt)

    def start_editing(self) -> None:
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextEditorInteraction)
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        cur = self.textCursor()
        cur.select(cur.SelectionType.Document)
        self.setTextCursor(cur)

    def mouseDoubleClickEvent(self, e) -> None:  # noqa: N802
        if self.textInteractionFlags() == Qt.TextInteractionFlag.NoTextInteraction:
            self.start_editing()
            return
        super().mouseDoubleClickEvent(e)

    def focusOutEvent(self, e) -> None:  # noqa: N802
        super().focusOutEvent(e)
        if self.textInteractionFlags() != Qt.TextInteractionFlag.NoTextInteraction:
            self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
            cur = self.textCursor()
            cur.clearSelection()
            self.setTextCursor(cur)
            self.editingFinished.emit()

    def paint(self, p, opt, widget=None) -> None:
        from PyQt6.QtWidgets import QStyle
        scene = self.scene()
        if scene is not None and scene.exporting:
            opt.state &= ~QStyle.StateFlag.State_Selected
            opt.state &= ~QStyle.StateFlag.State_HasFocus
        super().paint(p, opt, widget)

    def to_dict(self) -> dict:
        return {"type": "text", "x": round(self.pos().x(), 3), "y": round(self.pos().y(), 3),
                "text": self.toPlainText(), "size": self.size, "color": self.color,
                "bold": self.bold, "italic": self.italic, "align": self.align, "family": self.family,
                "width": round(self.textWidth(), 3), "panel_label": self.panel_label}


PANEL_STYLES = ("A", "a", "(A)", "(a)", "A.", "a)")


def _panel_text(style: str, n: int) -> str:
    letter = chr(ord("A") + n % 26) * (n // 26 + 1)
    letter = letter if any(c == "A" for c in style) else letter.lower()
    return style.replace("A", letter).replace("a", letter)


def _layout_dpi() -> float:
    screen = QGuiApplication.primaryScreen()
    return screen.logicalDotsPerInchY() if screen else 96.0


def item_from_dict(d: dict):
    t = d.get("type")
    if t == "graph":
        item = GraphItem(d.get("graph", ""), d["w"], d["h"], d.get("scale", 1.0))
    elif t == "image":
        item = ImageItem(base64.b64decode(d["data"]), d["w"], d["h"])
    elif t == "shape":
        item = ShapeItem(d.get("shape", "rect"), d["w"], d["h"])
        item.fill = d.get("fill", "none")
        item.stroke = d.get("stroke", "#000000")
        item.stroke_width = float(d.get("stroke_width", 1.0))
    elif t == "line":
        x1, y1 = d["x1"], d["y1"]
        item = LineItem(0, 0, d["x2"] - x1, d["y2"] - y1, bool(d.get("arrow")))
        item.setPos(x1, y1)
        item.stroke = d.get("stroke", "#000000")
        item.stroke_width = float(d.get("stroke_width", 1.25))
        return item
    elif t == "text":
        item = TextItem(d.get("text", ""), float(d.get("size", 10)))
        item.color = d.get("color", "#000000")
        item.bold = bool(d.get("bold"))
        item.italic = bool(d.get("italic"))
        item.align = d.get("align", "left")
        item.family = d.get("family", "Arial")
        item.panel_label = bool(d.get("panel_label"))
        item.apply_style()
        if d.get("width", -1) and d.get("width", -1) > 0:
            item.setTextWidth(d["width"])
        item.setPos(d["x"], d["y"])
        return item
    else:
        return None
    item.setPos(d["x"], d["y"])
    item.flip_h, item.flip_v = bool(d.get("flip_h")), bool(d.get("flip_v"))
    return item


# ----------------------------------------------------------------------
# The sheet
# ----------------------------------------------------------------------

class FigureTab(QWidget):
    """Toolbar + page view + format panel."""

    changed = pyqtSignal()  # the layout changed (for "unsaved changes")
    undoChanged = pyqtSignal()
    status = pyqtSignal(str)
    editGraph = pyqtSignal(str)  # graph id

    def __init__(self, provider, parent=None) -> None:
        """``provider`` supplies graphs: ``graphs() -> [(id, name)]``,
        ``graph_token(id) -> str | None`` (changes when the graph or its data
        does) and ``render_svg(id, w_pt, h_pt) -> bytes``."""
        super().__init__(parent)
        self.provider = provider
        self.scene = FigureScene(self)
        self.page = PageItem()
        self.scene.addItem(self.page)
        self.view = FigureView(self.scene)
        self.view.released.connect(self._after_mouse)
        self.view.filesDropped.connect(self._files_dropped)
        self.view.nudged.connect(self.nudge)
        self.scene.selectionChanged.connect(self._rebuild_panel)
        self._undo: list[dict] = []
        self._redo: list[dict] = []
        self._loading = False

        self._build_toolbar()
        self.view.menuRequested.connect(lambda pos, gpos: self.context_menu(pos).exec(gpos))
        self.panel_host = QScrollArea()
        self.panel_host.setWidgetResizable(True)
        self.panel_host.setMinimumWidth(290)
        self.panel_host.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(self.view)
        split.addWidget(self.panel_host)
        split.setStretchFactor(0, 1)
        split.setSizes([900, 320])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.toolbar)
        lay.addWidget(split, 1)

        for keys, slot in ((QKeySequence.StandardKey.Delete, self.delete_selected),
                           (QKeySequence("Backspace"), self.delete_selected),
                           (QKeySequence.StandardKey.Paste, self.paste),
                           (QKeySequence.StandardKey.Copy, self.copy_selected),
                           (QKeySequence.StandardKey.Cut, self.cut_selected),
                           (QKeySequence("Ctrl+D"), self.duplicate_selected),
                           (QKeySequence.StandardKey.SelectAll, self.select_all)):
            a = QAction(self)
            a.setShortcut(keys)
            a.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            a.triggered.connect(lambda _=False, s=slot: self._shortcut(s))
            self.view.addAction(a)
        self._last = self.to_dict()
        self._rebuild_panel()

    # ------------------------------------------------------------------
    # Toolbar
    # ------------------------------------------------------------------

    def _build_toolbar(self) -> None:
        self.text_bar = TextToolbar(self._text_bar_changed)  # shown while text is selected
        tb = self.toolbar = QToolBar("Figure")
        tb.setObjectName("FigureToolbar")
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        tb.setIconSize(QSize(20, 20))
        self.graph_button = QToolButton()
        self.graph_button.setText("Insert Graph")
        set_icon(self.graph_button, "chart_multiple")
        self.graph_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.graph_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.graph_menu = QMenu(self)
        self.graph_menu.aboutToShow.connect(self._fill_graph_menu)
        self.graph_button.setMenu(self.graph_menu)
        tb.addWidget(self.graph_button)
        set_icon(tb.addAction("Image…", self.insert_image_dialog), "image_add")
        set_icon(tb.addAction("Text", lambda: self.add_text()), "text_add_t")
        shapes = QToolButton()
        shapes.setText("Shapes")
        set_icon(shapes, "shapes")
        shapes.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        shapes.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        m = QMenu(self)
        m.addAction("Rectangle", lambda: self.add_shape("rect"))
        m.addAction("Rounded Rectangle", lambda: self.add_shape("rounded"))
        m.addAction("Ellipse", lambda: self.add_shape("ellipse"))
        m.addAction("Line", lambda: self.add_line(arrow=False))
        m.addAction("Arrow", lambda: self.add_line(arrow=True))
        shapes.setMenu(m)
        tb.addWidget(shapes)
        tb.addSeparator()
        align = QToolButton()
        align.setText("Align")
        set_icon(align, "align_left")
        align.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        align.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.act_align_page = QAction("Align to Page", self, checkable=True)
        self.act_align_page.setToolTip("Align to the page instead of to each other")
        align.setMenu(self._align_menu())
        tb.addWidget(align)
        arrange = QToolButton()
        arrange.setText("Arrange")
        set_icon(arrange, "position_to_front")
        arrange.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        arrange.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        arrange.setMenu(self._arrange_menu())
        tb.addWidget(arrange)
        labels = QToolButton()
        labels.setText("Panel Labels")
        set_icon(labels, "text_case_title")
        labels.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        labels.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        m = QMenu(self)
        for style in PANEL_STYLES:
            m.addAction(" ".join(_panel_text(style, i) for i in range(3)) + " …",
                        lambda st=style: self.add_panel_labels(st))
        m.addSeparator()
        m.addAction("Remove Panel Labels", self.remove_panel_labels)
        labels.setMenu(m)
        tb.addWidget(labels)
        tb.addSeparator()
        set_icon(tb.addAction("Delete", self.delete_selected), "delete")
        tb.addSeparator()
        for text, tip, name, slot in (
                ("−", "Zoom out", "zoom_out", lambda: self.view.set_zoom(self.view.zoom() / 1.25)),
                ("Fit", "Fit the page in the window", "zoom_fit", self.zoom_fit),
                ("+", "Zoom in", "zoom_in", lambda: self.view.set_zoom(self.view.zoom() * 1.25))):
            act = tb.addAction(text, slot)
            act.setToolTip(tip)
            set_icon(act, name)
            tb.widgetForAction(act).setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        tb.addSeparator()
        set_icon(tb.addAction("Export Figure…", self.export_dialog), "arrow_export_up")

    def _align_menu(self, parent=None) -> QMenu:
        m = QMenu("Align", parent or self)
        for label, mode in (("Align Left", "left"), ("Align Center", "hcenter"), ("Align Right", "right"),
                            (None, None), ("Align Top", "top"), ("Align Middle", "vcenter"),
                            ("Align Bottom", "bottom")):
            if label is None:
                m.addSeparator()
                continue
            m.addAction(label, lambda mode=mode: self.align(mode, self.act_align_page.isChecked()))
        m.addSeparator()
        m.addAction("Distribute Horizontally", lambda: self.distribute("h"))
        m.addAction("Distribute Vertically", lambda: self.distribute("v"))
        m.addAction("Same Size", self.same_size)
        m.addSeparator()
        m.addAction(self.act_align_page)
        m.addSeparator()
        grid = m.addMenu("Layout Template")
        for rows, cols in ((1, 1), (1, 2), (2, 1), (1, 3), (3, 1), (2, 2), (2, 3), (3, 2), (3, 3)):
            grid.addAction(f"{rows} row{'s' if rows > 1 else ''} × {cols} column{'s' if cols > 1 else ''}",
                           lambda r=rows, c=cols: self.arrange_grid(r, c))
        return m

    def _arrange_menu(self, parent=None) -> QMenu:
        m = QMenu("Arrange", parent or self)
        for text, icon_name, slot in (
                ("Bring Forward", "position_forward", lambda: self.restack_step(up=True)),
                ("Send Backward", "position_backward", lambda: self.restack_step(up=False)),
                ("Bring to Front", "position_to_front", lambda: self.restack(front=True)),
                ("Send to Back", "position_to_back", lambda: self.restack(front=False))):
            set_icon(m.addAction(text, slot), icon_name)
        return m

    def context_menu(self, view_pos) -> QMenu:
        """The right-click menu for the page position ``view_pos`` (selects what was clicked)."""
        item = self._content_item_at(view_pos)
        if item is not None and not item.isSelected():
            self.scene.clearSelection()
            item.setSelected(True)
        elif item is None:
            self.scene.clearSelection()
        sel = self.selected()
        has_sel = bool(sel)
        m = QMenu(self)
        for text, icon_name, slot, enabled in (
                ("Cut", "cut", self.cut_selected, has_sel),
                ("Copy", "copy", self.copy_selected, has_sel),
                ("Paste", "clipboard_paste", self.paste, True),
                ("Duplicate", None, self.duplicate_selected, has_sel),
                ("Delete", "delete", self.delete_selected, has_sel)):
            act = m.addAction(text, slot)
            act.setEnabled(enabled)
            if icon_name:
                set_icon(act, icon_name)
        m.addSeparator()
        m.addMenu(self._arrange_menu(m)).setEnabled(has_sel)
        m.addMenu(self._align_menu(m)).setEnabled(has_sel)
        flippable = any(isinstance(i, (BoxItem, LineItem)) for i in sel)
        for text, icon_name, horizontal in (("Flip Horizontal", "flip_horizontal", True),
                                            ("Flip Vertical", "flip_vertical", False)):
            act = m.addAction(text, lambda h=horizontal: self.flip_selected(h))
            set_icon(act, icon_name)
            act.setEnabled(flippable)
        graphs = [i for i in sel if isinstance(i, GraphItem)]
        if len(graphs) == 1 and graphs[0].svg:
            m.addSeparator()
            m.addAction("Edit This Graph", lambda: self.editGraph.emit(graphs[0].uid))
        if not has_sel:
            m.addSeparator()
            ins = m.addMenu("Insert Graph")
            for uid, name in self.provider.graphs():
                ins.addAction(name, lambda u=uid: self.add_graph(u))
            ins.setEnabled(bool(self.provider.graphs()))
            m.addAction("Image…", self.insert_image_dialog)
            m.addAction("Text", lambda: self.add_text())
            m.addAction("Fit Page to Content", self.fit_page_to_content)
        m.addSeparator()
        m.addAction("Select All", self.select_all)
        return m

    def _content_item_at(self, view_pos):
        for it in self.view.items(view_pos):
            while it.parentItem() is not None:
                it = it.parentItem()
            if isinstance(it, (BoxItem, LineItem, TextItem)):
                return it
        return None

    def _fill_graph_menu(self) -> None:
        self.graph_menu.clear()
        graphs = self.provider.graphs()
        if not graphs:
            self.graph_menu.addAction("(no graphs yet)").setEnabled(False)
        for uid, name in graphs:
            self.graph_menu.addAction(name, lambda u=uid: self.add_graph(u))

    def _shortcut(self, slot) -> None:
        focus = self.scene.focusItem()
        if isinstance(focus, TextItem) and focus.textInteractionFlags() != Qt.TextInteractionFlag.NoTextInteraction:
            return  # typing in a text box: let it handle its own keys
        slot()

    # ------------------------------------------------------------------
    # Adding items
    # ------------------------------------------------------------------

    def _place(self, item, w: float = 0, h: float = 0) -> None:
        """Put a new item near the middle of the page, staggered, and select it."""
        n = sum(1 for i in self.items())
        c = self.page.rect().center()
        off = (n % 6) * 10
        item.setPos(c.x() - w / 2 + off, c.y() - h / 2 + off)
        self.scene.addItem(item)
        item.setZValue(self._top_z() + 1)
        self.scene.clearSelection()
        item.setSelected(True)
        if isinstance(item, TextItem):
            item.editingFinished.connect(self._commit)

    def _top_z(self) -> float:
        return max((i.zValue() for i in self.items()), default=0)

    def add_graph(self, uid: str) -> GraphItem:
        names = dict(self.provider.graphs())
        pw, ph = self.page.rect().width(), self.page.rect().height()
        size = getattr(self.provider, "graph_size", None)
        w, h = size(uid) if size else (260.0, 169.0)  # its size on the Graph sheet (pt)
        # the same picture as on the Graph sheet: scaled down whole if the page is smaller
        scale = min(1.0, pw * 0.9 / w, ph * 0.9 / h)
        item = GraphItem(uid, w * scale, h * scale, scale)
        self._place(item, item.w, item.h)
        self.refresh_graphs()
        self._commit()
        self.status.emit(f'Added graph "{names.get(uid, uid)}"')
        return item

    def add_image(self, data: bytes) -> ImageItem | None:
        item = ImageItem(data)
        if item.image.isNull():
            self.status.emit("That file is not an image Qt can read")
            return None
        self._place(item, item.w, item.h)
        self._commit()
        return item

    def insert_image_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Insert image", str(Path.home()),
            "Images (*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.gif *.webp *.svg);;All files (*)")
        if path:
            self._files_dropped([path])

    def _files_dropped(self, paths: list) -> None:
        for p in paths:
            data = Path(p).read_bytes()
            if p.lower().endswith(".svg"):  # rasterise SVG images at a generous size
                r = QSvgRenderer(QByteArray(data))
                size = r.defaultSize().scaled(QSize(1600, 1600), Qt.AspectRatioMode.KeepAspectRatio)
                img = QImage(size, QImage.Format.Format_ARGB32)
                img.fill(Qt.GlobalColor.transparent)
                pt = QPainter(img)
                r.render(pt)
                pt.end()
                data = _png_bytes(img)
            self.add_image(data)

    def add_text(self, text: str = "Text", size: float = 10.0) -> TextItem:
        item = TextItem(text, size)
        r = item.boundingRect()
        self._place(item, r.width(), r.height())
        self._commit()
        return item

    def add_shape(self, shape: str = "rect") -> ShapeItem:
        item = ShapeItem(shape)
        self._place(item, item.w, item.h)
        self._commit()
        return item

    def add_line(self, arrow: bool = False) -> LineItem:
        item = LineItem(0, 0, 120, 0, arrow)
        self._place(item, 120, 0)
        self._commit()
        return item

    def paste(self) -> None:
        md = QGuiApplication.clipboard().mimeData()
        if md is None:
            return
        if md.hasFormat(self.CLIP_MIME) and self._paste_items(md.data(self.CLIP_MIME)):
            return
        if md.hasImage():
            img = QImage(md.imageData())
            if not img.isNull():
                self.add_image(_png_bytes(img))
                return
        if md.hasUrls():
            paths = [u.toLocalFile() for u in md.urls() if u.isLocalFile()]
            if paths:
                self._files_dropped(paths)
                return
        if md.hasText() and md.text().strip():
            self.add_text(md.text().strip())

    # ------------------------------------------------------------------
    # Editing items
    # ------------------------------------------------------------------

    def items(self) -> list:
        """Content items, bottom to top."""
        out = [i for i in self.scene.items()
               if isinstance(i, (BoxItem, LineItem, TextItem)) and i.parentItem() is None]
        return sorted(out, key=lambda i: i.zValue())

    def selected(self) -> list:
        return [i for i in self.items() if i.isSelected()]

    def select_all(self) -> None:
        for i in self.items():
            i.setSelected(True)

    def delete_selected(self) -> None:
        sel = self.selected()
        for i in sel:
            self.scene.removeItem(i)
        if sel:
            self._commit()

    def duplicate_selected(self) -> None:
        sel = self.selected()
        if not sel:
            return
        self.scene.clearSelection()
        for i in sel:
            d = i.to_dict()
            for k in ("x", "y", "x1", "y1", "x2", "y2"):
                if k in d:
                    d[k] += 12
            new = item_from_dict(d)
            self.scene.addItem(new)
            new.setZValue(self._top_z() + 1)
            new.setSelected(True)
            if isinstance(new, TextItem):
                new.editingFinished.connect(self._commit)
        self.refresh_graphs()
        self._commit()

    CLIP_MIME = "application/x-publigraph-figure-items"

    def copy_selected(self) -> None:
        """Copy the selection: as items (to paste here) and as a picture (for other apps)."""
        sel = self.selected()
        if not sel:
            return
        md = QMimeData()
        md.setData(self.CLIP_MIME, QByteArray(json.dumps([i.to_dict() for i in sel]).encode("utf-8")))
        rect = QRectF()
        for i in sel:
            rect = rect.united(self.item_rect(i))
        img = self._render_items(sel, rect)
        if img is not None:
            buf = QBuffer()
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            img.save(buf, "PNG")
            put_picture_on_mime(md, bytes(buf.data()))
        QGuiApplication.clipboard().setMimeData(md)
        self.status.emit(f"Copied {len(sel)} item{'s' if len(sel) != 1 else ''}")

    def cut_selected(self) -> None:
        if self.selected():
            self.copy_selected()
            self.delete_selected()

    def _render_items(self, items, rect: QRectF, scale: float = 300 / 72):
        if rect.isEmpty():
            return None
        others = [i for i in self.items() if i not in items and i.isVisible()]
        for i in others:
            i.setVisible(False)
        page_visible = self.page.isVisible()
        self.page.setVisible(False)
        was = [i.isSelected() for i in items]
        for i in items:
            i.setSelected(False)
        self.scene.exporting = True
        try:
            img = QImage(max(1, round(rect.width() * scale)), max(1, round(rect.height() * scale)),
                         QImage.Format.Format_ARGB32)
            img.fill(Qt.GlobalColor.transparent)
            p = QPainter(img)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            self.scene.render(p, QRectF(0, 0, img.width(), img.height()), rect)
            p.end()
        finally:
            self.scene.exporting = False
            for i in others:
                i.setVisible(True)
            self.page.setVisible(page_visible)
            for i, was_sel in zip(items, was):
                i.setSelected(was_sel)
        return img

    def _paste_items(self, data) -> bool:
        try:
            dicts = json.loads(bytes(data).decode("utf-8"))
        except ValueError:
            return False
        self.scene.clearSelection()
        added = 0
        for d in dicts:
            for k in ("x", "y", "x1", "y1", "x2", "y2"):
                if k in d:
                    d[k] += 12
            new = item_from_dict(d)
            if new is None:
                continue
            self.scene.addItem(new)
            new.setZValue(self._top_z() + 1)
            new.setSelected(True)
            if isinstance(new, TextItem):
                new.editingFinished.connect(self._commit)
            added += 1
        if added:
            self.refresh_graphs()
            self._commit()
        return bool(added)

    def flip_selected(self, horizontal: bool) -> None:
        changed = False
        for i in self.selected():
            if isinstance(i, BoxItem):
                if horizontal:
                    i.flip_h = not i.flip_h
                else:
                    i.flip_v = not i.flip_v
                i.update()
                changed = True
            elif isinstance(i, LineItem):
                i.prepareGeometryChange()
                if horizontal:
                    i.p1, i.p2 = QPointF(i.p2.x(), i.p1.y()), QPointF(i.p1.x(), i.p2.y())
                else:
                    i.p1, i.p2 = QPointF(i.p1.x(), i.p2.y()), QPointF(i.p2.x(), i.p1.y())
                i.update()
                changed = True
        if changed:
            self._commit()

    def restack_step(self, up: bool) -> None:
        """Bring Forward / Send Backward: move the selection one step past its neighbour."""
        sel = self.selected()
        if not sel:
            return
        order = self.items()
        steps = range(len(order) - 2, -1, -1) if up else range(1, len(order))
        for k in steps:
            j = k + 1 if up else k - 1
            if order[k] in sel and order[j] not in sel:
                order[k], order[j] = order[j], order[k]
        for z, i in enumerate(order):
            i.setZValue(z)
        self._commit()

    def restack(self, front: bool) -> None:
        sel = self.selected()
        if not sel:
            return
        items = self.items()
        rest = [i for i in items if i not in sel]
        order = rest + sel if front else sel + rest
        for z, i in enumerate(order):
            i.setZValue(z)
        self._commit()

    def _after_mouse(self) -> None:
        stale = [i for i in self.items() if isinstance(i, GraphItem)
                 and i.render_key is not None and i.render_key[1:] != (round(i.w, 1), round(i.h, 1))]
        if stale:
            self.refresh_graphs()
        self._commit()
        self._sync_geometry_fields()

    # ------------------------------------------------------------------
    # Arranging
    # ------------------------------------------------------------------

    @staticmethod
    def item_rect(i) -> QRectF:
        """The visible box of an item in page coordinates."""
        if isinstance(i, BoxItem):
            return QRectF(i.pos().x(), i.pos().y(), i.w, i.h)
        if isinstance(i, LineItem):
            return QRectF(i.pos() + i.p1, i.pos() + i.p2).normalized()
        return i.mapRectToScene(i.boundingRect())

    def nudge(self, dx: float, dy: float) -> None:
        for i in self.selected():
            i.moveBy(dx, dy)
        self._commit()
        self._sync_geometry_fields()

    def align(self, mode: str, to_page: bool = False) -> None:
        sel = self.selected()
        if not sel:
            return
        rects = [self.item_rect(i) for i in sel]
        if to_page or len(sel) == 1:
            ref = self.page.rect()
        else:
            ref = QRectF(rects[0])
            for r in rects[1:]:
                ref = ref.united(r)
        for i, r in zip(sel, rects):
            dx = dy = 0.0
            if mode == "left":
                dx = ref.left() - r.left()
            elif mode == "right":
                dx = ref.right() - r.right()
            elif mode == "hcenter":
                dx = ref.center().x() - r.center().x()
            elif mode == "top":
                dy = ref.top() - r.top()
            elif mode == "bottom":
                dy = ref.bottom() - r.bottom()
            elif mode == "vcenter":
                dy = ref.center().y() - r.center().y()
            i.moveBy(dx, dy)
        self._commit()
        self._sync_geometry_fields()

    def distribute(self, axis: str) -> None:
        """Equal gaps between three or more selected items."""
        sel = self.selected()
        if len(sel) < 3:
            self.status.emit("Select three or more items to distribute them")
            return
        horiz = axis == "h"
        pairs = sorted(((self.item_rect(i), i) for i in sel),
                       key=lambda p: p[0].left() if horiz else p[0].top())
        first, last = pairs[0][0], pairs[-1][0]
        span = (last.right() - first.left()) if horiz else (last.bottom() - first.top())
        total = sum(r.width() if horiz else r.height() for r, _ in pairs)
        gap = (span - total) / (len(pairs) - 1)
        pos = first.left() if horiz else first.top()
        for r, i in pairs:
            if horiz:
                i.moveBy(pos - r.left(), 0)
                pos += r.width() + gap
            else:
                i.moveBy(0, pos - r.top())
                pos += r.height() + gap
        self._commit()

    def same_size(self) -> None:
        """Make the selected boxes the size of the first one selected (graphs: same plot size)."""
        boxes = [i for i in self.selected() if isinstance(i, BoxItem)]
        if len(boxes) < 2:
            return
        ref = boxes[0]
        for b in boxes[1:]:
            b.set_geometry(b.pos().x(), b.pos().y(), ref.w, ref.h)
        self.refresh_graphs()
        self._commit()

    def arrange_grid(self, rows: int, cols: int, margin_mm: float = 3.0, gap_mm: float = 4.0) -> None:
        """Layout template: place the graphs (selected ones, else all) in a grid on the page.

        Missing graphs are added from the open graphs, in tab order, to fill the cells.
        """
        graphs = [i for i in self.selected() if isinstance(i, GraphItem)] or \
            [i for i in self.items() if isinstance(i, GraphItem)]
        graphs.sort(key=lambda g: (round(g.pos().y() / 20), g.pos().x()))
        used = {g.uid for g in graphs}
        for uid, _name in self.provider.graphs():
            if len(graphs) >= rows * cols:
                break
            if uid not in used:
                item = GraphItem(uid)
                self.scene.addItem(item)
                item.setZValue(self._top_z() + 1)
                graphs.append(item)
        if not graphs:
            self.status.emit("Make a graph first: the template places your graphs")
            return
        rows = max(rows, -(-len(graphs) // cols))
        page = self.page.rect()
        m, g = margin_mm * MM, gap_mm * MM
        cw = (page.width() - 2 * m - (cols - 1) * g) / cols
        ch = (page.height() - 2 * m - (rows - 1) * g) / rows
        for n, item in enumerate(graphs):
            r, c = divmod(n, cols)
            item.set_geometry(m + c * (cw + g), m + r * (ch + g), cw, ch)
        self.refresh_graphs()
        self._commit()
        self.status.emit(f"Arranged {len(graphs)} graph{'s' if len(graphs) > 1 else ''} in {rows} × {cols}")

    def remove_panel_labels(self, commit: bool = True) -> None:
        for i in self.items():
            if isinstance(i, TextItem) and i.panel_label:
                self.scene.removeItem(i)
        if commit:
            self._commit()

    def add_panel_labels(self, style: str = "A", size: float = 12.0, bold: bool = True) -> list:
        """Label each graph (A, B, C… reading order) at its top-left corner."""
        self.remove_panel_labels(commit=False)
        graphs = [i for i in self.items() if isinstance(i, GraphItem)]
        # Reading order: rows top to bottom (items within ~a third of a graph's height
        # share a row), then left to right.
        graphs.sort(key=lambda gi: gi.pos().y())
        rows: list[list] = []
        for gi in graphs:
            if rows and abs(gi.pos().y() - rows[-1][0].pos().y()) < gi.h / 3:
                rows[-1].append(gi)
            else:
                rows.append([gi])
        ordered = [gi for row in rows for gi in sorted(row, key=lambda x: x.pos().x())]
        labels = []
        for n, gi in enumerate(ordered):
            t = TextItem(_panel_text(style, n), size)
            t.bold = bold
            t.panel_label = True
            t.apply_style()
            t.setPos(gi.pos().x(), gi.pos().y())
            self.scene.addItem(t)
            t.setZValue(self._top_z() + 1)
            t.editingFinished.connect(self._commit)
            labels.append(t)
        self._commit()
        if not labels:
            self.status.emit("Insert some graphs first; each graph gets a label")
        return labels

    # ------------------------------------------------------------------
    # Graphs
    # ------------------------------------------------------------------

    def refresh_graphs(self) -> None:
        """Redraw graph items whose graph, data or size changed."""
        names = dict(self.provider.graphs())
        for item in self.items():
            if not isinstance(item, GraphItem):
                continue
            if item.uid not in names:
                item.set_svg(None, None, "This graph was closed")
                continue
            token = self.provider.graph_token(item.uid)
            key = (token, round(item.w, 1), round(item.h, 1), round(item.scale, 4))
            if key == item.render_key:
                continue
            try:
                svg = self.provider.render_svg(item.uid, item.w / item.scale, item.h / item.scale)
            except Exception as exc:  # noqa: BLE001
                item.set_svg(None, key, f'"{names[item.uid]}" can\'t be drawn:\n{exc}')
                continue
            item.set_svg(svg, key, "" if svg else f'"{names[item.uid]}" has no data')

    # ------------------------------------------------------------------
    # Page
    # ------------------------------------------------------------------

    def page_size_mm(self) -> tuple[float, float]:
        r = self.page.rect()
        return r.width() / MM, r.height() / MM

    def set_page_size(self, w_mm: float, h_mm: float, scale_content: bool = False) -> None:
        old = self.page.rect()
        new = QRectF(0, 0, max(5.0, w_mm) * MM, max(5.0, h_mm) * MM)
        if scale_content and old.width() > 0 and old.height() > 0:
            f = min(new.width() / old.width(), new.height() / old.height())
            for i in self.items():
                self._scale_item(i, f)
            self.refresh_graphs()
        self.page.prepareGeometryChange()
        self.page.setRect(new)
        self.scene.setSceneRect(new.adjusted(-400, -400, 400, 400))
        self._commit()
        self._refresh_page_panel()

    @staticmethod
    def _scale_item(i, f: float) -> None:
        if isinstance(i, BoxItem):
            i.set_geometry(i.pos().x() * f, i.pos().y() * f, i.w * f, i.h * f)
            if isinstance(i, GraphItem):
                i.scale = max(0.05, i.scale * f)  # the whole graph, text included
        elif isinstance(i, LineItem):
            i.setPos(i.pos() * f)
            i.set_end("p1", i.p1 * f)
            i.set_end("p2", i.p2 * f)
        elif isinstance(i, TextItem):
            i.setPos(i.pos() * f)
            i.size = max(1.0, i.size * f)
            i.apply_style()

    def fit_page_to_content(self, margin_mm: float = 2.0) -> None:
        """Crop (or grow) the page to the items plus a small margin."""
        items = self.items()
        if not items:
            return
        box = QRectF()
        for i in items:
            box = box.united(i.mapRectToScene(i.rect() if isinstance(i, BoxItem) else i.boundingRect()))
        m = margin_mm * MM
        dx, dy = m - box.left(), m - box.top()
        for i in items:
            i.moveBy(dx, dy)
        self.page.prepareGeometryChange()
        self.page.setRect(QRectF(0, 0, box.width() + 2 * m, box.height() + 2 * m))
        self.scene.setSceneRect(self.page.rect().adjusted(-400, -400, 400, 400))
        self._commit()
        self._refresh_page_panel()

    def _refresh_page_panel(self) -> None:
        """Show the new page size if the page settings are on screen."""
        if hasattr(self, "panel_host") and not self.selected():
            from PyQt6.QtCore import QTimer
            QTimer.singleShot(0, self._rebuild_panel)  # not while one of its own fields is signalling

    def set_background(self, color: str | None) -> None:
        self.page.background = color or "#ffffff"
        self.page.update()
        self._commit()

    def zoom_fit(self) -> None:
        self.view.zoom_fit(self.page.rect())

    # ------------------------------------------------------------------
    # Save / load / undo
    # ------------------------------------------------------------------

    def to_dict(self) -> dict:
        r = self.page.rect()
        return {"page": {"w": round(r.width(), 3), "h": round(r.height(), 3),
                         "background": self.page.background},
                "items": [i.to_dict() for i in self.items()]}

    def from_dict(self, d: dict | None, reset_history: bool = True) -> None:
        self._loading = True
        try:
            for i in self.items():
                self.scene.removeItem(i)
            d = d or {}
            page = d.get("page", {})
            self.page.prepareGeometryChange()
            self.page.setRect(QRectF(0, 0, page.get("w", 183 * MM), page.get("h", 120 * MM)))
            self.page.background = page.get("background", "#ffffff")
            self.scene.setSceneRect(self.page.rect().adjusted(-400, -400, 400, 400))
            for z, it in enumerate(d.get("items", [])):
                item = item_from_dict(it)
                if item is None:
                    continue
                self.scene.addItem(item)
                item.setZValue(z)
                if isinstance(item, TextItem):
                    item.editingFinished.connect(self._commit)
            self.refresh_graphs()
            self.page.update()
        finally:
            self._loading = False
        self._last = self.to_dict()
        if reset_history:
            self._undo.clear()
            self._redo.clear()
            self.undoChanged.emit()
        self._rebuild_panel()

    def _commit(self) -> None:
        if self._loading:
            return
        d = self.to_dict()
        if d == self._last:
            return
        self._undo.append(self._last)
        del self._undo[:-MAX_UNDO]
        self._redo.clear()
        self._last = d
        self.undoChanged.emit()
        self.changed.emit()

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> None:
        self._step(self._undo, self._redo, "Undo")

    def redo(self) -> None:
        self._step(self._redo, self._undo, "Redo")

    def _step(self, source, target, label) -> None:
        self._commit()  # keep an unfinished text edit
        if not source:
            self.status.emit(f"Nothing to {label.lower()}")
            return
        target.append(self._last)
        state = source.pop()
        self.from_dict(state, reset_history=False)
        self.undoChanged.emit()
        self.changed.emit()
        self.status.emit(f"{label} done")

    # ------------------------------------------------------------------
    # Export
    # ------------------------------------------------------------------

    def export_dialog(self) -> None:
        """Export → choose file type and DPI/quality → choose where to save."""
        from .export_dialog import ask_export

        settings = getattr(self, "settings", None)
        start = Path(settings.value("last_dir", str(Path.home())) if settings else Path.home()) / "figure"
        r = self.page.rect()
        got = ask_export(self, ["png", "jpg", "svg"], start, (r.width() / 72, r.height() / 72),
                         settings, "Export figure")
        if got is None:
            return
        path, opts = got
        try:
            out = self.export(path, dpi=opts.dpi, quality=opts.quality)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Export failed", str(exc))
            return
        self.status.emit(f"Exported {Path(out).name}")

    def export(self, path: str | Path, dpi: int = 300, quality: int = 95) -> Path:
        """Write the page to PNG (transparent if the page is), JPG or SVG."""
        path = Path(path)
        ext = path.suffix.lower()
        self.refresh_graphs()
        src = self.page.rect()
        selected = self.selected()
        self.scene.clearSelection()
        focus = self.scene.focusItem()
        if focus is not None:
            focus.clearFocus()
        self.scene.exporting = True
        old_px, self.scene.px = self.scene.px, 1.0
        graphs = [i for i in self.items() if isinstance(i, GraphItem)]
        for g in graphs:
            g.setCacheMode(QGraphicsItem.CacheMode.NoCache)
        try:
            if ext == ".svg":
                path.write_text(self._compose_svg(), encoding="utf-8")
            elif ext in (".png", ".jpg", ".jpeg"):
                w, h = round(src.width() / 72 * dpi), round(src.height() / 72 * dpi)
                img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
                jpg = ext != ".png"
                img.fill(QColor("white") if jpg else Qt.GlobalColor.transparent)
                dpm = round(dpi / 0.0254)
                img.setDotsPerMeterX(dpm)
                img.setDotsPerMeterY(dpm)
                p = QPainter(img)
                p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
                                 | QPainter.RenderHint.TextAntialiasing)
                self.scene.render(p, QRectF(0, 0, w, h), src)
                p.end()
                if jpg:
                    img = img.convertToFormat(QImage.Format.Format_RGB32)
                if not img.save(str(path), "JPG" if jpg else "PNG", quality if jpg else -1):
                    raise OSError(f"Could not write {path}")
            else:
                raise ValueError("Export as .png, .jpg or .svg")
        finally:
            self.scene.exporting = False
            self.scene.px = old_px
            for g in graphs:
                g.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)
            for i in selected:
                i.setSelected(True)
        return path

    def _compose_svg(self) -> str:
        """One SVG for the page: graphs are embedded as matplotlib's own SVG
        (clean vectors), everything else is drawn by Qt, in stacking order."""
        src = self.page.rect()
        W, H = src.width(), src.height()
        out = ['<?xml version="1.0" encoding="UTF-8" standalone="no"?>',
               f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
               f'version="1.1" width="{W / MM:.3f}mm" height="{H / MM:.3f}mm" viewBox="0 0 {W:.3f} {H:.3f}">',
               "<title>PubliGraph Studio figure</title>"]
        if self.page.background != "none":
            out.append(f'<rect x="0" y="0" width="{W:.3f}" height="{H:.3f}" fill="{self.page.background}"/>')
        items = self.items()
        for n, item in enumerate(items):
            if isinstance(item, GraphItem):
                if item.svg:
                    svg = _nested_svg(item.svg, item.pos().x(), item.pos().y(), item.w, item.h, n)
                    if item.flip_h or item.flip_v:
                        cx, cy = item.pos().x() + item.w / 2, item.pos().y() + item.h / 2
                        sx, sy = (-1 if item.flip_h else 1), (-1 if item.flip_v else 1)
                        svg = (f'<g transform="translate({cx:.3f} {cy:.3f}) scale({sx} {sy}) '
                               f'translate({-cx:.3f} {-cy:.3f})">{svg}</g>')
                    out.append(svg)
                continue
            out.append(f'<g id="item{n}">{self._qt_svg_fragment(item, items)}</g>')
        out.append("</svg>")
        return "\n".join(out)

    def _qt_svg_fragment(self, item, items) -> str:
        """Draw just ``item`` with Qt's SVG generator and return its body."""
        hidden = [i for i in items if i is not item and i.isVisible()]
        for i in hidden:
            i.setVisible(False)
        page_visible = self.page.isVisible()
        self.page.setVisible(False)
        try:
            src = self.page.rect()
            buf = QBuffer()
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            gen = QSvgGenerator()
            gen.setOutputDevice(buf)
            dpi = _layout_dpi()  # same DPI as text layout, so font sizes come out right
            gen.setResolution(round(dpi))
            gen.setSize(QSize(round(src.width() * dpi / 72), round(src.height() * dpi / 72)))
            gen.setViewBox(QRectF(0, 0, src.width(), src.height()))
            p = QPainter(gen)
            self.scene.render(p, QRectF(0, 0, src.width(), src.height()), src)
            p.end()
            text = bytes(buf.data()).decode("utf-8", "replace")
        finally:
            for i in hidden:
                i.setVisible(True)
            self.page.setVisible(page_visible)
        start = text.find(">", text.find("<svg")) + 1
        end = text.rfind("</svg>")
        body = text[start:end]
        for tag in ("title", "desc"):
            body = re.sub(rf"<{tag}>.*?</{tag}>", "", body, flags=re.S)
        return body

    # ------------------------------------------------------------------
    # Format panel (page settings, or the selected item's options)
    # ------------------------------------------------------------------

    def _refresh_text_bar(self) -> None:
        """The Font toolbar edits the selected text items (all of them at once)."""
        texts = [i for i in self.selected() if isinstance(i, TextItem)]
        props = {}
        if texts:
            def prop(attr, cast=lambda v: v):
                def set_(v):
                    for t in texts:
                        setattr(t, attr, cast(v))
                return Prop(lambda: getattr(texts[0], attr), set_)
            props = {"font": prop("family", lambda v: v or "Arial"),
                     "size": prop("size", float), "bold": prop("bold", bool),
                     "italic": prop("italic", bool), "color": prop("color", lambda v: v or "#000000"),
                     "align": prop("align")}
        self.text_bar.show_props(props)

    def _text_bar_changed(self) -> None:
        for t in self.selected():
            if isinstance(t, TextItem):
                t.apply_style()
        self._commit()
        self._rebuild_panel()

    def _rebuild_panel(self) -> None:
        if not hasattr(self, "panel_host"):
            return
        if hasattr(self, "text_bar"):
            self._refresh_text_bar()
        sel = self.selected()
        w = QWidget()
        form = QFormLayout(w)
        self._geom_fields = None
        if not sel:
            self._page_panel(form)
        elif len(sel) > 1:
            form.addRow(QLabel(f"<b>{len(sel)} items selected</b>"))
            form.addRow(QLabel("Drag to move them together, or use\nBring to Front / Send to Back / Delete."))
        else:
            self._item_panel(form, sel[0])
        self.panel_host.setWidget(w)

    def _spin(self, value: float, lo: float, hi: float, suffix: str, step: float = 1.0,
              decimals: int = 1) -> QDoubleSpinBox:
        s = QDoubleSpinBox()
        s.setRange(lo, hi)
        s.setDecimals(decimals)
        s.setSingleStep(step)
        s.setSuffix(suffix)
        s.setValue(value)
        s.setKeyboardTracking(False)
        return s

    def _page_panel(self, form: QFormLayout) -> None:
        form.addRow(QLabel("<b>Page</b>"))
        preset = QComboBox()
        preset.addItem("Custom")
        preset.addItems(list(PAGE_PRESETS))
        w_mm, h_mm = self.page_size_mm()
        for name, (pw, ph) in PAGE_PRESETS.items():
            if abs(pw - w_mm) < 0.05 and abs(ph - h_mm) < 0.05:
                preset.setCurrentText(name)
        width = self._spin(w_mm, 5, 2000, " mm")
        height = self._spin(h_mm, 5, 2000, " mm")
        scale = QCheckBox("Scale content with the page")
        scale.setToolTip("When the page size changes, shrink or grow everything on it to match")
        scale.setChecked(getattr(self, "_scale_content", False))
        scale.toggled.connect(lambda v: setattr(self, "_scale_content", v))

        def apply_size() -> None:
            self.set_page_size(width.value(), height.value(), scale.isChecked())

        def apply_preset(name: str) -> None:
            if name in PAGE_PRESETS:
                width.blockSignals(True)
                height.blockSignals(True)
                width.setValue(PAGE_PRESETS[name][0])
                height.setValue(PAGE_PRESETS[name][1])
                width.blockSignals(False)
                height.blockSignals(False)
                apply_size()

        preset.currentTextChanged.connect(apply_preset)
        width.valueChanged.connect(lambda _v: apply_size())
        height.valueChanged.connect(lambda _v: apply_size())
        form.addRow("Preset", preset)
        form.addRow("Width", width)
        form.addRow("Height", height)
        form.addRow(scale)
        crop = QPushButton("Fit Page to Content")
        crop.setToolTip("Crop the page to what is on it (plus a 2 mm margin)")
        crop.clicked.connect(lambda: self.fit_page_to_content())
        form.addRow(crop)
        bg = ColorButton(self.page.background, allow_auto=False, allow_none=True)
        bg.colorChanged.connect(self.set_background)
        form.addRow("Background", bg)
        form.addRow(QLabel(" "))
        form.addRow(QLabel("<b>Export</b>"))
        export = QPushButton("Export Figure…")
        export.clicked.connect(self.export_dialog)
        form.addRow(export)
        hint = QLabel("You choose PNG, JPG or SVG and the resolution after clicking Export. "
                      "PNG keeps a transparent background (Background › No Fill).")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #666;")
        form.addRow(hint)

    def _item_panel(self, form: QFormLayout, item) -> None:
        titles = {"graph": "Graph", "image": "Picture", "shape": "Shape", "line": "Line", "text": "Text"}
        form.addRow(QLabel(f"<b>{titles.get(item.kind, 'Item')}</b>"))

        def changed() -> None:
            item.update()
            self._commit()

        if isinstance(item, GraphItem):
            combo = QComboBox()
            graphs = self.provider.graphs()
            for uid, name in graphs:
                combo.addItem(name, uid)
            idx = combo.findData(item.uid)
            if idx < 0:
                combo.addItem("(closed graph)", item.uid)
                idx = combo.count() - 1
            combo.setCurrentIndex(idx)

            def pick(i: int) -> None:
                item.uid = combo.itemData(i)
                item.render_key = None
                self.refresh_graphs()
                self._commit()

            combo.currentIndexChanged.connect(pick)
            form.addRow("Shows", combo)
            edit = QPushButton("Edit This Graph")
            edit.clicked.connect(lambda: self.editGraph.emit(item.uid))
            form.addRow(edit)
            scale = self._spin(item.scale * 100, 5, 400, " %", 5, 0)
            scale.setToolTip("Size of the whole graph, text included, relative to its size "
                             "on the Graph sheet (100% = the same)")

            def rescale(v: float) -> None:
                f = (v / 100) / item.scale
                item.scale = v / 100
                item.set_geometry(item.pos().x(), item.pos().y(), item.w * f, item.h * f)
                self.refresh_graphs()
                self._commit()

            scale.valueChanged.connect(rescale)
            form.addRow("Scale", scale)
            note = QLabel("Live: changes to the graph or its data show here. "
                          "Added at its size on the Graph sheet, so it looks the same. "
                          "Resizing the box re-flows it at the same text size.")
            note.setWordWrap(True)
            note.setStyleSheet("color: #666;")
            form.addRow(note)
        if isinstance(item, ShapeItem):
            fill = ColorButton(item.fill, allow_auto=False, allow_none=True)
            fill.colorChanged.connect(lambda c: (setattr(item, "fill", c or "none"), changed()))
            form.addRow("Fill", fill)
        if isinstance(item, (ShapeItem, LineItem)):
            line = ColorButton(item.stroke, allow_auto=False, allow_none=isinstance(item, ShapeItem))
            line.colorChanged.connect(lambda c: (setattr(item, "stroke", c or "#000000"), changed()))
            form.addRow("Line colour", line)
            width = self._spin(item.stroke_width, 0.1, 20, " pt", 0.25, 2)

            def set_width(v: float) -> None:
                item.prepareGeometryChange()
                item.stroke_width = v
                changed()

            width.valueChanged.connect(set_width)
            form.addRow("Line width", width)
        if isinstance(item, LineItem):
            arrow = QCheckBox("Arrow head")
            arrow.setChecked(item.arrow)
            arrow.toggled.connect(lambda v: (item.prepareGeometryChange(), setattr(item, "arrow", v), changed()))
            form.addRow(arrow)
        if isinstance(item, TextItem):
            size = self._spin(item.size, 1, 200, " pt", 1, 1)
            size.valueChanged.connect(lambda v: (setattr(item, "size", v), item.apply_style(), changed()))
            form.addRow("Size", size)
            fam = QComboBox()
            fam.setEditable(True)
            fam.addItems(["Arial", "Helvetica", "Calibri", "Times New Roman", "DejaVu Sans"])
            fam.setCurrentText(item.family)
            fam.currentTextChanged.connect(lambda t: (setattr(item, "family", t), item.apply_style(), changed()))
            form.addRow("Font", fam)
            bold = QCheckBox("Bold")
            bold.setChecked(item.bold)
            bold.toggled.connect(lambda v: (setattr(item, "bold", v), item.apply_style(), changed()))
            form.addRow(bold)
            color = ColorButton(item.color, allow_auto=False)
            color.colorChanged.connect(lambda c: (setattr(item, "color", c or "#000000"),
                                                  item.apply_style(), changed()))
            form.addRow("Colour", color)
            edit = QPushButton("Edit Text")
            edit.clicked.connect(item.start_editing)
            form.addRow(edit)
        if isinstance(item, BoxItem):
            form.addRow(QLabel(" "))
            form.addRow(QLabel("<b>Position and size</b>"))
            fields = [self._spin(v / MM, -2000, 2000, " mm", 0.5, 1)
                      for v in (item.pos().x(), item.pos().y(), item.w, item.h)]
            lock = QCheckBox("Lock aspect ratio")
            lock.setChecked(item.keep_aspect)
            lock.toggled.connect(lambda v: setattr(item, "keep_aspect", v))

            def apply_geom(which: int) -> None:
                x, y, w, h = (f.value() * MM for f in fields)
                if lock.isChecked() and which in (2, 3) and item.w > 0 and item.h > 0:
                    if which == 2:
                        h = w * item.h / item.w
                    else:
                        w = h * item.w / item.h
                item.set_geometry(x, y, w, h)
                self._after_mouse()

            for n, (label, f) in enumerate(zip(("X", "Y", "Width", "Height"), fields)):
                f.valueChanged.connect(lambda _v, n=n: apply_geom(n))
                form.addRow(label, f)
            form.addRow(lock)
            self._geom_fields = (item, fields)

    def _sync_geometry_fields(self) -> None:
        g = getattr(self, "_geom_fields", None)
        if not g:
            return
        item, fields = g
        if item.scene() is None:
            return
        for f, v in zip(fields, (item.pos().x(), item.pos().y(), item.w, item.h)):
            f.blockSignals(True)
            f.setValue(v / MM)
            f.blockSignals(False)


def _nested_svg(svg: bytes, x: float, y: float, w: float, h: float, n: int) -> str:
    """matplotlib's SVG content as a group placed at (x, y), scaled to w x h points.

    A plain <g transform> (rather than a nested <svg>) opens everywhere,
    including Office and Qt.
    """
    text = svg.decode("utf-8", "replace")
    text = text[text.find("<svg"):]
    head_end = text.find(">")
    head = text[:head_end]
    vb = re.search(r'viewBox="([^"]+)"', head)
    vx, vy, vw, vh = (float(v) for v in vb.group(1).split()) if vb else (0.0, 0.0, w, h)
    body = text[head_end + 1:text.rfind("</svg>")]
    body = re.sub(r"<metadata>.*?</metadata>", "", body, flags=re.S)
    # Keep element ids unique when the same graph appears twice.
    ids = set(re.findall(r'\sid="([^"]+)"', body))
    for i in sorted(ids, key=len, reverse=True):
        body = body.replace(f'id="{i}"', f'id="g{n}_{i}"').replace(f"#{i})", f"#g{n}_{i})") \
            .replace(f'"#{i}"', f'"#g{n}_{i}"')
    sx, sy = w / vw, h / vh
    return (f'<g id="graph{n}" transform="translate({x - vx * sx:.3f} {y - vy * sy:.3f}) '
            f'scale({sx:.6f} {sy:.6f})">{body}</g>')


def _png_bytes(img: QImage) -> bytes:
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())
