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

        # Parented from the start: a parentless widget made visible is its own
        # top-level window, which flashed on screen (Windows) for an instant.
        self.body = QWidget(self)
        self.form = QFormLayout(self.body)
        self.form.setContentsMargins(18, 2, 4, 8)
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.toggle)
        lay.addWidget(self.body)
        self.body.setVisible(expanded)

    def set_expanded(self, on: bool) -> None:
        self.toggle.setChecked(on)
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)
        self.body.setVisible(on)

    def add_row(self, label: str, widget: QWidget) -> None:
        if label:
            self.form.addRow(label, widget)
        else:
            self.form.addRow(widget)


#: Excel's "Office" theme: (colour, name) for the ten theme columns.
OFFICE_THEME: list[tuple[str, str]] = [
    ("#FFFFFF", "White, Background 1"), ("#000000", "Black, Text 1"),
    ("#E7E6E6", "Gray, Background 2"), ("#44546A", "Blue-Gray, Text 2"),
    ("#4472C4", "Blue, Accent 1"), ("#ED7D31", "Orange, Accent 2"),
    ("#A5A5A5", "Gray, Accent 3"), ("#FFC000", "Gold, Accent 4"),
    ("#5B9BD5", "Blue, Accent 5"), ("#70AD47", "Green, Accent 6"),
]
#: Excel's "Standard Colors" row.
STANDARD_COLORS: list[tuple[str, str]] = [
    ("#C00000", "Dark Red"), ("#FF0000", "Red"), ("#FFC000", "Orange"), ("#FFFF00", "Yellow"),
    ("#92D050", "Light Green"), ("#00B050", "Green"), ("#00B0F0", "Light Blue"),
    ("#0070C0", "Blue"), ("#002060", "Dark Blue"), ("#7030A0", "Purple"),
]
#: The app's default chart colours (Okabe-Ito, colour-blind safe), as a third row.
CHART_COLORS: list[tuple[str, str]] = [
    ("#0072B2", "Blue"), ("#E69F00", "Orange"), ("#009E73", "Bluish Green"),
    ("#D55E00", "Vermillion"), ("#56B4E9", "Sky Blue"), ("#CC79A7", "Reddish Purple"),
    ("#F0E442", "Yellow"), ("#000000", "Black"), ("#7F7F7F", "Gray"), ("#BFBFBF", "Light Gray"),
]
THEME_COLORS = [c for c, _ in OFFICE_THEME + STANDARD_COLORS]  # kept for older callers
_RECENT: list[str] = []  # "Recent Colors", shared by every colour button


def _mix(color: str, toward: int, amount: float) -> str:
    c = QColor(color)
    rgb = [round(v + (toward - v) * amount) for v in (c.red(), c.green(), c.blue())]
    return QColor(*rgb).name()


def theme_shades(color: str) -> list[tuple[str, str]]:
    """The five tints/shades Excel shows under a theme colour, with their names."""
    lum = QColor(color).lightnessF()
    if lum > 0.97:
        steps = [("darker", p) for p in (5, 15, 25, 35, 50)]
    elif lum < 0.03:
        steps = [("lighter", p) for p in (50, 35, 25, 15, 5)]
    elif lum > 0.85:
        steps = [("darker", p) for p in (10, 25, 50, 75, 90)]
    else:
        steps = [("lighter", 80), ("lighter", 60), ("lighter", 40), ("darker", 25), ("darker", 50)]
    out = []
    for kind, pct in steps:
        mixed = _mix(color, 255 if kind == "lighter" else 0, pct / 100)
        out.append((mixed, f"{kind.capitalize()} {pct}%"))
    return out


class _Swatch(QToolButton):
    def __init__(self, color: str, tip: str, picked) -> None:
        super().__init__()
        self.setFixedSize(18, 18)
        self.setToolTip(f"{tip}  ({color.upper()})")
        self.setAutoRaise(True)
        self.setStyleSheet(
            f"QToolButton {{ background: {color}; border: 1px solid #c8c8c8; margin: 1px; }}"
            "QToolButton:hover { border: 2px solid #f29436; margin: 0px; }")
        self.clicked.connect(lambda: picked(color))


