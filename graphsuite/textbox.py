"""Office-style floating text box used to type text straight onto the chart.

The box floats over the canvas while you type. Drag its dashed border to
move it, drag a side or corner handle to change its width (the height
follows the text, like a text box set to "resize shape to fit text"). Press
Esc, Ctrl+Enter or click elsewhere on the chart to finish.
"""

from __future__ import annotations

from PyQt6.QtCore import QPoint, QRect, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import QFrame, QTextEdit, QWidget

BORDER = 8  # px of grab area around the text
HANDLE = 7  # px size of the square handles
MIN_WIDTH = 30


_FONT_CACHE: dict[tuple[str, bool], str] = {}


def _qt_family_for(family: str, bold: bool) -> str:
    """Load the exact font file matplotlib will use, so typing looks like the result."""
    key = (family, bold)
    if key not in _FONT_CACHE:
        name = family
        try:
            from matplotlib.font_manager import FontProperties, findfont
            from PyQt6.QtGui import QFontDatabase

            path = findfont(FontProperties(family=family, weight="bold" if bold else "normal"))
            fid = QFontDatabase.addApplicationFont(path)
            families = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
            if families:
                name = families[0]
        except Exception:  # noqa: BLE001 - fall back to Qt's own lookup
            pass
        _FONT_CACHE[key] = name
    return _FONT_CACHE[key]


class _Edit(QTextEdit):
    finished = pyqtSignal()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt naming
        if event.key() == Qt.Key.Key_Escape or (
                event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and event.modifiers() & Qt.KeyboardModifier.ControlModifier):
            self.finished.emit()
            return
        super().keyPressEvent(event)


_CURSORS = {
    "n": Qt.CursorShape.SizeVerCursor, "s": Qt.CursorShape.SizeVerCursor,
    "e": Qt.CursorShape.SizeHorCursor, "w": Qt.CursorShape.SizeHorCursor,
    "nw": Qt.CursorShape.SizeFDiagCursor, "se": Qt.CursorShape.SizeFDiagCursor,
    "ne": Qt.CursorShape.SizeBDiagCursor, "sw": Qt.CursorShape.SizeBDiagCursor,
    "move": Qt.CursorShape.SizeAllCursor,
}


