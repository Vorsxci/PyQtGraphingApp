"""Main application window.

Layout (Excel-like):

* Top bar: Open / Reload, **Change Chart Type…**, **Add Chart Element ▾**,
  Format Pane toggle, Export.
* Left: data mapping (dataset, X, Y series, group, aggregation).
* Centre: matplotlib toolbar + canvas. Click any part of the chart to format it.
* Right: the **Format** pane for the selected element.
* Bottom: status bar (dataset summary, chart summary, render status).

The window owns one :class:`ChartSpec` (``self.spec``); every control edits it
and the Qt-free plotter draws it.
"""

from __future__ import annotations

from pathlib import Path

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.figure import Figure
from PyQt6.QtCore import QSettings, Qt, QTimer
from PyQt6.QtGui import QAction, QActionGroup, QKeySequence
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDockWidget,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import plotter
from .chart_spec import AGGREGATIONS, DATA_LABEL_POSITIONS, ERROR_BAR_KINDS, ChartSpec
from .chart_type_dialog import ChangeChartTypeDialog
from .data_loader import (
    DatasetRegistry,
    guess_error_column,
    guess_x_column,
    is_error_column,
    numeric_columns,
    summarize,
)
from .format_pane import FormatPane
from .tools import AnnotationController, ToolPalette

NONE = "(none)"
ROW_INDEX = "(row number)"

ELEMENT_NAMES = {
    "chart_area": "Chart Area", "plot_area": "Plot Area", "title": "Chart Title",
    "axis_title_x": "Horizontal Axis Title", "axis_title_y": "Vertical Axis Title",
    "x_axis": "Horizontal Axis", "y_axis": "Vertical Axis", "legend": "Legend",
}


