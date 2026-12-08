"""Smoke test of the Qt window (runs headless; skipped when PyQt6 is missing)."""

import pytest

pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtWidgets import QApplication  # noqa: E402

from conftest import EXAMPLES  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_window_loads_csv_and_switches_variants(qapp, tmp_path, monkeypatch):
    from PyQt6.QtCore import QSettings

    from graphsuite.main_window import MainWindow

    QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope, str(tmp_path))
    w = MainWindow()
    w.load_path(EXAMPLES / "monthly_sales.csv")
    spec = w.current_spec()
    assert spec.x == "month" and spec.y == ["north", "south", "east", "west"]
    assert w.render_label.text().startswith("Rendered")

    w.family_combo.setCurrentText("Bar/Column")
    w.variant_combo.setCurrentText("Stacked Column")
    w.render()
    assert w.current_spec().variant == "Stacked Column"
    assert w.render_label.text().startswith("Rendered")
    assert len(w.figure.axes[0].patches) == 24

    out = tmp_path / "out.png"
    from graphsuite import plotter
    plotter.export(w.registry.get("monthly_sales"), w.current_spec(), str(out))
    assert out.exists()
    w.close()


def test_grouped_long_format(qapp):
    from graphsuite.main_window import MainWindow

    w = MainWindow()
    w.load_path(EXAMPLES / "long_format_experiment.csv")
    w.x_combo.setCurrentText("time_h")
    w.group_combo.setCurrentText("condition")
    w.agg_combo.setCurrentText("mean")
    w.err_combo.setCurrentText("sem")
    w.render()
    spec = w.current_spec()
    assert spec.group == "condition" and spec.y == ["signal"]
    assert w.render_label.text().startswith("Rendered"), w.render_label.text()
    w.close()
