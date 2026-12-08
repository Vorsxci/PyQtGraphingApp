"""Application entry point: ``python -m graphsuite``, ``graphsuite`` or PubliGraphSuite.exe."""

from __future__ import annotations

import sys
import traceback
from pathlib import Path

ICON_PATH = Path(__file__).resolve().parent / "resources" / "icon.png"
# Lets Windows group the window under its own taskbar button and pin it with
# the right icon, instead of lumping it in with python.exe.
APP_USER_MODEL_ID = "PubliGraphSuite.PubliGraphSuite"


def _set_windows_app_id() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:  # pragma: no cover - cosmetic only
        pass


def _install_error_dialog() -> None:
    """Show unexpected errors in a dialog: the .exe has no console to print to."""

    def hook(exc_type, exc, tb):
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        if sys.stderr is not None:
            sys.stderr.write(text)
        try:
            from PyQt6.QtWidgets import QMessageBox

            box = QMessageBox(QMessageBox.Icon.Critical, "PubliGraph Suite error", str(exc) or exc_type.__name__)
            box.setDetailedText(text)
            box.exec()
        except Exception:
            pass

    sys.excepthook = hook


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    _set_windows_app_id()

    import matplotlib

    matplotlib.use("QtAgg")
    from PyQt6.QtGui import QIcon
    from PyQt6.QtWidgets import QApplication

    from .main_window import MainWindow

    app = QApplication(argv)
    app.setApplicationName("PubliGraph Suite")
    if ICON_PATH.exists():
        app.setWindowIcon(QIcon(str(ICON_PATH)))
    _install_error_dialog()
    window = MainWindow()
    for path in argv[1:]:  # allow `graphsuite data.csv` (or dropping a CSV on the .exe) to open files
        window.load_path(path)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
