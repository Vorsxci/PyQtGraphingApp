"""Toolbar and menu icons (Microsoft Fluent UI System Icons, MIT licence).

The SVGs in ``resources/icons`` are drawn in one dark grey. They are recoloured
to the current text colour when loaded, so they read well in light and dark
mode; :func:`refresh` re-applies them after the theme changes.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PyQt6.QtCore import QByteArray, QRectF, Qt
from PyQt6.QtGui import QGuiApplication, QIcon, QPainter, QPalette, QPixmap

ICON_DIR = Path(__file__).resolve().parent / "resources" / "icons"
_SOURCE_GREY = "#212121"
_SIZES = (16, 20, 24, 32, 48)

_users: list[tuple[object, str]] = []  # strong refs; deleted Qt objects are dropped


def _text_color() -> str:
    return QGuiApplication.palette().color(QPalette.ColorRole.ButtonText).name()


@lru_cache(maxsize=256)
def _icon(name: str, color: str) -> QIcon:
    from PyQt6.QtSvg import QSvgRenderer

    path = ICON_DIR / f"{name}.svg"
    if not path.exists():
        return QIcon()
    svg = path.read_text(encoding="utf-8").replace(_SOURCE_GREY, color)
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    icon = QIcon()
    for size in _SIZES:
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        renderer.render(p, QRectF(0, 0, size, size))
        p.end()
        icon.addPixmap(pm)
    return icon


def icon(name: str) -> QIcon:
    """The named icon (file stem in ``resources/icons``) in the theme's text colour."""
    return _icon(name, _text_color())


def set_icon(obj, name: str) -> None:
    """``obj.setIcon(icon(name))`` now and again whenever the theme changes."""
    obj.setIcon(icon(name))
    _users.append((obj, name))


def refresh() -> None:
    alive = []
    for obj, name in _users:
        try:
            obj.setIcon(icon(name))
        except RuntimeError:  # the Qt object was deleted
            continue
        alive.append((obj, name))
    _users[:] = alive


def available() -> list[str]:
    return sorted(p.stem for p in ICON_DIR.glob("*.svg"))
