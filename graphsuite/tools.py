"""Chart tools: point readout (crosshair), text boxes and pen/highlighter.

:class:`ToolPalette` is the row of toggle buttons shown under *Summarize*.
:class:`AnnotationController` turns mouse events on the canvas into
:class:`~graphsuite.chart_spec.Annotation` objects stored in the spec, so
everything the tools add is redrawn by the plotter and kept on export.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Callable

import numpy as np
from matplotlib.lines import Line2D
from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QToolButton,
    QWidget,
)

from . import plotter
from .chart_spec import Annotation
from .icons import set_icon
from .textbox import TextBoxEditor
from .widgets import ColorButton

if TYPE_CHECKING:  # pragma: no cover
    from .main_window import MainWindow

TOOL_ICONS = {"crosshair": "target", "text": "text_add_t", "pen": "pen"}

TOOLS = {
    "crosshair": "Point readout: hover to read values, click a point or curve to pin its x and y "
                 "(click a pinned label again to remove it)",
    "text": "Text: click on the chart or around it and type; drag the box border to move it, "
            "the handles to resize it; click existing text to edit it",
    "pen": "Pen: drag to draw on the chart (tick Highlighter for a wide translucent marker)",
}


def tool_icon(kind: str, size: int = 28) -> QIcon:
    """Draw the tool icons so they need no image files."""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor("#222222"), 2)
    p.setPen(pen)
    m = size / 2
    if kind == "crosshair":
        p.drawEllipse(QPointF(m, m), size * 0.26, size * 0.26)
        p.drawLine(QPointF(m, 2), QPointF(m, size * 0.36))
        p.drawLine(QPointF(m, size * 0.64), QPointF(m, size - 2))
        p.drawLine(QPointF(2, m), QPointF(size * 0.36, m))
        p.drawLine(QPointF(size * 0.64, m), QPointF(size - 2, m))
    elif kind == "text":
        p.setPen(QPen(QColor("#222222"), 1.5, Qt.PenStyle.DashLine))
        p.drawRect(QRectF(3, 5, size - 6, size - 10))
        p.setPen(QPen(QColor("#222222"), 2.2))
        p.drawLine(QPointF(size * 0.3, size * 0.32), QPointF(size * 0.7, size * 0.32))
        p.drawLine(QPointF(m, size * 0.32), QPointF(m, size * 0.72))
    elif kind == "pen":
        p.setPen(QPen(QColor("#222222"), 1.6))
        body = QPainterPath()
        body.moveTo(size * 0.25, size * 0.75)
        body.lineTo(size * 0.68, size * 0.12)
        body.lineTo(size * 0.88, size * 0.3)
        body.lineTo(size * 0.42, size * 0.88)
        body.closeSubpath()
        p.fillPath(body, QColor("#FFD400"))
        p.drawPath(body)
        p.drawLine(QPointF(size * 0.25, size * 0.75), QPointF(size * 0.12, size * 0.95))
        p.drawLine(QPointF(size * 0.42, size * 0.88), QPointF(size * 0.12, size * 0.95))
    p.end()
    return QIcon(pm)


class ToolPalette(QWidget):
    """Row of toggleable tool boxes plus pen options and Clear (undo is app-wide: Ctrl+Z)."""

    toolChanged = pyqtSignal(object)  # str | None
    clearRequested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.buttons: dict[str, QToolButton] = {}
        self.group = QButtonGroup(self)
        self.group.setExclusive(False)  # we enforce "at most one" ourselves
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(3)
        for kind, tip in TOOLS.items():
            b = QToolButton(checkable=True)
            set_icon(b, TOOL_ICONS[kind])
            b.setIconSize(QSize(20, 20))
            b.setAutoRaise(True)
            b.setToolTip(tip)
            b.toggled.connect(lambda on, k=kind: self._toggled(k, on))
            self.group.addButton(b)
            self.buttons[kind] = b
            row.addWidget(b)
        clear = QToolButton(text="Clear")
        set_icon(clear, "eraser")
        clear.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        clear.setAutoRaise(True)
        clear.setToolTip("Remove everything added with the tools")
        clear.clicked.connect(self.clearRequested.emit)
        row.addWidget(clear)

        # Pen options (shown while the pen is active)
        self.pen_color = ColorButton("#D55E00", allow_auto=False)
        self.pen_width = QDoubleSpinBox()
        self.pen_width.setRange(0.5, 30)
        self.pen_width.setValue(2.0)
        self.pen_width.setSuffix(" pt")
        self.highlighter = QCheckBox("Highlighter")
        self.highlighter.toggled.connect(self._highlighter_toggled)
        pen_opts = QHBoxLayout()
        pen_opts.setContentsMargins(6, 0, 0, 0)
        pen_opts.addWidget(self.pen_color)
        pen_opts.addWidget(self.pen_width)
        pen_opts.addWidget(self.highlighter)
        self.pen_box = QWidget()
        self.pen_box.setLayout(pen_opts)
        self.pen_box.setVisible(False)
        row.addWidget(self.pen_box)

        self.hint = QLabel("")
        self.hint.setEnabled(False)  # greyed, in light and dark mode
        row.addWidget(self.hint, 1)

    def active(self) -> str | None:
        for kind, b in self.buttons.items():
            if b.isChecked():
                return kind
        return None

    def set_active(self, kind: str | None) -> None:
        for k, b in self.buttons.items():
            b.setChecked(k == kind)

    def _toggled(self, kind: str, on: bool) -> None:
        if on:
            for k, b in self.buttons.items():
                if k != kind and b.isChecked():
                    b.blockSignals(True)
                    b.setChecked(False)
                    b.blockSignals(False)
        active = self.active()
        self.pen_box.setVisible(active == "pen")
        self.hint.setText(TOOLS[active].split(":", 1)[1].strip().capitalize() if active else "")
        self.toolChanged.emit(active)

    def _highlighter_toggled(self, on: bool) -> None:
        if on:
            self.pen_color.set_color("#FFD400")
            self.pen_width.setValue(12)
        else:
            self.pen_width.setValue(2)

    def pen_settings(self) -> tuple[str, float, float]:
        alpha = 0.4 if self.highlighter.isChecked() else 1.0
        return self.pen_color.color() or "#000000", self.pen_width.value(), alpha


class AnnotationController:
    """Handles canvas mouse events for the active tool."""

    def __init__(self, window: "MainWindow", palette: ToolPalette,
                 status: Callable[[str], None]) -> None:
        self.w = window
        self.palette = palette
        self.status = status
        self.tool: str | None = None
        self._stroke: list[list[float]] | None = None
        self._stroke_coords = "data"
        self._stroke_line: Line2D | None = None
        self._cross: list = []
        self.editor: TextBoxEditor | None = None
        self._editing_index: int | None = None
        canvas = window.canvas
        canvas.mpl_connect("motion_notify_event", self._on_move)
        canvas.mpl_connect("button_release_event", self._on_release)
        palette.toolChanged.connect(self.set_tool)
        palette.clearRequested.connect(self.clear)

    # ------------------------------------------------------------------

    @property
    def spec(self):
        return self.w.spec

    def _ax(self):
        return self.w.figure.axes[0] if self.w.figure.axes else None

    def reset_overlays(self) -> None:
        """Forget temporary artists (the figure was just redrawn from scratch)."""
        self._cross = []
        self._stroke_line = None

    def set_tool(self, tool: str | None) -> None:
        self.commit_text()
        self.tool = tool
        nav = self.w.nav_toolbar
        mode = getattr(nav.mode, "name", "")
        if tool and mode == "PAN":
            nav.pan()
        elif tool and mode == "ZOOM":
            nav.zoom()
        cursor = {"crosshair": Qt.CursorShape.CrossCursor, "pen": Qt.CursorShape.CrossCursor,
                  "text": Qt.CursorShape.IBeamCursor}.get(tool or "", Qt.CursorShape.ArrowCursor)
        self.w.canvas.setCursor(cursor)
        self._clear_crosshair()

    def handles_press(self, event) -> bool:
        """Called by the window on mouse press; returns True if a tool used it."""
        if self.editor is not None:  # clicking away from an open text box finishes it
            self.commit_text()
            return True
        if not self.tool or getattr(self.w.nav_toolbar.mode, "name", "") not in ("", "NONE"):
            return False
        if self._ax() is None or getattr(event, "button", 1) not in (1, None):
            return False  # left button only (MouseButton is an IntEnum)
        if self.tool == "crosshair":
            self._pin_point(event)
        elif self.tool == "text":
            self._text_at(event)
        elif self.tool == "pen":
            self._start_stroke(event)
        return True

    # -- crosshair ------------------------------------------------------

    def _on_move(self, event) -> None:
        if self.tool == "pen" and self._stroke is not None:
            self._extend_stroke(event)
            return
        if self.tool != "crosshair":
            return
        ax = self._ax()
        if ax is None or event.inaxes is not ax:
            self._clear_crosshair()
            return
        data = self.w.last_data
        hit = plotter.nearest_point(self.w.figure, event.x, event.y, data, self.spec) if data else None
        if hit:
            name, x, y = hit
            self.status(f"{name}: {plotter.format_point_label(x, y, data)}  (click to pin)")
        else:
            x, y = event.xdata, event.ydata
            self.status(f"x = {x:.4g}, y = {y:.4g}")
        if not self._cross:
            kw = dict(color="#888888", linewidth=0.8, linestyle=(0, (3, 3)), zorder=10)
            self._cross = [ax.axvline(x, **kw), ax.axhline(y, **kw),
                           ax.plot([x], [y], marker="o", markersize=9, markerfacecolor="none",
                                   markeredgecolor="#333333", zorder=11)[0]]
            for a in self._cross:
                a.set_gid("tool_overlay")
        v, h, dot = self._cross
        v.set_xdata([x, x])
        h.set_ydata([y, y])
        dot.set_data([x], [y])
        dot.set_visible(bool(hit))
        self.w.canvas.draw_idle()

    def _clear_crosshair(self) -> None:
        if self._cross:
            for a in self._cross:
                try:
                    a.remove()
                except (ValueError, NotImplementedError):
                    pass
            self._cross = []
            self.w.canvas.draw_idle()

    def _pin_point(self, event) -> None:
        target = plotter.hit_test(self.w.figure, event.x, event.y)
        if target.startswith("annotation:"):
            i = int(target.split(":")[1])
            if self.spec.annotations[i].kind == "point":
                del self.spec.annotations[i]
                self._cross = []
                self.w.render()
                return
        data = self.w.last_data
        hit = plotter.nearest_point(self.w.figure, event.x, event.y, data, self.spec) if data else None
        if not hit:
            self.status("Move closer to a point or curve to pin its value")
            return
        name, x, y = hit
        self.spec.annotations.append(Annotation(kind="point", series=name, x=x, y=y))
        self._cross = []
        self.w.render()

    # -- text -----------------------------------------------------------

    def _text_at(self, event) -> None:
        target = plotter.hit_test(self.w.figure, event.x, event.y)
        if target.startswith("annotation:"):
            i = int(target.split(":")[1])
            if self.spec.annotations[i].kind == "text":
                self.edit_text(i)
                return
        coords, x, y = self._coords_for(event)
        self.spec.annotations.append(Annotation(kind="text", x=x, y=y, coords=coords, text=""))
        self.edit_text(len(self.spec.annotations) - 1, new=True)

    # -- live text box ----------------------------------------------------

    def _font_px(self, size_pt: float) -> float:
        """Matplotlib points -> logical Qt pixels on this canvas."""
        return size_pt * self.w.figure.dpi / 72.0 / self._dpr()

    def _dpr(self) -> float:
        return float(getattr(self.w.canvas, "device_pixel_ratio", 1.0) or 1.0)

    def _to_qt(self, x_disp: float, y_disp: float) -> tuple[int, int]:
        dpr = self._dpr()
        return round(x_disp / dpr), round(self.w.canvas.height() - y_disp / dpr)

    def _to_display(self, qx: float, qy: float) -> tuple[float, float]:
        dpr = self._dpr()
        return qx * dpr, (self.w.canvas.height() - qy) * dpr

    def edit_text(self, index: int, new: bool = False) -> None:
        """Open the floating editor on text annotation ``index``."""
        self.commit_text()
        ax = self._ax()
        if ax is None or index >= len(self.spec.annotations):
            return
        a = self.spec.annotations[index]
        trans = ax.transData if a.coords == "data" else self.w.figure.transFigure
        left, top = self._to_qt(*trans.transform((a.x, a.y)))
        # Hide the drawn text while its editor is open.
        for t in ax.texts:
            if t.get_gid() == f"annotation:{index}":
                t.set_visible(False)
        self.w.canvas.draw_idle()
        size = a.size or self.spec.style.font_size
        ed = TextBoxEditor(self.w.canvas)
        ed.configure(a.text, self._font_px(size), a.bold, a.color or "#000000",
                     self.spec.style.font_family)
        pt_to_px = self.w.figure.dpi / 72.0 / self._dpr()
        width = round(a.box_width * pt_to_px) if a.box_width else None
        height = round(a.box_height * pt_to_px) if a.box_height else None
        ed.place(left, top, width, height)
        ed.finished.connect(self.commit_text)
        self.editor, self._editing_index = ed, index
        self._editing_new = new
        self.w.refresh_text_bar()  # the Font toolbar edits this box
        # Show and focus once the click that opened it has been fully handled; taking
        # focus in the middle of the canvas's mouse press left typing invisible on Windows.
        QTimer.singleShot(0, ed.start)

    def commit_text(self) -> None:
        """Close the floating editor and store its text, position and width."""
        ed, i = self.editor, self._editing_index
        if ed is None or i is None:
            return
        self.editor = self._editing_index = None
        text = ed.text().rstrip()
        rect = ed.text_rect()
        ed.hide()
        ed.deleteLater()
        if i >= len(self.spec.annotations):
            return
        a = self.spec.annotations[i]
        if not text.strip():
            del self.spec.annotations[i]
            self.w.render()
            return
        x_disp, y_disp = self._to_display(rect.left(), rect.top())
        ax = self._ax()
        if ax is not None and ax.get_window_extent().contains(x_disp, y_disp):
            a.coords = "data"
            a.x, a.y = (float(v) for v in ax.transData.inverted().transform((x_disp, y_disp)))
        else:
            a.coords = "figure"
            a.x, a.y = (float(v) for v in
                        self.w.figure.transFigure.inverted().transform((x_disp, y_disp)))
        a.text = text
        px_to_pt = self._dpr() / self.w.figure.dpi * 72.0
        a.box_width = rect.width() * px_to_pt
        user_h = ed.user_height()
        a.box_height = user_h * px_to_pt if user_h else None
        self.w.render()
        self.w.selection.set_target(f"annotation:{i}")  # stays selected, as in Office

    def _coords_for(self, event) -> tuple[str, float, float]:
        """Data coordinates inside the plot, figure fractions outside it."""
        ax = self._ax()
        if ax is not None and ax.get_window_extent().contains(event.x, event.y):
            x, y = ax.transData.inverted().transform((event.x, event.y))
            return "data", float(x), float(y)
        x, y = self.w.figure.transFigure.inverted().transform((event.x, event.y))
        return "figure", float(x), float(y)

    # -- pen ------------------------------------------------------------

    def _start_stroke(self, event) -> None:
        coords, x, y = self._coords_for(event)
        self._stroke_coords = coords
        self._stroke = [[x, y]]
        color, width, alpha = self.palette.pen_settings()
        ax = self._ax()
        trans = ax.transData if coords == "data" else self.w.figure.transFigure
        self._stroke_line = Line2D([x], [y], transform=trans, color=color, linewidth=width,
                                   alpha=alpha, solid_capstyle="round", solid_joinstyle="round",
                                   clip_on=False, zorder=12)
        ax.add_artist(self._stroke_line)
        self.w.canvas.draw_idle()

    def _extend_stroke(self, event) -> None:
        ax = self._ax()
        if ax is None or self._stroke is None or event.x is None:
            return
        if self._stroke_coords == "data":
            x, y = ax.transData.inverted().transform((event.x, event.y))
        else:
            x, y = self.w.figure.transFigure.inverted().transform((event.x, event.y))
        self._stroke.append([float(x), float(y)])
        pts = np.asarray(self._stroke)
        self._stroke_line.set_data(pts[:, 0], pts[:, 1])
        self.w.canvas.draw_idle()

    def _on_release(self, event) -> None:
        if self._stroke is None:
            return
        pts, self._stroke = self._stroke, None
        if len(pts) == 1:  # a click: make a dot
            pts = pts * 2
        color, width, alpha = self.palette.pen_settings()
        self.spec.annotations.append(Annotation(kind="stroke", points=pts, coords=self._stroke_coords,
                                                color=color, width=width, alpha=alpha))
        self._stroke_line = None
        self.w.render()

    # -- clear ----------------------------------------------------------

    def clear(self) -> None:
        self.commit_text()
        if self.spec.annotations:
            self.spec.annotations.clear()
            self._cross = []
            self.w.render()