class TextBoxEditor(QWidget):
    """Floating text box (child of the canvas): type live, drag to move, 8 resize handles."""

    finished = pyqtSignal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.edit = _Edit(self)
        self.edit.setAcceptRichText(False)
        self.edit.setFrameShape(QFrame.Shape.NoFrame)
        self.edit.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.edit.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.edit.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.edit.document().setDocumentMargin(0)
        # Opaque background: a translucent child over the matplotlib canvas does not
        # always repaint on Windows while typing.
        self.edit.setStyleSheet("QTextEdit { background: white; }")
        self.edit.textChanged.connect(self._fit_height)
        self.edit.finished.connect(self.finished.emit)
        self._drag: str | None = None  # "move" or a handle: n, ne, e, se, s, sw, w, nw
        self._press_pos = QPoint()
        self._press_geom = QRect()
        self._text_width = 160
        self._box_height: int | None = None  # set by dragging a top/bottom/corner handle

    # -- setup ------------------------------------------------------------

    def configure(self, text: str, font_px: float, bold: bool, color: str,
                  family: str | None = None) -> None:
        font = QFont(_qt_family_for(family or "sans-serif", bold))
        font.setPixelSize(max(6, round(font_px)))
        font.setBold(bold)
        self.edit.setFont(font)
        self.edit.setPlainText(text)
        self.edit.setTextColor(QColor(color))
        pal = self.edit.palette()
        pal.setColor(pal.ColorRole.Text, QColor(color))
        self.edit.setPalette(pal)
        self._fit_height()

    def place(self, text_left: int, text_top: int, text_width: int | None,
              box_height: int | None = None) -> None:
        """Position so the text area's top-left is at the given canvas point."""
        if text_width is None:  # new box: width that fits the text, at least 160 px
            fm = self.edit.fontMetrics()
            longest = max((fm.horizontalAdvance(line) for line in
                           (self.edit.toPlainText() or " ").split("\n")), default=0)
            text_width = max(160, longest + 12)
        self._text_width = max(MIN_WIDTH, int(text_width))
        self._box_height = box_height
        self.move(text_left - BORDER, text_top - BORDER)
        self._fit_height()

    def text(self) -> str:
        return self.edit.toPlainText()

    def text_rect(self) -> QRect:
        """The text area in canvas (parent) coordinates."""
        return QRect(self.x() + BORDER, self.y() + BORDER, self._text_width,
                     self.height() - 2 * BORDER)

    def user_height(self) -> int | None:
        """Height the user dragged the box to, if taller than its text."""
        if self._box_height is None or self._box_height <= self._content_height():
            return None
        return self._box_height

    def start(self) -> None:
        """Show and take keyboard focus (call after the click that created it is over)."""
        self.show()
        self.raise_()
        self.activateWindow()
        self.edit.setFocus(Qt.FocusReason.MouseFocusReason)
        cursor = self.edit.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.edit.setTextCursor(cursor)
        self.edit.ensureCursorVisible()

    # -- geometry -----------------------------------------------------------

    def _content_height(self) -> int:
        doc = self.edit.document()
        doc.setTextWidth(self._text_width)
        line = self.edit.fontMetrics().lineSpacing()
        return max(int(doc.size().height()) + 2, line + 2)

    def _fit_height(self) -> None:
        h = max(self._content_height(), self._box_height or 0)
        self.edit.setGeometry(BORDER, BORDER, self._text_width, h)
        self.resize(self._text_width + 2 * BORDER, h + 2 * BORDER)
        self.edit.viewport().update()
        self.update()

    def _handles(self) -> dict[str, QPoint]:
        r = self._frame_rect()
        cx, cy = r.center().x(), r.center().y()
        return {"nw": QPoint(r.left(), r.top()), "n": QPoint(cx, r.top()),
                "ne": QPoint(r.right(), r.top()), "e": QPoint(r.right(), cy),
                "se": QPoint(r.right(), r.bottom()), "s": QPoint(cx, r.bottom()),
                "sw": QPoint(r.left(), r.bottom()), "w": QPoint(r.left(), cy)}

    def _frame_rect(self) -> QRect:
        return self.rect().adjusted(BORDER // 2, BORDER // 2, -BORDER // 2 - 1, -BORDER // 2 - 1)

    def _zone(self, pos: QPoint) -> str | None:
        grab = HANDLE // 2 + 3
        for name, c in self._handles().items():
            if abs(pos.x() - c.x()) <= grab and abs(pos.y() - c.y()) <= grab:
                return name
        w, h = self.width(), self.height()
        if pos.x() <= BORDER or pos.x() >= w - BORDER or pos.y() <= BORDER or pos.y() >= h - BORDER:
            return "move"
        return None

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag:
            delta = event.globalPosition().toPoint() - self._press_pos
            self._apply_drag(self._drag, delta.x(), delta.y())
            return
        zone = self._zone(event.position().toPoint())
        self.setCursor(_CURSORS.get(zone or "", Qt.CursorShape.ArrowCursor))

    def _apply_drag(self, zone: str, dx: int, dy: int) -> None:
        g = QRect(self._press_geom)
        if zone == "move":
            self.move(g.topLeft() + QPoint(dx, dy))
            return
        left, top, right, bottom = g.left(), g.top(), g.right(), g.bottom()
        min_w, min_h = MIN_WIDTH + 2 * BORDER, self.edit.fontMetrics().lineSpacing() + 2 * BORDER
        if "w" in zone:
            left = min(left + dx, right - min_w + 1)
        if "e" in zone:
            right = max(right + dx, left + min_w - 1)
        if "n" in zone:
            top = min(top + dy, bottom - min_h + 1)
        if "s" in zone:
            bottom = max(bottom + dy, top + min_h - 1)
        self._text_width = right - left + 1 - 2 * BORDER
        if "n" in zone or "s" in zone:
            self._box_height = bottom - top + 1 - 2 * BORDER
        self.move(left, top)
        self._fit_height()
        if "n" in zone and self.height() != bottom - top + 1:
            self.move(left, bottom - self.height() + 1)  # text taller than asked: keep bottom edge

    def mousePressEvent(self, event) -> None:  # noqa: N802
        zone = self._zone(event.position().toPoint())
        if zone and event.button() == Qt.MouseButton.LeftButton:
            self._drag = zone
            self._press_pos = event.globalPosition().toPoint()
            self._press_geom = self.geometry()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag = None
        self.edit.setFocus()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setPen(QPen(QColor("#5B9BD5"), 1, Qt.PenStyle.DashLine))
        p.drawRect(self._frame_rect())
        p.setPen(QPen(QColor("#5B9BD5"), 1))
        p.setBrush(QColor("white"))
        for c in self._handles().values():
            p.drawRect(c.x() - HANDLE // 2, c.y() - HANDLE // 2, HANDLE, HANDLE)
        p.end()