class ColorPalette(QWidget):
    """Excel's colour drop-down: Automatic / No Fill, Theme Colors with their
    tints and shades, Standard Colors, chart colours, Recent Colors and
    More Colors…"""

    picked = pyqtSignal(object)  # str | None ("none" = No Fill)

    def __init__(self, allow_auto: bool, allow_none: bool, auto_color: str | None,
                 parent: QWidget | None = None) -> None:
        from PyQt6.QtWidgets import QGridLayout, QLabel, QPushButton

        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(3)

        def wide_button(text: str, icon_color: str | None, value) -> None:
            b = QPushButton(swatch_icon(icon_color), text)
            b.setFlat(True)
            b.setStyleSheet("text-align: left; padding: 3px;")
            b.clicked.connect(lambda: self.picked.emit(value))
            lay.addWidget(b)

        if allow_auto:
            wide_button("Automatic", auto_color, None)
        if allow_none:
            wide_button("No Fill", "none", "none")

        def heading(text: str) -> None:
            label = QLabel(text)
            label.setStyleSheet("font-weight: bold; padding-top: 3px;")
            lay.addWidget(label)

        def grid(rows: list[list[tuple[str, str]]], gap_after_first: bool = False) -> None:
            g = QGridLayout()
            g.setSpacing(0)
            g.setHorizontalSpacing(2)
            for r, row in enumerate(rows):
                for c, (color, tip) in enumerate(row):
                    g.addWidget(_Swatch(color, tip, self.picked.emit), r + (1 if gap_after_first and r else 0), c)
            if gap_after_first and len(rows) > 1:
                g.setRowMinimumHeight(1, 4)
            lay.addLayout(g)

        heading("Theme Colors")
        shades = [theme_shades(c) for c, _ in OFFICE_THEME]
        rows = [OFFICE_THEME] + [[(shades[c][r][0], f"{OFFICE_THEME[c][1]}, {shades[c][r][1]}")
                                  for c in range(len(OFFICE_THEME))] for r in range(5)]
        grid(rows, gap_after_first=True)
        heading("Standard Colors")
        grid([STANDARD_COLORS])
        heading("Chart Colors")
        grid([CHART_COLORS])
        if _RECENT:
            heading("Recent Colors")
            grid([[(c, "Recent") for c in _RECENT]])
        more = QPushButton("More Colors…")
        more.setFlat(True)
        more.setStyleSheet("text-align: left; padding: 3px;")
        more.clicked.connect(lambda: self.picked.emit("__more__"))
        lay.addWidget(more)


class ColorButton(QToolButton):
    """Colour picker button with Excel's colour drop-down."""

    colorChanged = pyqtSignal(object)  # str | None

    def __init__(self, color: str | None = None, allow_auto: bool = True,
                 auto_color: str | None = None, allow_none: bool = False,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = color
        self._auto_color = auto_color
        self._allow_auto, self._allow_none = allow_auto, allow_none
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        menu = QMenu(self)
        menu.aboutToShow.connect(self._fill_menu)  # rebuilt each time: Recent Colors change
        self.setMenu(menu)
        self._refresh()

    def _fill_menu(self) -> None:
        from PyQt6.QtWidgets import QWidgetAction

        menu = self.menu()
        menu.clear()
        palette = ColorPalette(self._allow_auto, self._allow_none, self._auto_color, menu)
        palette.picked.connect(self._picked)
        act = QWidgetAction(menu)
        act.setDefaultWidget(palette)
        menu.addAction(act)

    def _picked(self, value) -> None:
        self.menu().close()
        if value == "__more__":
            self._more()
            return
        self._choose(value)

    def _choose(self, color: str | None) -> None:
        if color and color != "none":
            remember_color(color)
        self.set_color(color, emit=True)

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
        c = QColorDialog.getColor(start, self, "Colors")
        if c.isValid():
            self._choose(c.name())

    def _refresh(self) -> None:
        shown = self._color or self._auto_color
        self.setIcon(swatch_icon(shown))
        self.setText("No Fill" if self._color == "none" else (self._color or "Automatic"))


def remember_color(color: str) -> None:
    """Put ``color`` first in Recent Colors (at most one row of ten)."""
    color = QColor(color).name()
    if color in _RECENT:
        _RECENT.remove(color)
    _RECENT.insert(0, color)
    del _RECENT[10:]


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
