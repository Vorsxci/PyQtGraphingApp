"""The Settings menu: language, light/dark mode, AutoRecover, housekeeping, and
an About box with version and system details."""

from __future__ import annotations

import platform
import sys
from pathlib import Path

from PyQt6.QtCore import QRectF, QSize, Qt, QUrl, pyqtProperty, pyqtSignal
from PyQt6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QDesktopServices,
    QGuiApplication,
    QPainter,
)
from PyQt6.QtWidgets import (
    QAbstractButton,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from . import __version__, i18n, theme

APP_NAME = "PubliGraph Studio"
CREATOR = "Lucas (GitHub: Vorsxci)"
HOMEPAGE = "https://github.com/Vorsxci/PyQtGraphingApp"


def system_info() -> dict[str, str]:
    """Version and environment details, for the About box and bug reports."""
    import matplotlib
    import numpy
    import pandas
    from PyQt6.QtCore import PYQT_VERSION_STR, QT_VERSION_STR

    frozen = getattr(sys, "frozen", False)
    return {
        "Version": __version__ + (" (exe)" if frozen else ""),
        "Created by": CREATOR,
        "Operating system": f"{platform.system()} {platform.release()} ({platform.version()}), "
                            f"{platform.machine()}",
        "Python": platform.python_version(),
        "Libraries": f"Qt {QT_VERSION_STR}, PyQt {PYQT_VERSION_STR}, matplotlib {matplotlib.__version__}, "
                     f"pandas {pandas.__version__}, NumPy {numpy.__version__}",
    }


def system_info_text() -> str:
    lines = [f"{APP_NAME} {__version__}"]
    lines += [f"{k}: {v}" for k, v in system_info().items() if k != "Version"]
    return "\n".join(lines)


class ToggleSwitch(QAbstractButton):
    """A small on/off slider, like the ones in Windows settings."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pos = 0.0
        self.toggled.connect(lambda on: self._set_pos(1.0 if on else 0.0))

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(40, 20)

    def _get_pos(self) -> float:
        return self._pos

    def _set_pos(self, v: float) -> None:
        self._pos = v
        self.update()

    pos_ = pyqtProperty(float, _get_pos, _set_pos)

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(1, 1, self.width() - 2, self.height() - 2)
        pal = self.palette()
        on = self.isChecked()
        track = pal.color(pal.ColorRole.Highlight) if on else pal.color(pal.ColorRole.Mid)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        d = r.height() - 6
        x = r.left() + 3 + self._pos * (r.width() - d - 6)
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(QRectF(x, r.top() + 3, d, d))
        p.end()


class _ToggleRow(QWidget):
    """Menu row: label on the left, switch on the right; clicking anywhere toggles."""

    toggled = pyqtSignal(bool)

    def __init__(self, text: str, checked: bool) -> None:
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(28, 4, 12, 4)
        self.label = QLabel(text)
        self.switch = ToggleSwitch()
        self.switch.setChecked(checked)
        self.switch.toggled.connect(self.toggled.emit)
        lay.addWidget(self.label)
        lay.addStretch(1)
        lay.addWidget(self.switch)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        self.switch.toggle()


class AboutPanel(QWidget):
    """Info block at the bottom of the Settings menu."""

    def __init__(self) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 6, 12, 8)
        lay.setSpacing(2)
        title = QLabel(f"<b>{APP_NAME}</b>")
        title.setProperty("_i18n_skip", True)
        lay.addWidget(title)
        grid = QWidget()
        g = QVBoxLayout(grid)
        g.setContentsMargins(0, 0, 0, 0)
        g.setSpacing(1)
        self.rows: dict[str, QLabel] = {}
        for key, value in system_info().items():
            row = QHBoxLayout()
            name = QLabel(key)
            name.setMinimumWidth(110)
            name.setEnabled(False)
            val = QLabel(value)
            val.setWordWrap(True)
            val.setMaximumWidth(330)
            val.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            row.addWidget(name, 0, Qt.AlignmentFlag.AlignTop)
            row.addWidget(val, 1)
            g.addLayout(row)
            self.rows[key] = val
        lay.addWidget(grid)
        buttons = QHBoxLayout()
        copy = QPushButton("Copy System Info")
        copy.setToolTip("Copy these details, e.g. to paste into a bug report")
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(system_info_text()))
        site = QPushButton("GitHub")
        site.setProperty("_i18n_skip", True)
        site.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(HOMEPAGE)))
        buttons.addWidget(copy)
        buttons.addWidget(site)
        buttons.addStretch(1)
        lay.addLayout(buttons)


def build_settings_menu(window) -> QMenu:
    """Create the Settings menu for ``window`` (a MainWindow)."""
    settings = window.settings
    menu = QMenu("&Settings", window)

    # language
    lang_menu = menu.addMenu("Display Language")
    group = QActionGroup(menu)
    current = i18n.current_language()
    window.language_actions = {}
    for code, label in i18n.LANGUAGES.items():
        act = QAction(label, menu, checkable=True)
        act.setChecked(code == current)
        act.setProperty("_i18n_src", label)  # language names stay as they are
        act.triggered.connect(lambda _on, c=code: window.set_language(c))
        group.addAction(act)
        lang_menu.addAction(act)
        window.language_actions[code] = act
    from . import icons
    icons.set_icon(lang_menu.menuAction(), "translate")

    # dark mode
    row = _ToggleRow("Dark Mode", theme.is_dark())
    row.toggled.connect(lambda on: window.set_theme(theme.DARK if on else theme.LIGHT))
    dark = QWidgetAction(menu)
    dark.setDefaultWidget(row)
    menu.addAction(dark)
    window.dark_switch = row.switch

    menu.addSeparator()
    window.act_autorecover = QAction("AutoRecover (save a backup every 2 minutes)", menu, checkable=True)
    window.act_autorecover.setChecked(settings.value("autorecover", True) not in (False, "false", "0", 0))
    window.act_autorecover.setToolTip(
        "If PubliGraph Studio or Windows closes unexpectedly, offer your unsaved work back next time")
    window.act_autorecover.toggled.connect(lambda v: settings.setValue("autorecover", bool(v)))
    menu.addAction(window.act_autorecover)
    menu.addAction(window.act_click_format)

    menu.addSeparator()
    updates = window.updates
    window.act_check_updates = menu.addAction("Check for Updates…")
    window.act_check_updates.triggered.connect(lambda: updates.check(manual=True))
    window.act_auto_updates = QAction("Check for Updates at Startup", menu, checkable=True)
    window.act_auto_updates.setChecked(updates.startup_enabled())
    window.act_auto_updates.toggled.connect(updates.set_startup_enabled)
    menu.addAction(window.act_auto_updates)

    menu.addSeparator()
    folder = menu.addAction("Open Settings Folder")
    folder.triggered.connect(lambda: QDesktopServices.openUrl(
        QUrl.fromLocalFile(str(Path(settings.fileName()).parent))))
    reset = menu.addAction("Reset All Settings…")
    reset.triggered.connect(lambda: _reset_settings(window))

    menu.addSeparator()
    about = QWidgetAction(menu)
    window.about_panel = AboutPanel()
    about.setDefaultWidget(window.about_panel)
    menu.addAction(about)
    return menu


def _reset_settings(window) -> None:
    answer = QMessageBox.question(
        window, "Reset all settings?",
        "Forget recent files, export choices, language and appearance? "
        "Your projects and data are not touched.")
    if answer != QMessageBox.StandardButton.Yes:
        return
    window.settings.clear()
    window.settings.sync()
    window.set_language(i18n.DEFAULT)
    window.set_theme(theme.DARK if theme.system_prefers_dark() else theme.LIGHT)
