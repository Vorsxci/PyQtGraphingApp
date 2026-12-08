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


class TextBoxEditor(QWidget):
    """Floating, movable, width-resizable text box (child of the canvas)."""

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
        self.edit.setStyleSheet("QTextEdit { background: rgba(255, 255, 255, 215); }")
        self.edit.textChanged.connect(self._fit_height)
        self.edit.finished.connect(self.finished.emit)
        self._drag: str | None = None  # "move" | "left" | "right"
        self._press_pos = QPoint()
        self._press_geom = QRect()
        self._text_width = 160

    # -- setup ------------------------------------------------------------

    def configure(self, text: str, font_px: float, bold: bool, color: str,
                  family: str | None = None) -> None:
        font = QFont(_qt_family_for(family or "sans-serif", bold))
        font.setPixelSize(max(6, round(font_px)))
        font.setBold(bold)
        self.edit.setFont(font)
        self.edit.setTextColor(QColor(color))
        self.edit.setPlainText(text)
        self._fit_height()

    def place(self, text_left: int, text_top: int, text_width: int | None) -> None:
        """Position so the text area's top-left is at the given canvas point."""
        if text_width is None:  # new box: width that fits the text, at least 160 px
            fm = self.edit.fontMetrics()
            longest = max((fm.horizontalAdvance(line) for line in
                           (self.edit.toPlainText() or " ").split("\n")), default=0)
            text_width = max(160, longest + 12)
        self._text_width = max(MIN_WIDTH, int(text_width))
        self.move(text_left - BORDER, text_top - BORDER)
        self._fit_height()

    def text(self) -> str:
        return self.edit.toPlainText()

    def text_rect(self) -> QRect:
        """The text area in canvas (parent) coordinates."""
        return QRect(self.x() + BORDER, self.y() + BORDER, self._text_width,
                     self.height() - 2 * BORDER)

    def start(self) -> None:
        self.show()
        self.raise_()
        self.edit.setFocus()
        cursor = self.edit.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.edit.setTextCursor(cursor)

    # -- geometry -----------------------------------------------------------

    def _fit_height(self) -> None:
        doc = self.edit.document()
        doc.setTextWidth(self._text_width)
        line = self.edit.fontMetrics().lineSpacing()
        h = max(int(doc.size().height()) + 2, line + 2)
        self.edit.setGeometry(BORDER, BORDER, self._text_width, h)
        self.resize(self._text_width + 2 * BORDER, h + 2 * BORDER)
        self.update()

    def _zone(self, pos: QPoint) -> str | None:
        w, h = self.width(), self.height()
        near_left = pos.x() <= BORDER
        near_right = pos.x() >= w - BORDER
        if near_left:
            return "left"
        if near_right:
            return "right"
        if pos.y() <= BORDER or pos.y() >= h - BORDER:
            return "move"
        return None

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        pos = event.position().toPoint()
        if self._drag:
            delta = event.globalPosition().toPoint() - self._press_pos
            g = QRect(self._press_geom)
            if self._drag == "move":
                self.move(g.topLeft() + delta)
            elif self._drag == "right":
                self._text_width = max(MIN_WIDTH, g.width() - 2 * BORDER + delta.x())
                self._fit_height()
            elif self._drag == "left":
                new_w = max(MIN_WIDTH, g.width() - 2 * BORDER - delta.x())
                self.move(g.right() - new_w - 2 * BORDER + 1, g.top())
                self._text_width = new_w
                self._fit_height()
            return
        zone = self._zone(pos)
        self.setCursor({"move": Qt.CursorShape.SizeAllCursor,
                        "left": Qt.CursorShape.SizeHorCursor,
                        "right": Qt.CursorShape.SizeHorCursor}.get(zone or "", Qt.CursorShape.ArrowCursor))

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
        r = self.rect().adjusted(BORDER // 2, BORDER // 2, -BORDER // 2 - 1, -BORDER // 2 - 1)
        p.drawRect(r)
        p.setPen(QPen(QColor("#5B9BD5"), 1))
        p.setBrush(QColor("white"))
        xs = (r.left(), r.center().x(), r.right())
        ys = (r.top(), r.center().y(), r.bottom())
        for x in xs:
            for y in ys:
                if (x, y) == (r.center().x(), r.center().y()):
                    continue
                p.drawRect(x - HANDLE // 2, y - HANDLE // 2, HANDLE, HANDLE)
        p.end()
