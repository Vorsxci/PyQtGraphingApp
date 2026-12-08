"""Application entry point: ``python -m graphsuite`` or ``graphsuite``."""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)

    import matplotlib

    matplotlib.use("QtAgg")
    from PyQt6.QtWidgets import QApplication

    from .main_window import MainWindow

    app = QApplication(argv)
    app.setApplicationName("Graph Suite")
    window = MainWindow()
    for path in argv[1:]:  # allow `graphsuite data.csv` to open files directly
        window.load_path(path)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