class MainWindow(QMainWindow):
    def __init__(self, registry: DatasetRegistry | None = None) -> None:
        super().__init__()
        self.setWindowTitle("Graph Suite")
        self.resize(1440, 860)
        self.registry = registry or DatasetRegistry()
        self.settings = QSettings("GraphSuite", "GraphSuite")
        self.spec = ChartSpec()
        self.last_data = None  # PlotData of the last successful render
        self._updating = False  # suppress renders while repopulating widgets
        self._pane_context: tuple | None = None

        self._render_timer = QTimer(self, singleShot=True, interval=150)
        self._render_timer.timeout.connect(self.render)

        self._build_canvas()
        self._build_inspector()
        self._build_format_pane()
        self._build_top_bar()
        self._build_status_bar()
        self.annotator = AnnotationController(self, self.tool_palette, self.selection_label.setText)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self.inspector_scroll)
        splitter.addWidget(self.stage)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([280, 900])
        self.setCentralWidget(splitter)
        self._show_placeholder()

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------

    def _build_canvas(self) -> None:
        self.figure = Figure(figsize=(6.4, 4.0), dpi=100)
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.canvas.setToolTip("Click any part of the chart to format it")
        self.canvas.mpl_connect("button_press_event", self._canvas_clicked)
        self.nav_toolbar = NavigationToolbar2QT(self.canvas, self)
        self.stage = QWidget()
        lay = QVBoxLayout(self.stage)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.nav_toolbar)
        lay.addWidget(self.canvas, 1)

    def _build_format_pane(self) -> None:
        self.format_pane = FormatPane()
        self.format_pane.changed.connect(self.schedule_render)
        self.format_dock = QDockWidget("Format", self)
        self.format_dock.setObjectName("FormatDock")
        self.format_dock.setWidget(self.format_pane)
        self.format_dock.setAllowedAreas(Qt.DockWidgetArea.RightDockWidgetArea |
                                         Qt.DockWidgetArea.LeftDockWidgetArea)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.format_dock)
        self.resizeDocks([self.format_dock], [320], Qt.Orientation.Horizontal)

    def _build_top_bar(self) -> None:
        bar = QToolBar("Main")
        bar.setObjectName("MainToolbar")
        bar.setMovable(False)
        bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, bar)

        self.act_open = QAction("Open CSV…", self, shortcut=QKeySequence.StandardKey.Open)
        self.act_open.triggered.connect(self.open_files)
        self.act_reload = QAction("Reload", self, shortcut=QKeySequence("F5"))
        self.act_reload.triggered.connect(self.reload_current)
        self.act_chart_type = QAction("Change Chart Type…", self, shortcut=QKeySequence("Ctrl+T"))
        self.act_chart_type.triggered.connect(self.change_chart_type)
        self.act_format = self.format_dock.toggleViewAction()
        self.act_format.setText("Format Pane")
        self.act_format.setShortcut(QKeySequence("Ctrl+1"))
        self.act_export = QAction("Export…", self, shortcut=QKeySequence("Ctrl+E"))
        self.act_export.triggered.connect(self.export_figure)

        bar.addAction(self.act_open)
        bar.addAction(self.act_reload)
        bar.addSeparator()
        bar.addAction(self.act_chart_type)
        self.elements_button = QToolButton()
        self.elements_button.setText("Add Chart Element")
        self.elements_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.elements_menu = QMenu(self)
        self.elements_menu.aboutToShow.connect(self._populate_elements_menu)
        self.elements_button.setMenu(self.elements_menu)
        bar.addWidget(self.elements_button)
        bar.addAction(self.act_format)
        self.chart_label = QLabel()
        self.chart_label.setStyleSheet("color: #555; padding-left: 8px;")
        bar.addWidget(self.chart_label)
        bar.addSeparator()
        bar.addAction(self.act_export)

        undo = QAction("Undo Annotation", self, shortcut=QKeySequence.StandardKey.Undo)
        undo.triggered.connect(lambda: self.annotator.undo())
        esc = QAction("Stop Tool", self, shortcut=QKeySequence("Esc"))
        esc.triggered.connect(lambda: self.tool_palette.set_active(None))
        self.addActions([undo, esc])

        file_menu = self.menuBar().addMenu("&File")
        file_menu.addAction(self.act_open)
        self.recent_menu = file_menu.addMenu("Open &Recent")
        file_menu.addAction(self.act_reload)
        file_menu.addAction(self.act_export)
        file_menu.addSeparator()
        quit_act = QAction("Quit", self, shortcut=QKeySequence.StandardKey.Quit)
        quit_act.triggered.connect(self.close)
        file_menu.addAction(quit_act)
        chart_menu = self.menuBar().addMenu("&Chart")
        chart_menu.addAction(self.act_chart_type)
        chart_menu.addMenu(self.elements_menu).setText("Add Chart Element")
        chart_menu.addAction(self.act_format)
        self._load_recent_from_settings()
        self._update_chart_label()

    def _build_inspector(self) -> None:
        panel = QWidget()
        col = QVBoxLayout(panel)

        box = QGroupBox("Data")
        form = QFormLayout(box)
        self.dataset_combo = QComboBox()
        self.dataset_combo.currentTextChanged.connect(self._dataset_changed)
        self.x_combo = QComboBox()
        self.x_combo.currentTextChanged.connect(self._mapping_changed)
        self.y_list = QListWidget()
        self.y_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.y_list.setMinimumHeight(130)
        self.y_list.itemSelectionChanged.connect(self._mapping_changed)
        self.group_combo = QComboBox()
        self.group_combo.currentTextChanged.connect(self._mapping_changed)
        form.addRow("Dataset", self.dataset_combo)
        form.addRow("X values", self.x_combo)
        form.addRow("Series (Y)", self.y_list)
        form.addRow("Group by", self.group_combo)
        hint = QLabel("Ctrl/Shift-click to pick several series.")
        hint.setStyleSheet("color: #777;")
        form.addRow(hint)
        col.addWidget(box)

        box = QGroupBox("Summarize")
        form = QFormLayout(box)
        self.agg_combo = QComboBox()
        self.agg_combo.addItems(AGGREGATIONS)
        self.agg_combo.currentTextChanged.connect(self._mapping_changed)
        self.sort_check = QCheckBox("Sort by X")
        self.sort_check.toggled.connect(self._mapping_changed)
        form.addRow("Aggregate per X", self.agg_combo)
        form.addRow(self.sort_check)
        col.addWidget(box)

        box = QGroupBox("Tools")
        box_lay = QVBoxLayout(box)
        self.tool_palette = ToolPalette()
        box_lay.addWidget(self.tool_palette)
        col.addWidget(box)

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
        self.inspector_scroll.setMinimumWidth(230)

    def _build_status_bar(self) -> None:
        sb = self.statusBar()
        self.data_label = QLabel("No dataset loaded")
        self.spec_label = QLabel("")
        self.selection_label = QLabel("")
        self.render_label = QLabel("")
        sb.addWidget(self.data_label)
        sb.addWidget(QLabel(" | "))
        sb.addWidget(self.spec_label, 1)
        sb.addPermanentWidget(self.selection_label)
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
            # Sensible defaults: a time/dose-like column (or the first) as X; other
            # numeric columns as series, leaving out ones that look like error columns
            # (e.g. "S1 stdev"), which are linked to their series for error bars.
            x = guess_x_column(df) or ROW_INDEX
            self.x_combo.setCurrentText(x)
            wanted = set([c for c in nums if c != x and not is_error_column(cols, c)][:8])
            for c in nums:
                err = guess_error_column(cols, c)
                if err:
                    self.spec.series_style(c).error_column = err
        for i in range(self.y_list.count()):
            item = self.y_list.item(i)
            item.setSelected(item.text() in wanted)
        self._updating = False

        self.data_label.setText(f"{key}: {summarize(df)}")
        self._mapping_changed()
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
    # Spec editing
    # ------------------------------------------------------------------

    def _selected_y(self) -> list[str]:
        # Keep column order rather than click order.
        return [self.y_list.item(i).text() for i in range(self.y_list.count())
                if self.y_list.item(i).isSelected()]

    def _mapping_changed(self, *_args) -> None:
        if self._updating:
            return
        s = self.spec
        x = self.x_combo.currentText()
        group = self.group_combo.currentText()
        y = self._selected_y()
        if group not in ("", NONE) and len(y) > 1:
            y = y[:1]  # group-by plots one measure split by group
        s.dataset_key = self.dataset_combo.currentText() or None
        s.x = None if x in ("", ROW_INDEX) else x
        s.y = y
        s.group = None if group in ("", NONE) else group
        s.transforms["aggregate"] = self.agg_combo.currentText()
        s.transforms["sort_x"] = self.sort_check.isChecked()
        self.schedule_render()

    def current_spec(self) -> ChartSpec:
        """The spec being edited (with the latest data mapping applied)."""
        self._mapping_changed()
        return self.spec

    def change_chart_type(self) -> None:
        key = self.dataset_combo.currentText()
        df = self.registry.get(key) if key in self.registry else None
        dlg = ChangeChartTypeDialog(df, self.current_spec(), self)
        if dlg.exec():
            self.set_chart_type(*dlg.selection())

    def set_chart_type(self, family: str, variant: str) -> None:
        self.spec.chart_family, self.spec.variant = family, variant
        self._update_chart_label()
        self.render()

    def _update_chart_label(self) -> None:
        self.chart_label.setText(f"{self.spec.chart_family} › {self.spec.variant}")

    # -- Add Chart Element menu ---------------------------------------------

    def _populate_elements_menu(self) -> None:
        m = self.elements_menu
        m.clear()
        el, s = self.spec.elements, self.spec.style

        def toggle(menu: QMenu, text: str, attr: str) -> None:
            a = menu.addAction(text)
            a.setCheckable(True)
            a.setChecked(getattr(el, attr))
            a.toggled.connect(lambda on: self._set_element(attr, on))

        def choice(menu: QMenu, options: list[tuple[str, object]], attr: str) -> None:
            group = QActionGroup(menu)
            for text, value in options:
                a = menu.addAction(text)
                a.setCheckable(True)
                a.setChecked(getattr(el, attr) == value)
                group.addAction(a)
                a.triggered.connect(lambda _=False, v=value: self._set_element(attr, v))

        sub = m.addMenu("Axes")
        toggle(sub, "Primary Horizontal", "axis_x")
        toggle(sub, "Primary Vertical", "axis_y")
        sub = m.addMenu("Axis Titles")
        toggle(sub, "Primary Horizontal", "axis_title_x")
        toggle(sub, "Primary Vertical", "axis_title_y")
        sub = m.addMenu("Chart Title")
        group = QActionGroup(sub)
        for text, on in (("None", False), ("Above Chart", True)):
            a = sub.addAction(text)
            a.setCheckable(True)
            a.setChecked((el.chart_title and bool(s.title)) == on)
            group.addAction(a)
            a.triggered.connect(lambda _=False, on=on: self._set_chart_title(on))
        sub.addSeparator()
        sub.addAction("More Title Options…", lambda: self.open_format("title"))
        sub = m.addMenu("Data Labels")
        choice(sub, [(p.capitalize(), p) for p in DATA_LABEL_POSITIONS], "data_labels")
        sub.addSeparator()
        sub.addAction("More Data Label Options…", lambda: self.open_format("plot_area"))
        sub = m.addMenu("Error Bars")
        choice(sub, [(label, key) for key, label in ERROR_BAR_KINDS.items()], "error_bars")
        sub.addSeparator()
        sub.addAction("More Error Bar Options…", lambda: self.open_format(self._first_series("errorbars")))
        sub = m.addMenu("Gridlines")
        toggle(sub, "Primary Major Horizontal", "gridlines_major_y")
        toggle(sub, "Primary Major Vertical", "gridlines_major_x")
        toggle(sub, "Primary Minor Horizontal", "gridlines_minor_y")
        toggle(sub, "Primary Minor Vertical", "gridlines_minor_x")
        sub = m.addMenu("Legend")
        choice(sub, [("None", "none"), ("Right", "right"), ("Top", "top"), ("Left", "left"),
                     ("Bottom", "bottom"), ("Best fit (inside)", "best")], "legend")
        sub = m.addMenu("Trendline")
        group = QActionGroup(sub)
        for key, label in (("none", "None"), ("linear", "Linear"), ("exponential", "Exponential"),
                           ("logarithmic", "Logarithmic"), ("polynomial", "Polynomial"),
                           ("power", "Power"), ("moving_average", "Moving Average")):
            a = sub.addAction(label)
            a.setCheckable(True)
            a.setChecked(el.trendline == key and not any(
                st.trendline for st in self.spec.series.values()))
            group.addAction(a)
            a.triggered.connect(lambda _=False, k=key: self._set_trendline(k))
        sub.addSeparator()
        sub.addAction("More Trendline Options…", lambda: self.open_format(self._first_series("trendline")))

    def _set_element(self, attr: str, value) -> None:
        setattr(self.spec.elements, attr, value)
        if attr == "error_bars" and value == "custom":
            self._link_error_columns()
        self.render()

    def _set_chart_title(self, on: bool) -> None:
        self.spec.elements.chart_title = on
        if on and not self.spec.style.title:
            self.spec.style.title = "Chart Title"
        self.render()
        if on:
            self.open_format("title")

    def _set_trendline(self, kind: str) -> None:
        """Apply a trendline to every series (Excel asks which; we do all)."""
        self.spec.elements.trendline = kind
        for st in self.spec.series.values():
            st.trendline = None
        self.render()

    def _link_error_columns(self) -> None:
        key = self.dataset_combo.currentText()
        if key not in self.registry:
            return
        cols = [str(c) for c in self.registry.get(key).columns]
        missing = []
        for y in self.spec.y:
            st = self.spec.series_style(y)
            if not st.error_column:
                st.error_column = guess_error_column(cols, y)
            if not st.error_column:
                missing.append(y)
        if missing:
            self.render_label.setText("Pick error columns for: " + ", ".join(missing))
            self.open_format(f"errorbars:{missing[0]}")

    def _first_series(self, prefix: str) -> str:
        names = self.format_pane.series_names
        return f"{prefix}:{names[0]}" if names else "chart_area"

    def open_format(self, target: str) -> None:
        """Show the Format pane for ``target`` (a chart element gid)."""
        self.format_dock.show()
        self.format_pane.select(target)

    def _canvas_clicked(self, event) -> None:
        if self.nav_toolbar.mode or not self.figure.axes:  # zoom/pan active
            return
        if self.annotator.handles_press(event):  # a tool is active
            return
        target = plotter.hit_test(self.figure, event.x, event.y)
        if target.startswith("annotation:"):
            self.selection_label.setText("Selected: annotation")
        elif target.startswith(("series:", "errorbars:", "trendline:")):
            kind, name = target.split(":", 1)
            nice = {"series": "Series", "errorbars": "Error Bars", "trendline": "Trendline"}[kind]
            self.selection_label.setText(f'Selected: {nice} "{name}"')
        else:
            self.selection_label.setText("Selected: " + ELEMENT_NAMES.get(target, target))
        if event.dblclick or self.format_dock.isVisible():
            self.open_format(target)

    # ------------------------------------------------------------------
    # Rendering
    # ------------------------------------------------------------------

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
        spec = self.spec
        df = self.registry.get(key)
        self.spec_label.setText(spec.summary())
        self._update_chart_label()
        self.annotator.reset_overlays()
        try:
            data = plotter.draw(self.figure, df, spec)
        except Exception as exc:  # noqa: BLE001 - surface any plotting problem
            self.last_data = None
            self._show_message(str(exc))
            self.render_label.setText("⚠ " + str(exc).splitlines()[0])
            return
        self.last_data = data
        self.canvas.draw_idle()
        context = (id(spec), tuple(data.values.columns), tuple(map(str, df.columns)),
                   tuple(a.kind for a in spec.annotations))
        if context != self._pane_context:  # only rebuild the pane when its choices change
            self._pane_context = context
            self.format_pane.set_context(spec, list(data.values.columns), list(map(str, df.columns)))
        status = "Rendered"
        if data.dropped_rows:
            status += f" ({data.dropped_rows} rows with missing values skipped)"
        self.render_label.setText(status)

    def _show_placeholder(self) -> None:
        self._show_message("Open a CSV file to start  (Ctrl+O)")

    def _show_message(self, text: str) -> None:
        self.figure.clear()
        self.figure.set_facecolor("white")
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
        try:
            plotter.export(self.registry.get(key), self.current_spec(), path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Export failed", str(exc))
            return
        self.render_label.setText(f"Exported {Path(path).name}")
