"""Light and dark appearance for the whole app.

Light mode keeps the platform's own style (Windows 11 look on Windows). Dark
mode switches to Qt's Fusion style with a dark palette, which looks the same
on every Windows version. Graphs keep their own colours: a white chart stays
white, because that is what gets exported.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QApplication, QStyleFactory

LIGHT, DARK = "light", "dark"
_native_style: str | None = None


def system_prefers_dark() -> bool:
    try:
        return QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    except AttributeError:  # Qt < 6.5
        return False


def dark_palette() -> QPalette:
    p = QPalette()
    window, base, alt, text = QColor("#2b2b2b"), QColor("#1f1f1f"), QColor("#262626"), QColor("#ececec")
    button, mid, accent = QColor("#353535"), QColor("#4a4a4a"), QColor("#3a8ee6")
    disabled = QColor("#808080")
    roles = {
        QPalette.ColorRole.Window: window,
        QPalette.ColorRole.WindowText: text,
        QPalette.ColorRole.Base: base,
        QPalette.ColorRole.AlternateBase: alt,
        QPalette.ColorRole.ToolTipBase: QColor("#3c3c3c"),
        QPalette.ColorRole.ToolTipText: text,
        QPalette.ColorRole.PlaceholderText: disabled,
        QPalette.ColorRole.Text: text,
        QPalette.ColorRole.Button: button,
        QPalette.ColorRole.ButtonText: text,
        QPalette.ColorRole.BrightText: QColor("#ff6b6b"),
        QPalette.ColorRole.Light: QColor("#505050"),
        QPalette.ColorRole.Midlight: QColor("#404040"),
        QPalette.ColorRole.Mid: mid,
        QPalette.ColorRole.Dark: QColor("#1a1a1a"),
        QPalette.ColorRole.Shadow: QColor("#000000"),
        QPalette.ColorRole.Highlight: accent,
        QPalette.ColorRole.HighlightedText: QColor("#ffffff"),
        QPalette.ColorRole.Link: QColor("#6cb4ff"),
        QPalette.ColorRole.LinkVisited: QColor("#b78cff"),
    }
    for role, color in roles.items():
        p.setColor(role, color)
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text,
                 QPalette.ColorRole.ButtonText):
        p.setColor(QPalette.ColorGroup.Disabled, role, disabled)
    return p


def apply_theme(app: QApplication, mode: str) -> str:
    """Switch the app to ``mode`` ("light" or "dark"); returns the mode used."""
    global _native_style
    if _native_style is None:
        _native_style = app.style().name()
    if mode == DARK:
        app.setStyle(QStyleFactory.create("Fusion"))
        app.setPalette(dark_palette())
        _set_scheme(app, Qt.ColorScheme.Dark)
    else:
        mode = LIGHT
        style = QStyleFactory.create(_native_style) or QStyleFactory.create("Fusion")
        app.setStyle(style)
        _set_scheme(app, Qt.ColorScheme.Light)
        app.setPalette(style.standardPalette())
    from . import icons
    icons.refresh()
    return mode


def _set_scheme(app: QApplication, scheme) -> None:
    try:  # Qt 6.8+: tells the native style which scheme to draw
        app.styleHints().setColorScheme(scheme)
    except AttributeError:
        pass


def is_dark() -> bool:
    return QApplication.palette().color(QPalette.ColorRole.Window).lightness() < 128
