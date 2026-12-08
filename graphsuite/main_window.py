"""Main application window: top bar, left inspector, centre canvas, status bar.

This is the only module (with :mod:`graphsuite.app`) that imports Qt. It
builds a :class:`ChartSpec` from the widgets and hands it to the plotter.
"""

from __future__ import annotations

from pathlib import Path

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.figure import Figure
from PyQt6.QtCore import QSettings, Qt, QTimer
from PyQt6.QtGui import QAction, QKeySequence
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from . import plotter
from .chart_spec import AGGREGATIONS, CHART_FAMILIES, ERROR_BARS, ChartSpec, StyleOptions
from .data_loader import DatasetRegistry, numeric_columns, summarize

NONE = "(none)"
ROW_INDEX = "(row number)"


class MainWindow(QMainWindow):
    def __init__(self, registry: DatasetRegistry | None = None) -> None:
        super().__init__()
        self.setWindowTitle("Graph Suite")
        self.resize(1280, 800)
        self.registry = registry or DatasetRegistry()
        self.settings = QSettings("GraphSuite", "GraphSuite")
        self._updating = False  # suppress renders while repopulating widgets

        self._render_timer = QTimer(self, singleShot=True, interval=120)
        self._render_timer.timeout.connect(self.render)

        self._build_canvas()
        self._build_inspector()
        self._build_top_bar()
        self._build_status_bar()

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self.inspector_scroll)
        splitter.addWidget(self.stage)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([320, 960])
        self.setCentralWidget(splitter)
        self._show_placeholder()

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------

    def _build_canvas(self) -> None:
        self.figure = Figure(figsize=(6.4, 4.0), dpi=100)
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.nav_toolbar = NavigationToolbar2QT(self.canvas, self)
        self.stage = QWidget()
        lay = QVBoxLayout(self.stage)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.nav_toolbar)
        lay.addWidget(self.canvas, 1)

    def _build_top_bar(self) -> None:
        bar = QToolBar("Main")
        bar.setMovable(False)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, bar)

        self.act_open = QAction("Open CSV…", self, shortcut=QKeySequence.StandardKey.Open)
        self.act_open.triggered.connect(self.open_files)
        self.act_reload = QAction("Reload", self, shortcut=QKeySequence("F5"))
        self.act_reload.triggered.connect(self.reload_current)
        self.act_export = QAction("Export…", self, shortcut=QKeySequence("Ctrl+E"))
        self.act_export.triggered.connect(self.export_figure)
        bar.addAction(self.act_open)
        bar.addAction(self.act_reload)
        bar.addSeparator()

        bar.addWidget(QLabel(" Chart: "))
        self.family_combo = QComboBox()
        self.family_combo.addItems(CHART_FAMILIES)
        self.family_combo.currentTextChanged.connect(self._family_changed)
        bar.addWidget(self.family_combo)
        self.variant_combo = QComboBox()
        self.variant_combo.setMinimumContentsLength(18)
        self.variant_combo.currentTextChanged.connect(self.schedule_render)
        bar.addWidget(self.variant_combo)
        self._family_changed(self.family_combo.currentText())
        bar.addSeparator()
        bar.addAction(self.act_export)

        # File menu with recent files
        file_menu = self.menuBar().addMenu("&File")
        file_menu.addAction(self.act_open)
        self.recent_menu = file_menu.addMenu("Open &Recent")
        file_menu.addAction(self.act_reload)
        file_menu.addAction(self.act_export)
        file_menu.addSeparator()
        quit_act = QAction("Quit", self, shortcut=QKeySequence.StandardKey.Quit)
        quit_act.triggered.connect(self.close)
        file_menu.addAction(quit_act)
        self._load_recent_from_settings()

    def _build_inspector(self) -> None:
        panel = QWidget()
        col = QVBoxLayout(panel)

        # -- Data mapping
        box = QGroupBox("Data Mapping")
        form = QFormLayout(box)
        self.dataset_combo = QComboBox()
        self.dataset_combo.currentTextChanged.connect(self._dataset_changed)
        self.x_combo = QComboBox()
        self.x_combo.currentTextChanged.connect(self.schedule_render)
        self.y_list = QListWidget()
        self.y_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.y_list.setMinimumHeight(110)
        self.y_list.itemSelectionChanged.connect(self.schedule_render)
        self.group_combo = QComboBox()
        self.group_combo.currentTextChanged.connect(self.schedule_render)
        form.addRow("Dataset", self.dataset_combo)
        form.addRow("X", self.x_combo)
        form.addRow("Y (multi-select)", self.y_list)
        form.addRow("Group by", self.group_combo)
        col.addWidget(box)

        # -- Transforms
        box = QGroupBox("Transforms && Stats")
        form = QFormLayout(box)
        self.agg_combo = QComboBox()
        self.agg_combo.addItems(AGGREGATIONS)
        self.agg_combo.currentTextChanged.connect(self._agg_changed)
        self.err_combo = QComboBox()
        self.err_combo.addItems(ERROR_BARS)
        self.err_combo.currentTextChanged.connect(self.schedule_render)
        self.sort_check = QCheckBox("Sort by X")
        self.sort_check.toggled.connect(self.schedule_render)
        form.addRow("Aggregate per X", self.agg_combo)
        form.addRow("Error bars", self.err_combo)
        form.addRow(self.sort_check)
        col.addWidget(box)
        self._agg_changed(self.agg_combo.currentText())

        # -- Labels & style
        defaults = StyleOptions()
        box = QGroupBox("Labels && Style")
        form = QFormLayout(box)
        self.title_edit = QLineEdit()
        self.xlabel_edit = QLineEdit()
        self.ylabel_edit = QLineEdit()
        for w, ph in ((self.title_edit, "No title"), (self.xlabel_edit, "Auto"),
                      (self.ylabel_edit, "Auto")):
            w.setPlaceholderText(ph)
            w.textChanged.connect(self.schedule_render)
        self.palette_combo = QComboBox()
        self.palette_combo.addItems(plotter.PALETTES)
        self.palette_combo.currentTextChanged.connect(self.schedule_render)
        self.font_spin = self._spin(6, 24, defaults.font_size, 0.5)
        self.lw_spin = self._spin(0.25, 6, defaults.line_width, 0.25)
        self.legend_check = QCheckBox("Legend")
        self.legend_check.setChecked(defaults.legend)
        self.grid_check = QCheckBox("Grid")
        self.grid_check.setChecked(defaults.grid)
        for c in (self.legend_check, self.grid_check):
            c.toggled.connect(self.schedule_render)
        form.addRow("Title", self.title_edit)
        form.addRow("X label", self.xlabel_edit)
        form.addRow("Y label", self.ylabel_edit)
        form.addRow("Palette", self.palette_combo)
        form.addRow("Font size", self.font_spin)
        form.addRow("Line width", self.lw_spin)
        form.addRow(self.legend_check)
        form.addRow(self.grid_check)
        col.addWidget(box)

        # -- Render control
        self.live_check = QCheckBox("Live update")
        self.live_check.setChecked(True)
        self.render_btn = QPushButton("Render")
        self.render_btn.clicked.connect(self.render)
        col.addWidget(self.live_check)
        col.addWidget(self.render_btn)
        col.addStretch(1)

        self.inspector_scroll = QScrollArea()
        self.inspector_scroll.setWidgetResizable(True)
        self.inspector_scroll.setWidget(panel)
        self.inspector_scroll.setMinimumWidth(260)

    def _spin(self, lo: float, hi: float, val: float, step: float) -> QDoubleSpinBox:
        s = QDoubleSpinBox()
        s.setRange(lo, hi)
        s.setSingleStep(step)
        s.setValue(val)
        s.valueChanged.connect(self.schedule_render)
        return s

    def _build_status_bar(self) -> None:
        sb = self.statusBar()
        self.data_label = QLabel("No dataset loaded")
        self.spec_label = QLabel("")
        self.render_label = QLabel("")
        sb.addWidget(self.data_label)
        sb.addWidget(QLabel(" | "))
        sb.addWidget(self.spec_label, 1)
        sb.addPermanentWidget(self.render_label)

    # ------------------------------------------------------------------
    # Data
    # ------------------------------------------------------------------

    def open_files(self) -> None:
        start = self.settings.value("last_dir", str(Path.home()))
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Open CSV", start, "Data files (*.csv *.tsv *.txt);;All files (*)")
        for p in paths:
            self.load_path(p)

    def load_path(self, path: str | Path) -> None:
        try:
            ds = self.registry.load(path)
        except Exception as exc:  # noqa: BLE001 - show any parser error to the user
            QMessageBox.warning(self, "Could not load file", f"{path}\n\n{exc}")
            return
        self.settings.setValue("last_dir", str(Path(path).resolve().parent))
        self.settings.setValue("recent_files", self.registry.recent_files)
        self._refresh_recent_menu()
        self._updating = True
        if self.dataset_combo.findText(ds.key) < 0:
            self.dataset_combo.addItem(ds.key)
        self._updating = False
        if self.dataset_combo.currentText() == ds.key:
            self._dataset_changed(ds.key)
        else:
            self.dataset_combo.setCurrentText(ds.key)

    def reload_current(self) -> None:
        key = self.dataset_combo.currentText()
        if key not in self.registry:
            return
        try:
            self.registry.reload(key)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Reload failed", str(exc))
            return
        self._dataset_changed(key, keep_selection=True)
        self.render_label.setText("Reloaded")

    def _dataset_changed(self, key: str, keep_selection: bool = False) -> None:
        if self._updating or key not in self.registry:
            return
        df = self.registry.get(key)
        cols = [str(c) for c in df.columns]
        nums = numeric_columns(df)
        prev = (self.x_combo.currentText(), self._selected_y(), self.group_combo.currentText())

        self._updating = True
        self.x_combo.clear()
        self.x_combo.addItems([ROW_INDEX, *cols])
        self.group_combo.clear()
        self.group_combo.addItems([NONE, *cols])
        self.y_list.clear()
        for c in nums:
            self.y_list.addItem(QListWidgetItem(c))

        if keep_selection and prev[0] in cols:
            self.x_combo.setCurrentText(prev[0])
            self.group_combo.setCurrentText(prev[2] if prev[2] in cols else NONE)
            wanted = set(prev[1])
        else:
            # Sensible defaults: first column as X, remaining numeric columns as Y.
            self.x_combo.setCurrentText(cols[0] if cols else ROW_INDEX)
            wanted = set([c for c in nums if c != self.x_combo.currentText()][:6])
        for i in range(self.y_list.count()):
            item = self.y_list.item(i)
            item.setSelected(item.text() in wanted)
        self._updating = False

        self.data_label.setText(f"{key}: {summarize(df)}")
        self.render()

    def _load_recent_from_settings(self) -> None:
        stored = self.settings.value("recent_files", []) or []
        if isinstance(stored, str):
            stored = [stored]
        if not self.registry.recent_files:
            self.registry.recent_files = [str(p) for p in stored]
        self._refresh_recent_menu()

    def _refresh_recent_menu(self) -> None:
        self.recent_menu.clear()
        for p in self.registry.recent_files:
            act = self.recent_menu.addAction(p)
            act.triggered.connect(lambda _=False, path=p: self.load_path(path))
        self.recent_menu.setEnabled(bool(self.registry.recent_files))

    # ------------------------------------------------------------------
    # Spec + rendering
    # ------------------------------------------------------------------

    def _family_changed(self, family: str) -> None:
        self.variant_combo.blockSignals(True)
        self.variant_combo.clear()
        self.variant_combo.addItems(CHART_FAMILIES.get(family, []))
        self.variant_combo.blockSignals(False)
        self.schedule_render()

    def _agg_changed(self, agg: str) -> None:
        self.err_combo.setEnabled(agg not in ("none", "count"))
        self.schedule_render()

    def _selected_y(self) -> list[str]:
        # Keep column order rather than click order.
        return [self.y_list.item(i).text() for i in range(self.y_list.count())
                if self.y_list.item(i).isSelected()]

    def current_spec(self) -> ChartSpec:
        x = self.x_combo.currentText()
        group = self.group_combo.currentText()
        y = self._selected_y()
        if group not in ("", NONE) and len(y) > 1:
            y = y[:1]  # group-by plots one measure split by group
        agg = self.agg_combo.currentText()
        return ChartSpec(
            chart_family=self.family_combo.currentText(),
            variant=self.variant_combo.currentText(),
            dataset_key=self.dataset_combo.currentText() or None,
            x=None if x in ("", ROW_INDEX) else x,
            y=y,
            group=None if group in ("", NONE) else group,
            transforms={
                "aggregate": agg,
                "error_bars": self.err_combo.currentText() if self.err_combo.isEnabled() else "none",
                "sort_x": self.sort_check.isChecked(),
            },
            style=StyleOptions(
                title=self.title_edit.text(),
                xlabel=self.xlabel_edit.text(),
                ylabel=self.ylabel_edit.text(),
                legend=self.legend_check.isChecked(),
                grid=self.grid_check.isChecked(),
                font_size=self.font_spin.value(),
                line_width=self.lw_spin.value(),
                palette=self.palette_combo.currentText(),
            ),
        )

    def schedule_render(self, *_args) -> None:
        if self._updating or not hasattr(self, "live_check"):
            return
        if self.live_check.isChecked():
            self._render_timer.start()

    def render(self) -> None:
        if self._updating or not hasattr(self, "render_label"):
            return
        key = self.dataset_combo.currentText()
        if key not in self.registry:
            self._show_placeholder()
            return
        spec = self.current_spec()
        self.spec_label.setText(spec.summary())
        try:
            data = plotter.draw(self.figure, self.registry.get(key), spec)
        except Exception as exc:  # noqa: BLE001 - surface any plotting problem
            self._show_message(str(exc))
            self.render_label.setText("⚠ " + str(exc).splitlines()[0])
            return
        self.canvas.draw_idle()
        status = "Rendered"
        if data.dropped_rows:
            status += f" ({data.dropped_rows} rows with missing values skipped)"
        self.render_label.setText(status)

    def _show_placeholder(self) -> None:
        self._show_message("Open a CSV file to start  (Ctrl+O)")

    def _show_message(self, text: str) -> None:
        self.figure.clear()
        self.figure.text(0.5, 0.5, text, ha="center", va="center", color="#666666", wrap=True)
        self.canvas.draw_idle()

    # ------------------------------------------------------------------
    # Export
    # ------------------------------------------------------------------

    def export_figure(self) -> None:
        key = self.dataset_combo.currentText()
        if key not in self.registry:
            return
        start = str(Path(self.settings.value("last_dir", str(Path.home()))) / f"{key}.png")
        path, _ = QFileDialog.getSaveFileName(
            self, "Export figure", start,
            "PNG image (*.png);;SVG vector (*.svg);;PDF (*.pdf)")
        if not path:
            return
        spec = self.current_spec()
        try:
            plotter.export(self.registry.get(key), spec, path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Export failed", str(exc))
            return
        self.render_label.setText(f"Exported {Path(path).name}")
