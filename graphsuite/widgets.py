"""Small reusable Qt widgets: collapsible sections and an Excel-like colour picker."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QPixmap
from PyQt6.QtWidgets import (
    QColorDialog,
    QFormLayout,
    QMenu,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

THEME_COLORS = [
    "#000000", "#404040", "#7F7F7F", "#BFBFBF", "#FFFFFF",
    "#0072B2", "#56B4E9", "#009E73", "#E69F00", "#D55E00",
    "#CC79A7", "#F0E442", "#156082", "#E97132", "#196B24",
    "#C00000", "#FF0000", "#FFC000", "#92D050", "#7030A0",
]


def checkerboard(size: int = 16, cell: int = 8) -> QPixmap:
    """Grey/white checks, the usual way to show 'transparent'."""
    from PyQt6.QtGui import QPainter

    pm = QPixmap(size, size)
    pm.fill(QColor("#ffffff"))
    p = QPainter(pm)
    for y in range(0, size, cell):
        for x in range(0, size, cell):
            if (x // cell + y // cell) % 2:
                p.fillRect(x, y, cell, cell, QColor("#d9d9d9"))
    p.end()
    return pm


def swatch_icon(color: str | None, size: int = 14) -> QIcon:
    if color == "none":
        return QIcon(checkerboard(size, max(2, size // 4)))
    pm = QPixmap(size, size)
    if color:
        pm.fill(QColor(color))
    else:  # "automatic": white with a diagonal
        pm.fill(QColor("#ffffff"))
        from PyQt6.QtGui import QPainter, QPen

        p = QPainter(pm)
        p.setPen(QPen(QColor("#999999")))
        p.drawRect(0, 0, size - 1, size - 1)
        p.drawLine(0, size - 1, size - 1, 0)
        p.end()
    return QIcon(pm)


class CollapsibleSection(QWidget):
    """A titled section with a ▸/▾ toggle, like the groups in Excel's Format pane."""

    def __init__(self, title: str, expanded: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.toggle = QToolButton(text=title, checkable=True, checked=expanded)
        self.toggle.setStyleSheet("QToolButton { border: none; font-weight: bold; }")
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.toggle.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.toggle.toggled.connect(self.set_expanded)

        self.body = QWidget()
        self.form = QFormLayout(self.body)
        self.form.setContentsMargins(18, 2, 4, 8)
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.body.setVisible(expanded)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.toggle)
        lay.addWidget(self.body)

    def set_expanded(self, on: bool) -> None:
        self.toggle.setChecked(on)
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)
        self.body.setVisible(on)

    def add_row(self, label: str, widget: QWidget) -> None:
        if label:
            self.form.addRow(label, widget)
        else:
            self.form.addRow(widget)


class ColorButton(QToolButton):
    """Colour picker button: Automatic, theme swatches, or More Colors…"""

    colorChanged = pyqtSignal(object)  # str | None

    def __init__(self, color: str | None = None, allow_auto: bool = True,
                 auto_color: str | None = None, allow_none: bool = False,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = color
        self._auto_color = auto_color
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        menu = QMenu(self)
        if allow_auto:
            menu.addAction(swatch_icon(None), "Automatic", lambda: self.set_color(None, emit=True))
            menu.addSeparator()
        if allow_none:
            menu.addAction(swatch_icon("none"), "No Fill (transparent)",
                           lambda: self.set_color("none", emit=True))
            menu.addSeparator()
        for c in THEME_COLORS:
            menu.addAction(swatch_icon(c), c, lambda c=c: self.set_color(c, emit=True))
        menu.addSeparator()
        menu.addAction("More Colors…", self._more)
        self.setMenu(menu)
        self._refresh()

    def color(self) -> str | None:
        return self._color

    def set_color(self, color: str | None, emit: bool = False) -> None:
        self._color = color
        self._refresh()
        if emit:
            self.colorChanged.emit(color)

    def _more(self) -> None:
        current = self._color if self._color != "none" else None
        start = QColor(current or self._auto_color or "#000000")
        c = QColorDialog.getColor(start, self, "Choose colour")
        if c.isValid():
            self.set_color(c.name(), emit=True)

    def _refresh(self) -> None:
        shown = self._color or self._auto_color
        self.setIcon(swatch_icon(shown))
        self.setText("No Fill" if self._color == "none" else (self._color or "Automatic"))


#: Windows clipboard format "PNG" (what Office, Paint.NET, GIMP and browsers
#: read for pictures with transparency). Qt maps this MIME name to it.
WINDOWS_PNG_MIME = 'application/x-qt-windows-mime;value="PNG"'


def put_picture_on_mime(mime, png: bytes) -> None:
    """Add a PNG picture to ``mime`` so other apps keep its transparency.

    The plain bitmap that Qt adds for ``setImageData`` loses the alpha channel
    in many Windows apps (a "No Fill" background comes out white or black), so
    the PNG bytes go on the clipboard too, as ``image/png`` and as the Windows
    "PNG" format, which apps prefer when it is there.
    """
    from PyQt6.QtCore import QByteArray
    from PyQt6.QtGui import QImage

    data = QByteArray(png)
    mime.setData("image/png", data)
    mime.setData(WINDOWS_PNG_MIME, data)
    mime.setImageData(QImage.fromData(png, "PNG"))
