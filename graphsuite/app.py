"""Application entry point: ``python -m graphsuite``, ``graphsuite`` or PubliGraphStudio.exe."""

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

            box = QMessageBox(QMessageBox.Icon.Critical, "PubliGraph Studio error", str(exc) or exc_type.__name__)
            box.setDetailedText(text)
            box.exec()
        except Exception:
            pass

    sys.excepthook = hook


def self_test(csv_path: str, out_dir: str) -> int:
    """Exercise every export path (used by CI on the built exe).

    Writes ``self-test.log`` in ``out_dir``; returns 0 when everything worked.
    """
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    log: list[str] = []
    ok = True
    try:
        from PyQt6.QtWidgets import QApplication

        from . import plotter
        from .main_window import MainWindow

        app = QApplication.instance() or QApplication([sys.argv[0]])
        w = MainWindow()
        w.load_path(csv_path)
        spec = w.current_spec()
        df = w.graph_df(w.dataset_combo.currentText(), spec)
        for ext in ("png", "jpg", "svg", "pdf"):
            plotter.export(df, spec, str(out / f"graph.{ext}"), dpi=100)
            log.append(f"graph.{ext} ok")
        from . import sif_reader  # noqa: F401 - bundled for Andor .sif files
        heat = spec.copy()
        heat.chart_family, heat.variant = "Heatmap", "Heatmap"
        plotter.export(df, heat, str(out / "heatmap.png"), dpi=100)
        log.append("heatmap + sif reader ok")
        for family, variant in (("3D", "3D Surface"), ("Polar", "Radar"),
                                ("Statistical", "Violin")):
            other = spec.copy()
            other.chart_family, other.variant = family, variant
            plotter.export(df, other, str(out / f"{family.lower()}.png"), dpi=80)
        log.append("3D, polar and statistical charts ok")
        fitted = spec.copy()
        fitted.chart_family, fitted.variant = "X Y (Scatter)", "Peak Fit (Deconvolution)"
        plotter.export(df, fitted, str(out / "peakfit.png"), dpi=80)
        for name in fitted.y:
            st = fitted.series_style(name)
            st.trendline, st.trend_confidence = "sigmoid", True
            st.smooth_method = "akima"
        fitted.variant = "Scatter with Smooth Lines"
        plotter.export(df, fitted, str(out / "fits.png"), dpi=80)
        log.append("SciPy fits, peak fit and splines ok")
        log.append(f"copy graph: {w.copy_graph()}")
        w.sheets.setCurrentIndex(w.FIGURE_SHEET)
        item = w.figure_tab.add_graph(w.graphs[0].uid)
        if not item.svg:
            raise RuntimeError(f"figure graph not drawn: {item.missing}")
        for ext in ("png", "jpg", "svg"):
            w.figure_tab.export(out / f"figure.{ext}", dpi=100)
            log.append(f"figure.{ext} ok")
        from . import __version__, icons, theme
        missing = [n for n in icons.available() if icons.icon(n).isNull()]
        if not icons.available() or missing:
            raise RuntimeError(f"icons not bundled or unreadable: {missing or 'none found'}")
        log.append(f"{len(icons.available())} icons ok")
        w.set_theme(theme.DARK)
        w.set_theme(theme.LIGHT)
        w.set_language("ja")
        w.set_language("en")
        log.append(f"theme + language ok, version {__version__}")
        # Excel: write a small workbook (in the output folder) and open it like a user would
        import openpyxl
        import pandas as pd
        import xlrd  # noqa: F401 - bundled for old .xls workbooks

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Data"
        ws.append([str(c) for c in df.columns])
        for row in df.head(20).itertuples(index=False):
            ws.append([None if pd.isna(v) else (v.item() if hasattr(v, "item") else v) for v in row])
        wb.save(out / "self-test.xlsx")
        n = len(w.registry)
        w.sheet_chooser = lambda path, parent: ("Data", None)  # never block CI on a dialog
        w.load_path(out / "self-test.xlsx")
        if len(w.registry) != n + 1:
            raise RuntimeError("the Excel workbook did not load")
        log.append("excel workbook ok")
        w.close()
        app.processEvents()
    except Exception:  # noqa: BLE001 - report anything
        ok = False
        log.append(traceback.format_exc())
    log.append("PASS" if ok else "FAIL")
    (out / "self-test.log").write_text("\n".join(log), encoding="utf-8")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    if len(argv) >= 4 and argv[1] == "--self-test":
        import matplotlib

        matplotlib.use("QtAgg")
        return self_test(argv[2], argv[3])
    _set_windows_app_id()

    import matplotlib

    matplotlib.use("QtAgg")
    from PyQt6.QtGui import QIcon
    from PyQt6.QtWidgets import QApplication

    from .main_window import MainWindow

    app = QApplication(argv)
    app.setApplicationName("PubliGraph Studio")
    if ICON_PATH.exists():
        app.setWindowIcon(QIcon(str(ICON_PATH)))
    _install_error_dialog()
    window = MainWindow()
    for path in argv[1:]:  # allow `graphsuite data.csv` (or dropping a CSV on the .exe) to open files
        window.load_path(path)
    window.show()
    from PyQt6.QtCore import QTimer
    QTimer.singleShot(300, window.offer_recovery)  # unsaved work from a crash
    QTimer.singleShot(3000, window.updates.check_on_startup)  # newer release on GitHub?
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
