"""Main application window.

Layout (Excel-like):

* Top bar: Open / Reload, **Change Chart Type…**, **Add Chart Element ▾**,
  Format Pane toggle, Export.
* Left: data mapping (dataset, X, Y series, group, aggregation).
* Centre: matplotlib toolbar + canvas. Click any part of the chart to format it.
* Right: the **Format** pane for the selected element.
* Bottom: Excel-like sheet tabs (Data | Graph | Figure) above the status bar.

The Graph tab has its own row of graph sub-tabs. Each graph keeps its own
spec and undo history (:class:`GraphDoc`); the window edits the open one as
``self.spec`` and the Qt-free plotter draws it. Only the open graph is drawn,
so having many graphs costs nothing. A whole session (data + graphs) saves
as one ``.pgs`` project file.
"""

from __future__ import annotations

import copy
import dataclasses
import time
from pathlib import Path

import pandas as pd

from matplotlib.backends.backend_qtagg import NavigationToolbar2QT
from matplotlib.figure import Figure
from PyQt6.QtCore import QSettings, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QActionGroup, QColor, QCursor, QKeySequence, QPalette
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDockWidget,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTabBar,
    QTabWidget,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import i18n, plotter, theme
from .chart_spec import (
    AGGREGATIONS,
    CONNECTORS,
    DATA_LABEL_POSITIONS,
    ERROR_BAR_KINDS,
    ERROR_STYLES,
    ChartSpec,
    rename_column_in_spec,
    rename_dataset_in_spec,
)
from .chart_type_dialog import ChangeChartTypeDialog
from .data_functions import ColumnFunction
from .sources import drop_dataset, graph_frame, link_error_columns, tagged, untag
from .data_loader import (
    AXIS_COLUMNS,
    DatasetRegistry,
    detect_region,
    guess_error_column,
    is_sif_path,
    guess_x_column,
    is_error_column,
    numeric_columns,
    summarize,
)
from .data_view import DataTab
from .export_dialog import ask_export
from .figure_canvas import FigureTab
from .format_pane import FormatPane
from .icons import set_icon
from .excel_reader import is_excel_path
from .import_dialog import ask_import, ask_import_sheet
from .project import (
    EXTENSION,
    DatasetRecord,
    GraphDoc,
    Project,
    load_project,
    save_project,
)
from .chart_canvas import ChartCanvas, ChartFrame
from .selection import SelectionController, is_ring
from .text_toolbar import TextToolbar, text_props
from .table_finder import TableRegion
from .tools import AnnotationController, ToolPalette

NONE = "(none)"
#: Name before the rename to PubliGraph Studio; its data folder (AutoRecover) is kept.
LEGACY_APP_NAME = "PubliGraph Suite"
ROW_INDEX = "(row number)"
LAST_SERIES = "(last series)"

ELEMENT_NAMES = {
    "chart_area": "Chart Area", "plot_area": "Plot Area", "title": "Chart Title",
    "axis_title_x": "Horizontal Axis Title", "axis_title_y": "Vertical Axis Title",
    "x_axis": "Horizontal Axis", "y_axis": "Vertical Axis", "legend": "Legend",
    "y2_axis": "Secondary Vertical Axis", "axis_title_y2": "Secondary Vertical Axis Title",
}


def _changed_paths(old, new, prefix: str = "") -> set[str]:
    """Dotted paths of the values that differ between two nested dicts."""
    if isinstance(old, dict) and isinstance(new, dict):
        out: set[str] = set()
        for k in set(old) | set(new):
            out |= _changed_paths(old.get(k), new.get(k), f"{prefix}.{k}" if prefix else str(k))
        return out
    return set() if old == new else {prefix}


def _get_path(d: dict, path: str):
    for part in path.split("."):
        if not isinstance(d, dict):
            return None
        d = d.get(part)
    return d


def _unique(name: str, taken) -> str:
    taken = set(taken)
    out, n = name, 2
    while out in taken:
        out, n = f"{name} ({n})", n + 1
    return out


def _to_series(values) -> pd.Series:
    """Pasted text -> numbers where possible (thousands separators allowed)."""
    raw = pd.Series([v.strip() if isinstance(v, str) else v for v in values], dtype=object)
    raw = raw.replace("", None)
    num = pd.to_numeric(raw.astype(str).str.replace(",", "", regex=False).where(raw.notna()), errors="coerce")
    if num.notna().sum() == raw.notna().sum():
        return num.astype(float)
    return raw


#: File types offered by Open / Import.
DATA_FILTER = ("Data files (*.csv *.tsv *.txt *.xlsx *.xlsm *.xls *.sif);;"
               "CSV / text (*.csv *.tsv *.txt);;Excel workbooks (*.xlsx *.xlsm *.xltx *.xltm *.xls);;"
               "Andor SIF spectra and CCD images (*.sif);;All files (*)")



def _item_name(item: QListWidgetItem) -> str:
    """Series name of a Series list row (another file's rows carry "<col> (<file>)")."""
    name = item.data(Qt.ItemDataRole.UserRole)
    return name if isinstance(name, str) else item.text()



class _TableHeading(QWidget):
    """Heading of another table in the Series list: open/close arrow, name, X picker."""

    toggled = pyqtSignal(bool)
    x_changed = pyqtSignal(str)

    def __init__(self, key: str, columns: list[str], x: str | None, is_open: bool,
                 row_label: str) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 3, 2, 3)
        lay.setSpacing(2)
        self.arrow = QToolButton()
        self.arrow.setAutoRaise(True)
        self.arrow.setCheckable(True)
        self.arrow.setChecked(is_open)
        self.arrow.setArrowType(Qt.ArrowType.DownArrow if is_open else Qt.ArrowType.RightArrow)
        self.arrow.toggled.connect(self._toggled)
        self.name = QLabel(key)
        font = self.name.font()
        font.setBold(True)
        self.name.setFont(font)
        self.name.setToolTip(key)
        self.name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.name.setWordWrap(True)
        self.name.setMinimumWidth(30)
        self.x_combo = QComboBox()
        self.x_combo.addItems([row_label, *columns])
        self.x_combo.setCurrentText(x or row_label)
        self.x_combo.setToolTip(f"X values for the series of {key}")
        self.x_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.x_combo.setMinimumContentsLength(6)
        self.x_combo.currentTextChanged.connect(self.x_changed.emit)
        top = QHBoxLayout()
        top.setSpacing(4)
        top.addWidget(self.arrow)
        top.addWidget(self.name, 1)
        under = QHBoxLayout()
        under.setContentsMargins(22, 0, 0, 0)
        under.addWidget(QLabel("X values"))
        under.addWidget(self.x_combo, 1)
        lay.addLayout(top)
        lay.addLayout(under)

    def _toggled(self, on: bool) -> None:
        self.arrow.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)
        self.toggled.emit(on)

class MainWindow(QMainWindow):
    def __init__(self, registry: DatasetRegistry | None = None) -> None:
        super().__init__()
        self.resize(1440, 860)
        self.registry = registry or DatasetRegistry()
        self.import_chooser = ask_import  # (path, parent) -> TableRegion | None; tests swap it
        # (path, parent) -> (sheet, TableRegion | None) | None, for Excel workbooks
        self.sheet_chooser = ask_import_sheet
        self.settings = QSettings("GraphSuite", "GraphSuite")  # old key kept so saved settings survive the rename
        app = QApplication.instance()
        i18n.install(app, str(self.settings.value("language", i18n.DEFAULT)))
        saved_theme = self.settings.value("theme", "")
        theme.apply_theme(app, saved_theme or (theme.DARK if theme.system_prefers_dark() else theme.LIGHT))
        self.spec = ChartSpec()
        self.last_data = None  # PlotData of the last successful render
        self._updating = False  # suppress renders while repopulating widgets
        self._pane_context: tuple | None = None
        self._selected_target: str | None = None  # chart element last clicked (for Delete)
        # App-wide undo: entries are ("spec", spec-dict) or ("view", generation, old, new).
        self._undo: list[tuple] = []
        self._redo: list[tuple] = []
        self._committed: dict | None = None  # spec as of the last successful render
        self._last_push = 0.0
        self._restoring = False
        self._generation = 0  # bumps on every redraw; zoom/pan entries are tied to one
        self._view_before = None
        self._last_paths: set[str] = set()
        self.graphs: list[GraphDoc] = [GraphDoc("Graph 1", self.spec.to_dict(), self._undo, self._redo)]
        self.active_graph = 0
        self.project_path: Path | None = None
        self._dirty = False

        self._render_timer = QTimer(self, singleShot=True, interval=150)
        self._render_timer.timeout.connect(self.render)
        self._recover_timer = QTimer(self, interval=self.AUTORECOVER_MS)
        self._recover_timer.timeout.connect(self._autorecover)
        self._recover_timer.start()

        self._build_canvas()
        self._build_inspector()
        self._build_format_pane()
        self._build_top_bar()
        self._build_status_bar()
        self.annotator = AnnotationController(self, self.tool_palette, self.selection_label.setText)
        self.selection = SelectionController(self)
        self.tool_palette.toolChanged.connect(self._tool_changed)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self.inspector_scroll)
        splitter.addWidget(self.stage)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([280, 900])

        # Excel-style sheet tabs along the bottom.
        self.data_tab = DataTab(self.registry)
        self.data_tab.dataEdited.connect(self._data_edited)
        self.data_tab.datasetAdded.connect(self._dataset_added)
        self.data_tab.datasetRemoved.connect(self._dataset_removed)
        self.data_tab.columnRenamed.connect(self._column_renamed)
        self.data_tab.tableRenamed.connect(self._table_renamed)
        self.data_tab.undoChanged.connect(self._update_undo_actions)
        self.data_tab.status.connect(self.render_label.setText)
        self.figure_tab = FigureTab(_GraphProvider(self))
        self.figure_tab.settings = self.settings
        self.figure_tab.changed.connect(self._set_dirty)
        self.figure_tab.undoChanged.connect(self._update_undo_actions)
        self.figure_tab.status.connect(self.render_label.setText)
        self.figure_tab.editGraph.connect(self.show_graph)
        self.sheets = QTabWidget()
        self.sheets.setTabPosition(QTabWidget.TabPosition.South)
        self.sheets.setDocumentMode(True)
        self.sheets.addTab(self.data_tab, "Data")
        self.sheets.addTab(splitter, "Graph")
        # Ctrl+C on the Graph sheet copies the graph as a picture (text fields
        # still copy their own text: they take the shortcut first).
        self.act_copy_graph = QAction("Copy Graph as Picture", self)
        self.act_copy_graph.setShortcut(QKeySequence.StandardKey.Copy)
        self.act_copy_graph.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.act_copy_graph.triggered.connect(self.copy_graph)
        splitter.addAction(self.act_copy_graph)
        self.act_paste_series = QAction("Paste Series", self)
        self.act_paste_series.setShortcut(QKeySequence.StandardKey.Paste)
        self.act_paste_series.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.act_paste_series.setToolTip("Add copied columns (e.g. from Excel) to the graph as new series")
        self.act_paste_series.triggered.connect(lambda: self.paste_series())
        splitter.addAction(self.act_paste_series)
        self.act_delete_element = QAction("Delete", self)
        self.act_delete_element.setShortcuts([QKeySequence.StandardKey.Delete, QKeySequence("Backspace")])
        self.act_delete_element.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.act_delete_element.triggered.connect(lambda: self.delete_element())
        self.canvas.addAction(self.act_delete_element)
        set_icon(self.act_copy_graph, "copy")
        set_icon(self.act_paste_series, "clipboard_paste")
        set_icon(self.act_delete_element, "delete")
        self.edit_menu.addSeparator()
        self.edit_menu.addAction(self.act_copy_graph)
        self.edit_menu.addAction(self.act_paste_series)
        self.sheets.addTab(self.figure_tab, "Figure")
        # each sheet's own toolbar sits next to the shared one (Open, Reload, Undo, Redo)
        for tb in (self.data_tab.toolbar, self.figure_tab.toolbar):
            tb.setMovable(False)
            self.addToolBar(Qt.ToolBarArea.TopToolBarArea, tb)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.figure_tab.text_bar)
        self.sheet_toolbars = {self.DATA_SHEET: self.data_tab.toolbar,
                               self.GRAPH_SHEET: self.graph_toolbar,
                               self.FIGURE_SHEET: self.figure_tab.toolbar}
        self.sheets.setCurrentIndex(self.GRAPH_SHEET)
        self._format_was_visible = True
        self._last_sheet = self.GRAPH_SHEET
        self.sheets.currentChanged.connect(self._sheet_changed)
        self._show_sheet_toolbar(self.GRAPH_SHEET)
        self.setCentralWidget(self.sheets)
        self._show_placeholder()
        self._update_title()

    DATA_SHEET, GRAPH_SHEET, FIGURE_SHEET = range(3)

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------

    def _build_canvas(self) -> None:
        self.figure = Figure(figsize=(6.4, 4.0), dpi=100)
        self.canvas = ChartCanvas(self.figure)
        self.chart_frame = ChartFrame(self.canvas)
        # A "No Fill" chart area shows white behind it on screen, for contrast
        # (exports and copies stay transparent).
        from PyQt6.QtGui import QBrush, QColor, QPalette

        pal = self.canvas.palette()
        pal.setBrush(QPalette.ColorRole.Window, QBrush(QColor("#ffffff")))
        self.canvas.setPalette(pal)
        self.canvas.setAutoFillBackground(True)
        self.canvas.setToolTip("Click any part of the chart to format it")
        self.canvas.mpl_connect("button_press_event", self._canvas_clicked)
        self.canvas.mpl_connect("button_release_event", self._canvas_released)
        self.nav_toolbar = NavigationToolbar2QT(self.canvas, self)
        # "Fit to Figure" sits right after matplotlib's Zoom button
        self.act_fit = QAction("Fit to Figure", self)
        self.act_fit.setToolTip("Fit to Figure: resize the plot to fit the chart and pull "
                                "moved titles and the legend back inside")
        self.act_fit.triggered.connect(self.fit_to_figure)
        set_icon(self.act_fit, "zoom_fit")
        zoom = self.nav_toolbar._actions.get("zoom")  # noqa: SLF001
        after = self.nav_toolbar.actions()
        nxt = after[after.index(zoom) + 1] if zoom in after and after.index(zoom) + 1 < len(after) else None
        if nxt is not None:
            self.nav_toolbar.insertAction(nxt, self.act_fit)
        else:
            self.nav_toolbar.addAction(self.act_fit)

        # Graph sub-tabs: one per graph, with a "+" button to add another.
        self.graph_bar = QTabBar()
        self.graph_bar.setProperty("_i18n_skip", True)  # graph names are the user's
        self.graph_bar.setDocumentMode(True)
        self.graph_bar.setMovable(True)
        self.graph_bar.setExpanding(False)
        self.graph_bar.setTabsClosable(True)
        self.graph_bar.addTab("Graph 1")
        self.graph_bar.currentChanged.connect(self._switch_graph)
        self.graph_bar.tabMoved.connect(self._graph_moved)
        self.graph_bar.tabCloseRequested.connect(self.close_graph)
        self.graph_bar.tabBarDoubleClicked.connect(self.rename_graph)
        self.graph_bar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.graph_bar.customContextMenuRequested.connect(self._graph_menu)
        add = QToolButton()
        add.setText("+")
        add.setToolTip("New graph (Ctrl+Shift+N)")
        add.setAutoRaise(True)
        add.clicked.connect(self.new_graph)
        tabs_row = QWidget()
        row = QHBoxLayout(tabs_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        row.addWidget(self.graph_bar)
        row.addWidget(add)
        row.addStretch(1)

        self.stage = QWidget()
        lay = QVBoxLayout(self.stage)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(tabs_row)
        # matplotlib's zoom/pan bar and the drawing tools share one row
        self.tool_palette = ToolPalette()
        tools_row = QWidget()
        trow = QHBoxLayout(tools_row)
        trow.setContentsMargins(0, 0, 6, 0)
        trow.addWidget(self.nav_toolbar)
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.VLine)
        sep.setFrameShadow(QFrame.Shadow.Sunken)
        trow.addWidget(sep)
        trow.addWidget(self.tool_palette, 1)
        lay.addWidget(tools_row)
        lay.addWidget(self.chart_frame, 1)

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
        bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        bar.setIconSize(QSize(20, 20))
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, bar)

        self.act_open = QAction("Open Data…", self, shortcut=QKeySequence.StandardKey.Open)
        self.act_open.triggered.connect(self.open_files)
        self.act_import = QAction("Import with Options…", self)
        self.act_import.setToolTip("Pick the sheet and the lines of the file that hold the table "
                                   "(for instrument exports with extra info)")
        self.act_import.triggered.connect(self.open_files_with_options)
        self.act_reload = QAction("Reload", self, shortcut=QKeySequence("F5"))
        self.act_reload.triggered.connect(self.reload_current)
        self.act_chart_type = QAction("Change Chart Type…", self, shortcut=QKeySequence("Ctrl+T"))
        self.act_chart_type.triggered.connect(self.change_chart_type)
        self.act_format = self.format_dock.toggleViewAction()
        self.act_format.setText("Format Pane")
        self.act_format.setShortcut(QKeySequence("Ctrl+1"))
        self.act_export = QAction("Export…", self, shortcut=QKeySequence("Ctrl+E"))
        self.act_export.triggered.connect(self.export_figure)

        for act, name in ((self.act_open, "folder_open"), (self.act_reload, "arrow_clockwise"),
                          (self.act_chart_type, "chart_multiple"), (self.act_format, "paint_brush"),
                          (self.act_export, "arrow_export_up"), (self.act_import, "table_add")):
            set_icon(act, name)
        bar.addAction(self.act_open)
        bar.addAction(self.act_reload)
        # Graph-only commands get their own toolbar, shown on the Graph sheet only
        gbar = self.graph_toolbar = QToolBar("Graph")
        gbar.setObjectName("GraphToolbar")
        gbar.setMovable(False)
        gbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        gbar.setIconSize(QSize(20, 20))
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, gbar)
        gbar.addAction(self.act_chart_type)
        self.elements_button = QToolButton()
        self.elements_button.setText("Add Chart Element")
        set_icon(self.elements_button, "data_bar_vertical_add")
        self.elements_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.elements_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.elements_menu = QMenu(self)
        self.elements_menu.aboutToShow.connect(self._populate_elements_menu)
        self.elements_button.setMenu(self.elements_menu)
        gbar.addWidget(self.elements_button)
        gbar.addAction(self.act_format)
        self.chart_label = QLabel()
        self.chart_label.setEnabled(False)  # greyed in light and dark mode
        self.chart_label.setStyleSheet("padding-left: 8px;")
        gbar.addWidget(self.chart_label)
        gbar.addSeparator()
        gbar.addAction(self.act_export)
        # Office-style Font toolbar: edits the selected text on the chart
        self.text_bar = TextToolbar(self.text_format_changed)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.text_bar)

        self.act_undo = QAction("Undo", self)
        self.act_undo.setShortcuts([QKeySequence.StandardKey.Undo])
        self.act_undo.triggered.connect(self.undo)
        self.act_redo = QAction("Redo", self)
        self.act_redo.setShortcuts([QKeySequence("Ctrl+Y"), QKeySequence("Ctrl+Shift+Z")])
        self.act_redo.triggered.connect(self.redo)
        set_icon(self.act_undo, "arrow_undo")
        set_icon(self.act_redo, "arrow_redo")
        bar.addSeparator()
        bar.addAction(self.act_undo)
        bar.addAction(self.act_redo)
        esc = QAction("Stop Tool", self, shortcut=QKeySequence("Esc"))
        esc.triggered.connect(lambda: (self.tool_palette.set_active(None), self._deselect()))
        self.addAction(esc)
        self._update_undo_actions()

        self.act_click_format = QAction("Click Chart to Format", self, checkable=True)
        self.act_click_format.setToolTip(
            "When on, clicking part of the chart opens its options in the Format pane. "
            "Paused while a tool (crosshair, text, pen) is in use.")
        on = self.settings.value("click_to_format", True)
        self.act_click_format.setChecked(on not in (False, "false", "0", 0))
        self.act_click_format.toggled.connect(
            lambda v: self.settings.setValue("click_to_format", bool(v)))

        self.act_new_project = QAction("New Project", self, shortcut=QKeySequence.StandardKey.New)
        self.act_new_project.triggered.connect(self.new_project)
        self.act_open_project = QAction("Open Project…", self, shortcut=QKeySequence("Ctrl+Shift+O"))
        self.act_open_project.triggered.connect(self.open_project)
        self.act_save = QAction("Save Project", self, shortcut=QKeySequence.StandardKey.Save)
        self.act_save.triggered.connect(self.save_project)
        self.act_save_as = QAction("Save Project As…", self, shortcut=QKeySequence("Ctrl+Shift+S"))
        self.act_save_as.triggered.connect(self.save_project_as)
        self.act_new_graph = QAction("New Graph", self, shortcut=QKeySequence("Ctrl+Shift+N"))
        self.act_new_graph.triggered.connect(self.new_graph)
        self.act_dup_graph = QAction("Duplicate Graph", self)
        self.act_dup_graph.triggered.connect(lambda: self.duplicate_graph(self.active_graph))
        for act, name in ((self.act_new_project, "document_add"), (self.act_open_project, "folder"),
                          (self.act_save, "save"), (self.act_new_graph, "add")):
            set_icon(act, name)

        file_menu = self.menuBar().addMenu("&File")
        file_menu.addAction(self.act_new_project)
        file_menu.addAction(self.act_open_project)
        file_menu.addAction(self.act_save)
        file_menu.addAction(self.act_save_as)
        file_menu.addSeparator()
        file_menu.addAction(self.act_open)
        file_menu.addAction(self.act_import)
        self.recent_menu = file_menu.addMenu("Open &Recent")
        file_menu.addAction(self.act_reload)
        file_menu.addSeparator()
        file_menu.addAction(self.act_export)
        file_menu.addSeparator()
        quit_act = QAction("Quit", self, shortcut=QKeySequence.StandardKey.Quit)
        quit_act.triggered.connect(self.close)
        file_menu.addAction(quit_act)
        edit_menu = self.edit_menu = self.menuBar().addMenu("&Edit")
        edit_menu.addAction(self.act_undo)
        edit_menu.addAction(self.act_redo)
        view_menu = self.menuBar().addMenu("&View")
        view_menu.addAction(self.act_click_format)
        view_menu.addAction(self.act_format)
        chart_menu = self.menuBar().addMenu("&Chart")
        chart_menu.addAction(self.act_new_graph)
        chart_menu.addAction(self.act_dup_graph)
        chart_menu.addSeparator()
        chart_menu.addAction(self.act_chart_type)
        chart_menu.addMenu(self.elements_menu).setText("Add Chart Element")
        chart_menu.addAction(self.act_format)
        self.act_invert = QAction("Invert Colors (High Contrast)", self, checkable=True)
        self.act_invert.setToolTip("Black background with white text, axes and gridlines, for "
                                   "presentations that ask for dark, high-contrast graphs. "
                                   "Click again for white.")
        set_icon(self.act_invert, "dark_theme")
        self.act_invert.triggered.connect(self.set_inverted)
        chart_menu.addAction(self.act_invert)
        chart_menu.addSeparator()
        # formerly the "Summarize" panel
        self.agg_menu = chart_menu.addMenu("Combine Repeated X Values")
        self.agg_menu.setToolTip("When an X value appears on several rows, plot one point: their mean, "
                                 "median, sum…")
        self.agg_menu.aboutToShow.connect(self._populate_agg_menu)
        self.act_sort_x = QAction("Sort by X", self, checkable=True)
        self.act_sort_x.toggled.connect(
            lambda on: self.sort_check.isChecked() != on and self.sort_check.setChecked(on))
        self.sort_check.toggled.connect(
            lambda on: self.act_sort_x.isChecked() != on and self.act_sort_x.setChecked(on))
        chart_menu.addAction(self.act_sort_x)
        from .settings_menu import build_settings_menu
        from .updater import UpdateManager
        self.updates = UpdateManager(self)
        self.settings_menu = build_settings_menu(self)
        self.menuBar().addMenu(self.settings_menu)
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
        # headings of other tables fit the width (long file names are cut, not scrolled)
        self.y_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.y_list.itemSelectionChanged.connect(self._mapping_changed)
        self.group_combo = QComboBox()
        self.group_combo.currentTextChanged.connect(self._mapping_changed)
        form.addRow("Dataset", self.dataset_combo)
        form.addRow("X values", self.x_combo)
        form.addRow("Series (Y)", self.y_list)
        self.y_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.y_list.customContextMenuRequested.connect(self._y_list_menu)
        # Every open table is listed; series of other tables are picked the same
        # way and drawn against that table's own X column (picker on its heading).
        self._table_x: dict[str, str | None] = {}
        self._table_open: dict[str, bool] = {}
        form.addRow("Group by", self.group_combo)
        # Bubble charts only: the column that sets bubble size.
        self.z_combo = QComboBox()
        self.z_combo.currentTextChanged.connect(self._mapping_changed)
        self.z_label = QLabel("Bubble size")
        form.addRow(self.z_label, self.z_combo)
        self.z_label.setVisible(False)
        self.z_combo.setVisible(False)
        hint = QLabel("Ctrl/Shift-click to pick several series.")
        hint.setWordWrap(True)
        hint.setEnabled(False)  # greyed in light and dark mode
        form.addRow(hint)
        col.addWidget(box)

        # "Aggregate per X" and "Sort by X" live in the Chart menu now; these
        # widgets keep their state (they are never shown).
        self.agg_combo = QComboBox(panel)
        self.agg_combo.addItems(AGGREGATIONS)
        self.agg_combo.currentTextChanged.connect(self._mapping_changed)
        self.agg_combo.hide()
        self.sort_check = QCheckBox("Sort by X", panel)
        self.sort_check.toggled.connect(self._mapping_changed)
        self.sort_check.hide()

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
        self.inspector_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def _populate_agg_menu(self) -> None:
        self.agg_menu.clear()
        current = self.agg_combo.currentText()
        labels = {"none": "Off (plot every row)", "mean": "Mean", "median": "Median", "sum": "Sum",
                  "min": "Min", "max": "Max", "count": "Count", "std": "Standard deviation"}
        for agg in AGGREGATIONS:
            act = self.agg_menu.addAction(labels.get(agg, agg))
            act.setCheckable(True)
            act.setChecked(agg == current)
            act.triggered.connect(lambda _on, a=agg: self.agg_combo.setCurrentText(a))
            if agg == "none":
                self.agg_menu.addSeparator()

    # -- settings ---------------------------------------------------------

    def set_language(self, lang: str) -> None:
        self.settings.setValue("language", lang)
        i18n.set_language(lang)
        for code, act in getattr(self, "language_actions", {}).items():
            act.setChecked(code == i18n.current_language())
        self.format_pane.title.setText(self.format_pane.title.text())  # retranslated on next show

    def set_theme(self, mode: str) -> None:
        mode = theme.apply_theme(QApplication.instance(), mode)
        self.settings.setValue("theme", mode)
        if hasattr(self, "dark_switch") and self.dark_switch.isChecked() != (mode == theme.DARK):
            self.dark_switch.blockSignals(True)
            self.dark_switch.setChecked(mode == theme.DARK)
            self.dark_switch.blockSignals(False)
        self.data_tab.model.refresh_values()  # formula-cell tint follows the theme

    # -- AutoRecover --------------------------------------------------------

    AUTORECOVER_MS = 120_000

    @staticmethod
    def recovery_path() -> Path:
        from PyQt6.QtCore import QStandardPaths
        base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
        if base:  # the folder kept its pre-rename name, so recovered work is still found
            base = str(Path(base).parent / LEGACY_APP_NAME)
        return Path(base or Path.home() / ".publigraph") / "AutoRecover" / f"recovered{EXTENSION}"

    def _autorecover(self) -> None:
        if not (self._dirty and self.act_autorecover.isChecked() and len(self.registry)):
            return
        path = self.recovery_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            save_project(path, self.to_project())
            self.settings.setValue("autorecover_from", str(self.project_path or ""))
        except Exception:  # noqa: BLE001 - a failed backup must never interrupt work
            pass

    def _clear_recovery(self) -> None:
        try:
            self.recovery_path().unlink(missing_ok=True)
        except OSError:
            pass

    def offer_recovery(self) -> bool:
        """At start-up: if the last session ended without saving, offer its backup."""
        path = self.recovery_path()
        if not path.exists():
            return False
        answer = QMessageBox.question(
            self, "Recover unsaved work?",
            "PubliGraph Studio closed before your last changes were saved. "
            "Open the automatic backup?",
            QMessageBox.StandardButton.Open | QMessageBox.StandardButton.Discard)
        if answer != QMessageBox.StandardButton.Open:
            self._clear_recovery()
            return False
        self.open_project(path)
        original = self.settings.value("autorecover_from", "")
        self.project_path = Path(original) if original else None
        self._set_dirty(True)
        self._update_title()
        return True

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
            self, "Open Data", start, DATA_FILTER)
        for p in paths:
            self.load_path(p)

    def open_files_with_options(self) -> None:
        """Open a file and choose its table by hand, even if it looks plain."""
        start = self.settings.value("last_dir", str(Path.home()))
        path, _ = QFileDialog.getOpenFileName(
            self, "Import Data", start, DATA_FILTER)
        if path:
            self.load_path(path, ask=True)

    def load_path(self, path: str | Path, ask: bool = False) -> None:
        """Load a data file. Files with instrument info around the table (or
        ``ask=True``) first show the import dialog to confirm which lines to read."""
        if str(path).lower().endswith(EXTENSION):
            self.open_project(path)
            return
        if is_sif_path(path):
            self.load_sif(path)
            return
        region = None
        try:
            if is_excel_path(path):
                ds = self._load_workbook(path, ask)
                if ds is None:
                    return  # cancelled
            else:
                if ask or detect_region(path) is not None:
                    region = self.import_chooser(path, self)
                    if region is None:
                        return  # cancelled
                ds = self.registry.load(path, region)
        except Exception as exc:  # noqa: BLE001 - show any parser error to the user
            QMessageBox.warning(self, "Could not load file", f"{path}\n\n{exc}")
            return
        self.settings.setValue("last_dir", str(Path(path).resolve().parent))
        self.settings.setValue("recent_files", self.registry.recent_files)
        self._refresh_recent_menu()
        self.data_tab.refresh(ds.key)
        self._set_dirty()
        self._updating = True
        if self.dataset_combo.findText(ds.key) < 0:
            self.dataset_combo.addItem(ds.key)
        self._updating = False
        if self.dataset_combo.currentText() == ds.key:
            self._dataset_changed(ds.key)
        else:
            self.dataset_combo.setCurrentText(ds.key)

    def _load_workbook(self, path: str | Path, ask: bool = False):
        """Load one sheet of an Excel workbook. With several sheets, or a sheet
        whose table has notes around it, the import dialog asks which sheet
        and rows to use. Returns the dataset, or None if cancelled."""
        from . import excel_reader

        book = excel_reader.read_workbook(path)
        sheets = excel_reader.data_sheets(book) or list(book)
        if not sheets:
            raise ValueError("The workbook has no sheets.")
        sheet, region = sheets[0], None
        if ask or len(sheets) > 1 or detect_region(path, sheet) is not None:
            choice = self.sheet_chooser(path, self)
            if choice is None:
                return None
            sheet, region = choice
        return self.registry.load(path, region, sheet)

    def load_sif(self, path: str | Path) -> None:
        """Open an Andor .sif file: its spectra become a table (and the current
        graph), and a camera image (several CCD rows) gets its own table and a
        new heatmap graph."""
        try:
            datasets = self.registry.load_sif(path)
        except Exception as exc:  # noqa: BLE001 - show any parser error to the user
            QMessageBox.warning(self, "Could not load file", f"{path}\n\n{exc}")
            return
        self.settings.setValue("last_dir", str(Path(path).resolve().parent))
        self.settings.setValue("recent_files", self.registry.recent_files)
        self._refresh_recent_menu()
        self._updating = True
        for ds in datasets:
            if self.dataset_combo.findText(ds.key) < 0:
                self.dataset_combo.addItem(ds.key)
        self._updating = False
        for ds in reversed(datasets):
            self.data_tab.refresh(ds.key)  # leaves the spectra table showing
        self._set_dirty()
        spectra, images = datasets[0], datasets[1:]
        if self.dataset_combo.currentText() == spectra.key:
            self._dataset_changed(spectra.key)
        else:
            self.dataset_combo.setCurrentText(spectra.key)
        if images and not any(g.spec.get("dataset_key") == images[0].key for g in self.graphs):
            self.new_heatmap_graph(images[0].key)
        warning = spectra.df.attrs.get("warning")
        self.render_label.setText(warning or f"Opened {Path(path).name}")

    def new_heatmap_graph(self, key: str) -> None:
        """Add a graph that draws dataset ``key`` (e.g. a CCD image) as a heatmap."""
        spec = ChartSpec(chart_family="Heatmap", variant="Heatmap")
        spec.elements.gridlines_major_y = False
        names = {g.name for g in self.graphs}
        name, n = key, 2
        while name in names:
            name, n = f"{key} ({n})", n + 1
        self._add_graph_doc(GraphDoc(name, spec.to_dict()))
        self.sheets.setCurrentIndex(self.GRAPH_SHEET)
        self.active_graph = len(self.graphs) - 1
        self.spec = spec
        self._undo, self._redo = self.graphs[-1].undo, self.graphs[-1].redo
        self._committed = None
        self._pane_context = None
        self._update_undo_actions()
        self._update_chart_label()
        if self.dataset_combo.currentText() == key:
            self._dataset_changed(key)
        else:
            self.dataset_combo.setCurrentText(key)

    def reload_current(self) -> None:
        key = self.dataset_combo.currentText()
        if key not in self.registry:
            return
        ds = self.registry.datasets[key]
        before = (ds.df.copy(), list(ds.functions))
        try:
            self.registry.reload(key)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Reload failed", str(exc))
            return
        self.data_tab._push_undo(key, *before)  # reloading drops in-app edits: keep them undoable
        self._dataset_changed(key, keep_selection=True)
        self.data_tab.refresh(key)
        self._set_dirty()
        self.render_label.setText("Reloaded")

    def _populate_columns(self, key: str) -> None:
        """Fill the X / series / group pickers with the columns of dataset ``key``."""
        df = self.registry.get(key)
        cols = [str(c) for c in df.columns]
        self.x_combo.clear()
        self.x_combo.addItems([ROW_INDEX, *cols])
        self.group_combo.clear()
        self.group_combo.addItems([NONE, *cols])
        self.z_combo.clear()
        self.z_combo.addItems([LAST_SERIES, *numeric_columns(df)])
        self.y_list.clear()
        self.y_list.addItems(numeric_columns(df))
        self._add_extra_file_items(key)
        self.data_label.setText(f"{key}: {summarize(df)}")

    # -- series from other tables -----------------------------------------
    # The Series list shows the graph's own table first, then every other open
    # table under a heading with its own X picker. Ctrl/Shift-click picks series
    # from any of them; each is drawn against its own table's X values.

    def _default_table_x(self, key: str) -> str | None:
        df = self.registry.get(key)
        cols = [str(c) for c in df.columns]
        if self.spec.x in cols:
            return self.spec.x
        return guess_x_column(df)

    def table_x(self, key: str) -> str | None:
        """X column used for series of other table ``key`` in this graph."""
        if key in self.spec.extra_datasets:
            return self.spec.extra_datasets[key]
        if key not in self._table_x:
            self._table_x[key] = self._default_table_x(key)
        return self._table_x[key]

    def _add_extra_file_items(self, main_key: str) -> None:
        """List each other open table's columns under a heading with an X picker."""
        if self.spec.dataset_key != main_key:
            return
        others = [k for k in self.registry.keys() if k != main_key]
        self.y_list.setMinimumHeight(240 if others else 130)
        if not others:
            return
        home = QListWidgetItem(main_key)
        home.setFlags(Qt.ItemFlag.ItemIsEnabled)
        font = home.font()
        font.setBold(True)
        home.setFont(font)
        home.setToolTip("This graph's own table (its X column is set under X values)")
        self.y_list.insertItem(0, home)
        # Headings are widgets: set them after every row is in, because each
        # row added while item widgets exist re-lays out the whole list, which
        # froze the app on tables with hundreds of columns (CCD rows, frames).
        headings = []
        for key in others:
            df = self.registry.get(key)
            x = self.table_x(key)
            is_open = self._table_open.get(key, key in self.spec.extra_datasets)
            head = QListWidgetItem()
            head.setFlags(Qt.ItemFlag.ItemIsEnabled)
            head.setData(Qt.ItemDataRole.UserRole + 1, key)
            head.setData(Qt.ItemDataRole.UserRole + 2, "heading")
            self.y_list.addItem(head)
            row = _TableHeading(key, [str(c) for c in df.columns], x, is_open, ROW_INDEX)
            row.toggled.connect(lambda on, k=key: self.set_table_open(k, on))
            row.x_changed.connect(lambda col, k=key: QTimer.singleShot(
                0, lambda: self.set_table_x(k, col)))
            head.setSizeHint(row.sizeHint())
            headings.append((head, row))
            for c in numeric_columns(df):
                if c == x:
                    continue
                item = QListWidgetItem("    " + c)
                item.setData(Qt.ItemDataRole.UserRole, tagged(c, key))
                item.setData(Qt.ItemDataRole.UserRole + 1, key)
                item.setToolTip(f"{c} from {key}, against its X column {x or ROW_INDEX}")
                self.y_list.addItem(item)
                item.setHidden(not is_open)
        for head, row in headings:
            self.y_list.setItemWidget(head, row)

    def set_table_open(self, key: str, on: bool) -> None:
        """Show or hide the columns of other table ``key`` in the Series list."""
        self._table_open[key] = on
        for i in range(self.y_list.count()):
            item = self.y_list.item(i)
            if item.data(Qt.ItemDataRole.UserRole + 1) == key and \
                    item.data(Qt.ItemDataRole.UserRole + 2) != "heading":
                item.setHidden(not on)

    def set_table_x(self, key: str, x: str | None) -> None:
        """Use column ``x`` (None = row number) of table ``key`` as its X values."""
        if x == ROW_INDEX:
            x = None
        self._table_x[key] = x
        if key in self.spec.extra_datasets:
            self.spec.extra_datasets[key] = x
            if x:
                self.spec.y = [c for c in self.spec.y if c != tagged(x, key)]
        self._sync_widgets_from_spec()
        self.render()

    def _y_list_menu(self, pos) -> None:
        item = self.y_list.itemAt(pos)
        key = item.data(Qt.ItemDataRole.UserRole + 1) if item is not None else None
        if not key and item is not None and item.text() == self.spec.dataset_key:
            m = QMenu(self)  # the graph's own table
            m.addAction("Rename Table…", lambda k=item.text(): self.data_tab.rename_table(k))
            m.exec(self.y_list.viewport().mapToGlobal(pos))
            return
        if not key:
            return
        m = QMenu(self)
        m.addAction(f"Select All Series of {key}", lambda: self._select_table(key, True))
        m.addAction(f"Clear Series of {key}", lambda: self._select_table(key, False))
        m.addSeparator()
        m.addAction("Rename Table…", lambda: self.data_tab.rename_table(key))
        m.exec(self.y_list.viewport().mapToGlobal(pos))

    def _select_table(self, key: str, on: bool) -> None:
        df = self.registry.get(key)
        cols = [str(c) for c in df.columns]
        self._updating = True
        for i in range(self.y_list.count()):
            item = self.y_list.item(i)
            if item.data(Qt.ItemDataRole.UserRole + 1) == key and \
                    item.data(Qt.ItemDataRole.UserRole + 2) != "heading":
                col = _item_name(item)[: -len(f" ({key})")]
                item.setSelected(on and not is_error_column(cols, col) and col not in AXIS_COLUMNS)
        self._updating = False
        self._mapping_changed()

    def _extra_tables_from_selection(self) -> dict[str, str | None]:
        """Other tables with a selected series, each with its X column."""
        keys = []
        for i in range(self.y_list.count()):
            item = self.y_list.item(i)
            key = item.data(Qt.ItemDataRole.UserRole + 1)
            if key and item.isSelected() and key not in keys:
                keys.append(key)
        return {k: self.table_x(k) for k in keys if k in self.registry}

    def _dataset_changed(self, key: str, keep_selection: bool = False) -> None:
        if self._updating or key not in self.registry:
            return
        if key != self.spec.dataset_key and not self._confirm_annotations():
            return
        self._annotations_confirmed = True  # the mapping change below asks no more
        try:
            self._switch_dataset(key, keep_selection)
        finally:
            self._annotations_confirmed = False

    def _switch_dataset(self, key: str, keep_selection: bool) -> None:
        df = self.registry.get(key)
        cols = [str(c) for c in df.columns]
        nums = numeric_columns(df)
        prev = (self.x_combo.currentText(), self._selected_y(), self.group_combo.currentText())
        if key in self.spec.extra_datasets:  # it is the main file now
            drop_dataset(self.spec, key)
        self.spec.dataset_key = key  # so its list shows the other files' series
        from_others = {c for c in prev[1] if untag(c, self.spec)[0] is not None}

        self._updating = True
        self._populate_columns(key)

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
            series = [c for c in nums if c != x and c not in AXIS_COLUMNS
                      and not is_error_column(cols, c)]
            # a heatmap draws every column as one row of the map (e.g. all CCD rows)
            wanted = set(series if self.spec.chart_family == "Heatmap" else series[:8])
            for c in nums:
                err = guess_error_column(cols, c)
                if err:
                    self.spec.series_style(c).error_column = err
        wanted |= from_others
        for i in range(self.y_list.count()):
            item = self.y_list.item(i)
            item.setSelected(_item_name(item) in wanted)
        self._updating = False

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
        items = [self.y_list.item(i) for i in range(self.y_list.count())]
        return [_item_name(it) for it in items if it.isSelected()
                and it.data(Qt.ItemDataRole.UserRole + 1) in (None, *self.registry.keys())]

    def _mapping_changed(self, *_args) -> None:
        if self._updating:
            return
        s = self.spec
        x = self.x_combo.currentText()
        group = self.group_combo.currentText()
        y = self._selected_y()
        if group not in ("", NONE) and len(y) > 1:
            y = y[:1]  # group-by plots one measure split by group
        mapping = (self.dataset_combo.currentText() or None, None if x in ("", ROW_INDEX) else x,
                   y, None if group in ("", NONE) else group)
        if mapping != (s.dataset_key, s.x, s.y, s.group) and not self._confirm_annotations():
            return
        z = self.z_combo.currentText()
        s.z = None if z in ("", LAST_SERIES) else z
        s.dataset_key = self.dataset_combo.currentText() or None
        s.x = None if x in ("", ROW_INDEX) else x
        extras = self._extra_tables_from_selection()
        for k in extras:
            if k not in s.extra_datasets:  # first series from it: link its stdev columns
                link_error_columns(s, k, self.registry.get(k))
                self._table_open[k] = True
        s.extra_datasets = extras
        s.y = y
        s.group = None if group in ("", NONE) else group
        s.transforms["aggregate"] = self.agg_combo.currentText()
        s.transforms["sort_x"] = self.sort_check.isChecked()
        self.schedule_render()

    def _confirm_annotations(self) -> bool:
        """Before the graph switches to other data or series: if it has drawings,
        text boxes or pinned points (which would no longer match), ask whether to
        keep or clear them. False (and the old selection back) means cancel."""
        anns = self.spec.annotations
        if not anns or getattr(self, "_annotations_confirmed", False):
            return True
        if getattr(self, "_annotations_kept", None) == (id(self.spec), len(anns)):
            return True  # already said Keep for these on this graph
        if getattr(self, "_annotations_cancelled", False):
            return False  # more signals from the same cancelled change
        choice = self.ask_keep_annotations(len(anns))
        if choice == "cancel":
            self._annotations_cancelled = True

            def put_back() -> None:  # the old selection back in the Data panel
                self._annotations_cancelled = False
                self._sync_widgets_from_spec()
            QTimer.singleShot(0, put_back)
            return False
        if choice == "clear":
            anns.clear()
            if self.selection.target and self.selection.target.startswith("annotation:"):
                self.selection.clear()
            self._annotations_kept = None
        else:
            self._annotations_kept = (id(self.spec), len(anns))
        return True

    def ask_keep_annotations(self, n: int) -> str:
        """'keep', 'clear' or 'cancel' (tests replace this)."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Change data")
        box.setText("This graph has drawings, text boxes or pinned points.")
        box.setInformativeText("They may not match the new data. Keep them or clear them?")
        keep = box.addButton("Keep", QMessageBox.ButtonRole.AcceptRole)
        clear = box.addButton("Clear", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(keep)
        box.exec()
        return {keep: "keep", clear: "clear"}.get(box.clickedButton(), "cancel")

    def current_spec(self) -> ChartSpec:
        """The spec being edited (with the latest data mapping applied)."""
        self._mapping_changed()
        return self.spec

    def graph_df(self, key: str, spec: ChartSpec | None = None) -> pd.DataFrame | None:
        """The table a graph of main dataset ``key`` draws: that dataset plus the
        rows of any other files the graph takes series from."""
        if key not in self.registry:
            return None
        spec = spec or self.spec
        if spec.dataset_key != key:
            spec = dataclasses.replace(spec, dataset_key=key)
        return graph_frame({k: d.df for k, d in self.registry.datasets.items()}, spec)

    def change_chart_type(self) -> None:
        key = self.dataset_combo.currentText()
        df = self.graph_df(key, self.current_spec())
        dlg = ChangeChartTypeDialog(df, self.current_spec(), self)
        if dlg.exec():
            self.set_chart_type(*dlg.selection())

    def set_chart_type(self, family: str, variant: str) -> None:
        self.spec.chart_family, self.spec.variant = family, variant
        self._update_chart_label()
        self.render()

    def _update_chart_label(self) -> None:
        self.chart_label.setText(f"{self.spec.chart_family} › {self.spec.variant}")
        bubble = self.spec.variant == "Bubble"
        uses_z = bubble or self.spec.chart_family == "3D"
        self.z_label.setText("Bubble size" if bubble else "Z values")
        self.z_label.setVisible(uses_z)
        self.z_combo.setVisible(uses_z)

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
        styles = {getattr(self.spec.series.get(n), "error_style", "bars") for n in self.spec.y} or {"bars"}
        group = QActionGroup(sub)
        for key, label in ERROR_STYLES.items():
            a = sub.addAction("Show as " + label)
            a.setCheckable(True)
            a.setChecked(styles == {key})
            group.addAction(a)
            a.triggered.connect(lambda _=False, k=key: self.set_error_style(k))
        sub.addSeparator()
        sub.addAction("More Error Bar Options…", lambda: self.open_format(self._first_series("errorbars")))
        sub = m.addMenu("Gridlines")
        toggle(sub, "Primary Major Horizontal", "gridlines_major_y")
        toggle(sub, "Primary Major Vertical", "gridlines_major_x")
        toggle(sub, "Primary Minor Horizontal", "gridlines_minor_y")
        toggle(sub, "Primary Minor Vertical", "gridlines_minor_x")
        if self.spec.chart_family == "Heatmap":
            toggle(m.addMenu("Color Scale"), "Show Color Scale", "color_scale")
        sub = m.addMenu("Legend")
        choice(sub, [("None", "none"), ("Right", "right"), ("Top", "top"), ("Left", "left"),
                     ("Bottom", "bottom"), ("Best fit (inside)", "best")], "legend")
        if self.spec.extra_datasets:
            sub.addSeparator()
            toggle(sub, "Show Table Names", "legend_sources")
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
        if attr == "legend":  # a chosen position replaces a dragged one
            self.spec.elements.legend_xy = None
        if attr == "error_bars":  # the chart-wide choice applies to every series again
            for st in self.spec.series.values():
                st.error_bars_visible = True
                st.error_kind = st.error_amount = st.error_direction = None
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
        """Show the Format pane for ``target`` (a chart element gid), or for every
        selected element when several are selected with Ctrl+click."""
        self.format_dock.show()
        targets = self.selection.all_targets()
        if len(targets) > 1 and target in targets:
            self.format_pane.select_many(targets)
            return
        self.format_pane.extra_targets, self.format_pane._only_section = [], None  # noqa: SLF001
        self.format_pane.select(target, rebuild_always=self.format_pane.was_multi)

    def _tool_changed(self, tool) -> None:
        # Click-to-format is paused while any tool is in use.
        self.act_click_format.setEnabled(tool is None)
        if tool:
            self._deselect()

    def _deselect(self) -> None:
        self._selected_target = None
        self.selection.clear()
        self.selection_label.setText("")

    def _canvas_clicked(self, event) -> None:
        if getattr(event, "button", 1) == 3 and not self.nav_toolbar.mode:  # right-click: context menu
            self.annotator.commit_text()
            target = plotter.hit_test(self.figure, event.x, event.y) if self.figure.axes else None
            if target:
                self._select_target(target)
            QTimer.singleShot(0, lambda t=target: self.graph_context_menu(t).exec(QCursor.pos()))
            return
        if not self.figure.axes:
            return
        ax3d = self.figure.axes[0]
        if ax3d.name == "3d":  # dragging turns the 3D view; kept in the spec on release
            self._view3d_before = (ax3d.elev, ax3d.azim)
        if self.nav_toolbar.mode:  # zoom/pan: remember the view for undo
            ax = self.figure.axes[0]
            self._view_before = (ax.get_xlim(), ax.get_ylim())
            return
        if self.annotator.handles_press(event):  # a tool (or an open text box) took the click
            return
        if not self.act_click_format.isChecked():
            return
        self.canvas.setFocus()  # so Delete reaches the chart
        if self._ctrl_held(event) and not event.dblclick:
            self._toggle_in_selection(plotter.hit_test(self.figure, event.x, event.y))
            return
        if not event.dblclick and self.selection.press_on_handle(event):
            return  # resizing the selected element
        target = plotter.hit_test(self.figure, event.x, event.y)
        self._selected_target = target
        self.selection.set_target(target)
        if not event.dblclick and ax3d.name != "3d":
            self.selection.arm_move(event)
        if (event.dblclick and target.startswith("annotation:")
                and self.spec.annotations[int(target.split(":")[1])].kind == "text"):
            self.annotator.edit_text(int(target.split(":")[1]))
            return
        if target.startswith("annotation:"):
            self.selection_label.setText("Selected: " + self._element_name(target))
        elif target.startswith(("series:", "errorbars:", "trendline:")):
            kind, name = target.split(":", 1)
            nice = {"series": "Series", "errorbars": "Error Bars", "trendline": "Trendline"}[kind]
            self.selection_label.setText(f'Selected: {nice} "{name}"')
        else:
            self.selection_label.setText("Selected: " + ELEMENT_NAMES.get(target, target))
        if event.dblclick or not self.format_dock.isHidden():
            self.open_format(target)

    @staticmethod
    def _ctrl_held(event) -> bool:
        key = getattr(event, "key", None) or ""
        if "control" in key or "ctrl" in key:
            return True
        mods = QApplication.keyboardModifiers()
        return bool(mods & Qt.KeyboardModifier.ControlModifier)

    def _toggle_in_selection(self, target: str | None) -> None:
        """Ctrl+click: add the element to the selection (or take it out). The Format
        pane then shows only the options they all have, and sets them on all."""
        if not target or target == "chart_area":
            return
        self.selection.toggle_extra(target)
        targets = self.selection.all_targets()
        self._selected_target = self.selection.target
        if len(targets) > 1:
            self.selection_label.setText(f"Selected: {len(targets)} elements (Ctrl+click to add or remove)")
        elif targets:
            self.selection_label.setText("Selected: " + self._element_name(targets[0]))
        else:
            self.selection_label.setText("")
        if not self.format_dock.isHidden() and targets:
            self.format_dock.show()
            self.format_pane.select_many(targets)

    def _select_target(self, target: str) -> None:
        self._selected_target = target
        self.selection.set_target(target)
        self.selection_label.setText("Selected: " + self._element_name(target))
        if not self.format_dock.isHidden():
            self.open_format(target)

    def refresh_text_bar(self, target: str | None = None) -> None:
        """Point the Font toolbar at the selected text (or the text box being typed in)."""
        ann = getattr(self, "annotator", None)
        if ann is not None and ann.editor is not None and ann._editing_index is not None:  # noqa: SLF001
            target = f"annotation:{self.annotator._editing_index}"  # noqa: SLF001
        auto = None
        if target in ("x_axis", "y_axis") and self.figure.axes:
            axis = self.figure.axes[0].xaxis if target == "x_axis" else self.figure.axes[0].yaxis
            labels = axis.get_ticklabels()
            auto = float(labels[0].get_fontsize()) if labels else None
        self.text_bar.show_props(text_props(self.spec, target, auto))

    def set_inverted(self, on: bool) -> None:
        """Chart › Invert Colors: black background / white text, or back to white.
        Black and white colour settings are swapped too, so each setting names the
        colour it shows (picking white then gives white)."""
        from .chart_spec import swap_black_and_white

        st = self.spec.style
        if on and not st.inverted:
            swap_black_and_white(self.spec)
            st.inverted_settings = True
        elif not on and st.inverted:
            if st.inverted_settings:  # (charts inverted by older versions were not swapped)
                swap_black_and_white(self.spec)
            st.inverted_settings = False
        st.inverted = bool(on)
        self.render()
        if not self.format_dock.isHidden() and self.selection.target:
            self.format_pane.select(self.selection.target, rebuild_always=True)

    def text_format_changed(self) -> None:
        """The Font toolbar changed the selected text: redraw and update the pane."""
        target = self.selection.target
        if self.annotator.editor is not None:
            self.annotator.commit_text()  # keeps the box selected, and redraws
            target = self.selection.target
        self.render()
        if not self.format_dock.isHidden():
            self.format_pane.select(target or "chart_area", rebuild_always=True)

    def set_error_style(self, style: str, names: list[str] | None = None) -> None:
        """Draw errors as bars, a shaded band that widens with the error, or both."""
        for name in names or list(self.spec.y):
            self.spec.series_style(name).error_style = style
        own = [self.spec.series_style(n).error_kind for n in names or list(self.spec.y)]
        if self.spec.elements.error_bars == "none" and not any(k and k != "none" for k in own):
            self.spec.elements.error_bars = "custom" if any(
                self.spec.series_style(n).error_column for n in self.spec.y) else "std_error"
        self.render()

    def _element_name(self, target: str | None) -> str:
        if not target:
            return ""
        if target.startswith("annotation:"):
            i = int(target.split(":")[1])
            kind = self.spec.annotations[i].kind if i < len(self.spec.annotations) else "text"
            if is_ring(target):
                return "Point Circle"
            return {"point": "Point Label", "text": "Text Box", "stroke": "Drawing"}.get(kind, "Annotation")
        if target.startswith(("series:", "errorbars:", "trendline:")):
            kind, name = target.split(":", 1)
            nice = {"series": "Series", "errorbars": "Error Bars", "trendline": "Trendline"}[kind]
            return f'{nice} "{name}"'
        return ELEMENT_NAMES.get(target, target)

    def can_delete(self, target: str | None) -> bool:
        if not target or target in ("chart_area", "plot_area"):
            return False
        if target.startswith("series:"):
            return target.split(":", 1)[1] in self.spec.y and self.spec.group is None
        return True

    def delete_element(self, target: str | None = None) -> bool:
        """Delete the selected chart element, like pressing Delete in Excel: titles,
        axes and the legend are hidden, a series is taken off the graph, and
        point labels, text boxes and drawings are removed."""
        if target is None and self.selection.extras:  # several selected: delete them all
            targets = self.selection.all_targets()
            # point labels and text boxes from the last, so the others keep their numbers
            targets.sort(key=lambda t: -int(t.split(":")[1]) if t.startswith("annotation:") else 1)
            done = [self.delete_element(t) for t in targets if self.can_delete(t)]
            self.selection.clear()
            return any(done)
        target = target or self._selected_target
        if not self.can_delete(target):
            return False
        s, el = self.spec, self.spec.elements
        kind, _, name = target.partition(":")
        if kind == "annotation":
            i = int(name.split(":")[0])
            if i >= len(s.annotations):
                return False
            if is_ring(target):  # Delete on the circle hides just the circle
                s.annotations[i].ring = False
            else:
                del s.annotations[i]
        elif target == "title":
            el.chart_title = False
        elif target in ("axis_title_x", "axis_title_y", "axis_title_y2"):
            setattr(el, target[:12], False)
        elif target in ("x_axis", "y_axis", "y2_axis"):
            setattr(el, "axis_" + target[0], False)
        elif target == "legend":
            el.legend = "none"
        elif kind == "series":
            self._selected_target = None
            self.selection.clear()
            for i in range(self.y_list.count()):
                item = self.y_list.item(i)
                if _item_name(item) == name:
                    item.setSelected(False)  # updates the mapping and redraws
            self.selection_label.setText(f'Deleted series "{name}"')
            return True
        elif kind == "errorbars":
            s.series_style(name).error_bars_visible = False
        elif kind == "trendline":
            s.series_style(name).trendline = "none"
        else:
            return False
        self._selected_target = None
        self.selection.clear()
        self.selection_label.setText(f"Deleted {self._element_name(target) or 'item'}")
        self.render()
        return True

    def graph_context_menu(self, target: str | None) -> QMenu:
        """Right-click menu on the graph, for the element under the mouse."""
        m = QMenu(self)
        if target and self.figure.axes:
            name = self._element_name(target)
            m.addAction(f"Format {name}…", lambda: self.open_format(target))
            act = m.addAction("Delete", lambda: self.delete_element(target))
            set_icon(act, "delete")
            act.setEnabled(self.can_delete(target))
            if target.startswith("annotation:") and self.spec.annotations[int(target.split(":")[1])].kind == "text":
                m.addAction("Edit Text", lambda: self.annotator.edit_text(int(target.split(":")[1])))
            a = self.selection._annotation(target)
            if a is not None and is_ring(target):
                sub = m.addMenu("Circle Line Width")
                group = QActionGroup(sub)
                for width in (0.5, 0.75, 1.0, 1.4, 2.0, 3.0, 4.5):
                    act = sub.addAction(f"{width:g} pt")
                    act.setCheckable(True)
                    act.setChecked(abs(a.ring_width - width) < 1e-6)
                    group.addAction(act)
                    act.triggered.connect(lambda _=False, v=width, a=a: (setattr(a, "ring_width", v), self.render()))
            elif target.startswith("errorbars:"):
                name = target.split(":", 1)[1]
                sub = m.addMenu("Show Errors As")
                group = QActionGroup(sub)
                for key, label in ERROR_STYLES.items():
                    act = sub.addAction(label)
                    act.setCheckable(True)
                    act.setChecked(getattr(self.spec.series.get(name), "error_style", "bars") == key)
                    group.addAction(act)
                    act.triggered.connect(lambda _=False, k=key, n=name: self.set_error_style(k, [n]))
            elif a is not None and a.kind == "point":
                sub = m.addMenu("Connector")
                group = QActionGroup(sub)
                for key, label in CONNECTORS.items():
                    act = sub.addAction(label)
                    act.setCheckable(True)
                    act.setChecked(a.connector == key)
                    group.addAction(act)
                    act.triggered.connect(lambda _=False, k=key, a=a: (setattr(a, "connector", k), self.render()))
            if self.selection.has_custom_layout(target):
                m.addAction("Reset Position and Size", lambda: self.selection.reset_layout(target))
            m.addSeparator()
        m.addAction(self.act_copy_graph)
        m.addAction(self.act_paste_series)
        m.addSeparator()
        m.addAction(self.act_chart_type)
        self._populate_elements_menu()
        m.addMenu(self.elements_menu).setText("Add Chart Element")
        m.addAction("Reset Zoom", self.nav_toolbar.home).setEnabled(bool(self.figure.axes))
        m.addAction(self.act_fit)
        if self.spec.annotations:
            m.addAction("Clear Drawings and Labels", self.tool_palette.clearRequested.emit)
        m.addSeparator()
        m.addAction(self.act_dup_graph)
        add = m.addAction("Add to Figure", self._add_to_figure)
        add.setEnabled(bool(self.figure.axes))
        m.addAction(self.act_export)
        return m

    def _add_to_figure(self) -> None:
        self._stash_graph()
        uid = self.graphs[self.active_graph].uid
        self.sheets.setCurrentIndex(self.FIGURE_SHEET)
        self.figure_tab.add_graph(uid)

    def paste_series(self, text: str | None = None) -> bool:
        """Add copied cells (tab-separated, e.g. from Excel) to the graph as new
        series. A first row of names becomes the series names; a first column
        named like the X column is skipped. With no data open, the pasted
        table becomes a new dataset (first column = X)."""
        if text is None:
            from PyQt6.QtGui import QGuiApplication
            text = QGuiApplication.clipboard().text()
        rows = [ln.split("\t") for ln in (text or "").splitlines() if ln.strip()]
        if not rows:
            self.render_label.setText("Nothing to paste: copy some cells first")
            return False
        width = max(len(r) for r in rows)
        rows = [(r + [""] * width)[:width] for r in rows]

        def is_num(v: str) -> bool:
            try:
                float(v.replace(",", "")) if v.strip() else None
                return True
            except ValueError:
                return False

        header = None
        if any(c.strip() and not is_num(c) for c in rows[0]) and len(rows) > 1:
            header, rows = [c.strip() for c in rows[0]], rows[1:]
        cols = list(zip(*rows))
        key = self.dataset_combo.currentText()
        if key not in self.registry:
            names = header or (["X"] + [f"Series {i}" for i in range(1, width)] if width > 1 else ["Series 1"])
            df = pd.DataFrame({_unique(names[i] or f"Column {i + 1}", names[:i]): _to_series(c)
                               for i, c in enumerate(cols)})
            key = "Pasted data"
            n = 2
            while key in self.registry:
                key, n = f"Pasted data ({n})", n + 1
            self.registry.add(key, df)
            self.data_tab.refresh(key)
            self._dataset_added(key)
            self.render_label.setText(f"Pasted a new table: {len(df)} rows × {df.shape[1]} columns")
            return True
        ds = self.registry.datasets[key]
        df = ds.df
        start = 0
        x = self.spec.x
        if width > 1 and x and header and header[0] == x:
            start = 1  # the X values: already there
        new_names = []
        n_rows = max(len(df), len(rows))
        self.data_tab._push_undo(key, df.copy(), list(ds.functions))
        df = df.reindex(range(n_rows))
        for i in range(start, width):
            base = (header[i] if header and header[i] else f"Series {len(self.spec.y) + len(new_names) + 1}")
            name = _unique(base, [str(c) for c in df.columns])
            df[name] = _to_series(cols[i]).reindex(range(n_rows))
            new_names.append(name)
        ds.df = df
        self.data_tab.refresh(key)
        self._data_edited(key)
        for i in range(self.y_list.count()):
            item = self.y_list.item(i)
            if _item_name(item) in new_names:
                item.setSelected(True)
        self.render_label.setText(f"Pasted {len(new_names)} series: {', '.join(new_names)}")
        return True

    def _canvas_released(self, _event) -> None:
        before3d = getattr(self, "_view3d_before", None)
        if before3d is not None and self.figure.axes and self.figure.axes[0].name == "3d":
            self._view3d_before = None
            ax = self.figure.axes[0]
            if (ax.elev, ax.azim) != before3d:
                self.spec.style.view_elev = round(float(ax.elev), 1)
                self.spec.style.view_azim = round(float(ax.azim), 1)
                self._record_state()  # one undo step; exports use this view
            return
        if self._view_before is None or not self.figure.axes:
            return
        ax = self.figure.axes[0]
        after = (ax.get_xlim(), ax.get_ylim())
        if after != self._view_before:
            self._push(("view", self._generation, self._view_before, after))
        self._view_before = None

    # ------------------------------------------------------------------
    # Undo / redo (chart type, data mapping, formatting, elements,
    # annotations and zoom/pan all go through here)
    # ------------------------------------------------------------------

    def _push(self, entry: tuple) -> None:
        self._set_dirty()
        self._undo.append(entry)
        del self._undo[:-200]  # keep the last 200 steps
        self._redo.clear()
        self._last_push = time.monotonic()
        self._update_undo_actions()

    def _record_state(self) -> None:
        """Called after each successful render: remember what changed."""
        state = self.spec.to_dict()
        if self._restoring or state == self._committed:
            self._committed = state
            return
        if self._committed is not None:
            paths = _changed_paths(self._committed, state)
            recent = time.monotonic() - self._last_push < 0.8
            # Fold only repeated edits of the same field(s), e.g. typing a title;
            # adding annotations or picking series (lists) are always separate steps.
            same_field = paths == self._last_paths and not any(
                isinstance(_get_path(state, p), list) for p in paths)
            if recent and same_field and self._undo and self._undo[-1][0] == "spec":
                self._last_push = time.monotonic()  # typing in one field: keep it one step
            else:
                self._push(("spec", self._committed))
            self._last_paths = paths
        self._committed = state

    def undo(self) -> None:
        sheet = self.sheets.currentIndex()
        if sheet == self.DATA_SHEET:
            self.data_tab.undo()
        elif sheet == self.FIGURE_SHEET:
            self.figure_tab.undo()
        else:
            self._step(self._undo, self._redo, "Undo")

    def redo(self) -> None:
        sheet = self.sheets.currentIndex()
        if sheet == self.DATA_SHEET:
            self.data_tab.redo()
        elif sheet == self.FIGURE_SHEET:
            self.figure_tab.redo()
        else:
            self._step(self._redo, self._undo, "Redo")

    def _step(self, source: list, target: list, label: str) -> None:
        self.annotator.commit_text()
        self._render_timer.stop()
        if self._render_timer_pending():
            self.render()
        while source:
            entry = source.pop()
            if entry[0] == "view":
                _, gen, before, after = entry
                if gen != self._generation or not self.figure.axes:
                    continue  # that zoom belonged to a chart that has since been redrawn
                ax = self.figure.axes[0]
                lims = before if label == "Undo" else after
                ax.set_xlim(lims[0])
                ax.set_ylim(lims[1])
                self.canvas.draw_idle()
                target.append(entry)
            else:
                target.append(("spec", self.spec.to_dict()))
                self._restore(entry[1])
            self.render_label.setText(f"{label} done")
            break
        else:
            self.render_label.setText(f"Nothing to {label.lower()}")
        self._update_undo_actions()

    def _render_timer_pending(self) -> bool:
        return self._committed is not None and self.spec.to_dict() != self._committed

    def _restore(self, state: dict) -> None:
        self.spec = ChartSpec.from_dict(state)
        self._sync_widgets_from_spec()
        self._pane_context = None  # rebuild the Format pane for the restored spec
        self._restoring = True
        try:
            self.render()
        finally:
            self._restoring = False

    def _sync_widgets_from_spec(self) -> None:
        s = self.spec
        self._updating = True
        try:
            key = s.dataset_key
            if key in self.registry and key != self.dataset_combo.currentText():
                self.dataset_combo.setCurrentText(key)
            if key in self.registry:
                self._populate_columns(key)
            self.x_combo.setCurrentText(s.x or ROW_INDEX)
            self.group_combo.setCurrentText(s.group or NONE)
            self.z_combo.setCurrentText(s.z or LAST_SERIES)
            for i in range(self.y_list.count()):
                item = self.y_list.item(i)
                item.setSelected(_item_name(item) in s.y)
            self.agg_combo.setCurrentText(s.transforms.get("aggregate", "none"))
            self.sort_check.setChecked(bool(s.transforms.get("sort_x", False)))
        finally:
            self._updating = False
        self._update_chart_label()

    def _update_undo_actions(self) -> None:
        if not hasattr(self, "act_undo"):
            return
        sheet = self.sheets.currentIndex() if hasattr(self, "sheets") else self.GRAPH_SHEET
        if sheet == self.DATA_SHEET:  # Ctrl+Z on the Data sheet undoes data edits
            self.act_undo.setEnabled(self.data_tab.can_undo())
            self.act_redo.setEnabled(self.data_tab.can_redo())
        elif sheet == self.FIGURE_SHEET:
            self.act_undo.setEnabled(self.figure_tab.can_undo())
            self.act_redo.setEnabled(self.figure_tab.can_redo())
        else:
            on_graph = sheet == self.GRAPH_SHEET
            self.act_undo.setEnabled(on_graph and bool(self._undo))
            self.act_redo.setEnabled(on_graph and bool(self._redo))

    # ------------------------------------------------------------------
    # Sheets (Data | Graph | Figure) and graph sub-tabs
    # ------------------------------------------------------------------

    def _show_sheet_toolbar(self, index: int) -> None:
        for i, bars in self.sheet_toolbars.items():
            for tb in bars if isinstance(bars, tuple) else (bars,):
                tb.setVisible(i == index)
        # the Font toolbars show only while text is selected on their sheet
        self.text_bar.set_sheet_active(index == self.GRAPH_SHEET)
        self.figure_tab.text_bar.set_sheet_active(index == self.FIGURE_SHEET)

    def createPopupMenu(self):  # noqa: N802 - no "hide toolbar" menu on right-click
        return None

    def _sheet_changed(self, index: int) -> None:
        self._show_sheet_toolbar(index)
        on_graph = index == self.GRAPH_SHEET
        prev, self._last_sheet = self._last_sheet, index
        # The Format pane and chart commands only apply to the Graph sheet.
        if prev == self.GRAPH_SHEET and not on_graph:
            self.annotator.commit_text()
            self.tool_palette.set_active(None)
            self._format_was_visible = not self.format_dock.isHidden()
            self.format_dock.hide()
        elif on_graph and prev != self.GRAPH_SHEET and self._format_was_visible:
            self.format_dock.show()
        for act in (self.act_chart_type, self.act_format, self.act_export,
                    self.act_new_graph, self.act_dup_graph, self.act_delete_element, self.act_paste_series):
            act.setEnabled(on_graph)
        self.elements_button.setEnabled(on_graph)
        self._update_undo_actions()
        if index == self.DATA_SHEET:
            self.data_tab.refresh(self.dataset_combo.currentText())
        elif index == self.FIGURE_SHEET:
            self._stash_graph()
            first = not getattr(self, "_figure_shown", False)
            self._figure_shown = True
            self.figure_tab.refresh_graphs()  # live graphs pick up any edits
            if first:
                QTimer.singleShot(0, self.figure_tab.zoom_fit)

    def show_graph(self, uid: str) -> None:
        """Open graph ``uid`` on the Graph sheet."""
        for i, doc in enumerate(self.graphs):
            if doc.uid == uid:
                self.sheets.setCurrentIndex(self.GRAPH_SHEET)
                self.graph_bar.setCurrentIndex(i)
                return

    def graph_spec(self, uid: str) -> dict | None:
        for i, doc in enumerate(self.graphs):
            if doc.uid == uid:
                return self.spec.to_dict() if i == self.active_graph else doc.spec
        return None

    def _stash_graph(self) -> None:
        """Copy the open graph's state back into its GraphDoc."""
        self.annotator.commit_text()
        if self._render_timer.isActive():
            self._render_timer.stop()
            self.render()
        doc = self.graphs[self.active_graph]
        doc.spec = self.current_spec().to_dict()
        doc.undo, doc.redo = self._undo, self._redo

    def _activate_graph(self, index: int) -> None:
        """Make graph ``index`` the one being edited and draw it."""
        doc = self.graphs[index]
        self.active_graph = index
        if hasattr(self, "selection"):
            self._selected_target = None
            self.selection.target = None
        self.spec = ChartSpec.from_dict(doc.spec)
        self._undo, self._redo = doc.undo, doc.redo
        self._committed = None  # the next render sets the baseline without an undo step
        self._last_paths = set()
        self._pane_context = None
        self.tool_palette.set_active(None)
        if self.spec.dataset_key in self.registry:
            self._sync_widgets_from_spec()
        self._update_undo_actions()
        self._update_chart_label()
        self.render()

    def _switch_graph(self, index: int) -> None:
        if index < 0 or index == self.active_graph or self._updating_tabs():
            return
        self._stash_graph()
        self._activate_graph(index)

    def _updating_tabs(self) -> bool:
        return getattr(self, "_tabs_busy", False)

    def _graph_moved(self, frm: int, to: int) -> None:
        self.graphs.insert(to, self.graphs.pop(frm))
        self.active_graph = self.graph_bar.currentIndex()
        self._set_dirty()

    def _next_graph_name(self) -> str:
        used = {g.name for g in self.graphs}
        n = len(self.graphs) + 1
        while f"Graph {n}" in used:
            n += 1
        return f"Graph {n}"

    def _add_graph_doc(self, doc: GraphDoc) -> None:
        self._stash_graph()
        self.graphs.append(doc)
        self._tabs_busy = True
        try:
            self.graph_bar.addTab(doc.name)
            self.graph_bar.setCurrentIndex(len(self.graphs) - 1)
        finally:
            self._tabs_busy = False
        self.graph_bar.setTabsClosable(len(self.graphs) > 1)
        self._set_dirty()

    def new_graph(self) -> None:
        """Add a graph of the current dataset with the default mapping."""
        self._add_graph_doc(GraphDoc(self._next_graph_name(), ChartSpec().to_dict()))
        self.sheets.setCurrentIndex(self.GRAPH_SHEET)
        self.active_graph = len(self.graphs) - 1
        self.spec = ChartSpec()
        self._undo, self._redo = self.graphs[-1].undo, self.graphs[-1].redo
        self._committed = None
        self._pane_context = None
        self._update_undo_actions()
        key = self.dataset_combo.currentText()
        if key in self.registry:
            self._dataset_changed(key)  # default X / series, like opening the CSV
        else:
            self.render()

    def duplicate_graph(self, index: int) -> None:
        self._stash_graph()
        src = self.graphs[index]
        name, n = f"{src.name} (copy)", 2
        while name in {g.name for g in self.graphs}:
            name, n = f"{src.name} (copy {n})", n + 1
        self._add_graph_doc(GraphDoc(name, copy.deepcopy(src.spec)))
        self._activate_graph(len(self.graphs) - 1)

    def close_graph(self, index: int) -> None:
        if len(self.graphs) <= 1:
            return  # like Excel, there is always at least one graph
        self._stash_graph()
        self.graphs.pop(index)
        self._tabs_busy = True
        try:
            self.graph_bar.removeTab(index)
        finally:
            self._tabs_busy = False
        self.graph_bar.setTabsClosable(len(self.graphs) > 1)
        self._set_dirty()
        self._activate_graph(self.graph_bar.currentIndex())

    def rename_graph(self, index: int, name: str | None = None) -> None:
        if index < 0:
            return
        if name is None:
            name, ok = QInputDialog.getText(self, "Rename graph", "Name:",
                                            text=self.graphs[index].name)
            if not ok:
                return
        name = name.strip()
        if name:
            self.graphs[index].name = name
            self.graph_bar.setTabText(index, name)
            self._set_dirty()

    def _graph_menu(self, pos) -> None:
        index = self.graph_bar.tabAt(pos)
        if index < 0:
            return
        m = QMenu(self)
        m.addAction("Rename…", lambda: self.rename_graph(index))
        m.addAction("Duplicate", lambda: self.duplicate_graph(index))
        close = m.addAction("Close", lambda: self.close_graph(index))
        close.setEnabled(len(self.graphs) > 1)
        m.addSeparator()
        m.addAction("New Graph", self.new_graph)
        m.exec(self.graph_bar.mapToGlobal(pos))

    # -- reacting to the Data sheet --------------------------------------

    def _data_edited(self, key: str) -> None:
        self._set_dirty()
        if key != self.spec.dataset_key and self.spec.dataset_key in self.registry:
            self._sync_widgets_from_spec()  # another table's columns changed
            if key in self.spec.extra_datasets:
                self.render()
            return
        if key != self.dataset_combo.currentText():
            return
        df = self.registry.get(key)
        cols = [str(c) for c in df.columns]
        for c in numeric_columns(df):  # link new "<name> stdev" columns as error bars
            err = guess_error_column(cols, c)
            st = self.spec.series.get(c)
            if err and (st is None or not st.error_column):
                self.spec.series_style(c).error_column = err
        self._dataset_changed(key, keep_selection=True)

    def _dataset_added(self, key: str) -> None:
        self._set_dirty()
        self._updating = True
        if self.dataset_combo.findText(key) < 0:
            self.dataset_combo.addItem(key)
        self._updating = False
        if self.dataset_combo.currentText() == key or self.dataset_combo.count() == 1:
            self.dataset_combo.setCurrentText(key)
            self._dataset_changed(key)
        elif self.spec.dataset_key in self.registry:
            self._sync_widgets_from_spec()  # list the new table under the graph's own

    def _dataset_removed(self, key: str) -> None:
        self._set_dirty()
        self._table_x.pop(key, None)
        self._table_open.pop(key, None)
        if any(key in (g.spec.get("extra_datasets") or {}) for g in self.graphs):
            self._stash_graph()
            for doc in self.graphs:
                spec = ChartSpec.from_dict(doc.spec)
                if key in spec.extra_datasets:
                    drop_dataset(spec, key)
                    doc.spec = spec.to_dict()
            self.spec = ChartSpec.from_dict(self.graphs[self.active_graph].spec)
            if self.spec.dataset_key in self.registry and self.spec.dataset_key != key:
                self._sync_widgets_from_spec()
                self.render()
        was_current = self.dataset_combo.currentText() == key
        self._updating = True
        idx = self.dataset_combo.findText(key)
        if idx >= 0:
            self.dataset_combo.removeItem(idx)
        self._updating = False
        if was_current:
            nxt = self.dataset_combo.currentText()
            if nxt in self.registry:
                self._dataset_changed(nxt)
            else:
                self._deselect()
                self.render()
        elif self.spec.dataset_key in self.registry:
            self._sync_widgets_from_spec()  # the table's heading leaves the Series list

    def _table_renamed(self, old: str, new: str) -> None:
        """A table got a new name: graphs, their undo history and legends follow it."""
        cols = [str(c) for c in self.registry.get(new).columns]
        for d in (self._table_x, self._table_open):
            if old in d:
                d[new] = d.pop(old)
        # Not _stash_graph(): it re-reads the Series list, which still shows the
        # old name and would drop the renamed table's series.
        self.annotator.commit_text()
        doc = self.graphs[self.active_graph]
        doc.spec = self.spec.to_dict()
        doc.undo, doc.redo = self._undo, self._redo
        for doc in self.graphs:
            rename_dataset_in_spec(doc.spec, old, new, cols)
            for stack in (doc.undo, doc.redo):
                for entry in stack:
                    if entry and entry[0] == "spec" and isinstance(entry[1], dict):
                        rename_dataset_in_spec(entry[1], old, new, cols)
        self._updating = True
        idx = self.dataset_combo.findText(old)
        if idx >= 0:
            self.dataset_combo.setItemText(idx, new)
        self._updating = False
        self._set_dirty()
        self._activate_graph(self.active_graph)

    def _column_renamed(self, key: str, old: str, new: str) -> None:
        """Keep every graph pointing at a column after it is renamed."""
        if self._table_x.get(key) == old:
            self._table_x[key] = new
        self._stash_graph()
        for doc in self.graphs:
            if doc.spec.get("dataset_key") == key:
                rename_column_in_spec(doc.spec, old, new)
            extra = doc.spec.get("extra_datasets") or {}
            if key in extra and key != doc.spec.get("dataset_key"):
                rename_column_in_spec(doc.spec, tagged(old, key), tagged(new, key))
                if extra[key] == old:
                    extra[key] = new
        self._activate_graph(self.active_graph)

    # ------------------------------------------------------------------
    # Project files
    # ------------------------------------------------------------------

    def _set_dirty(self, dirty: bool = True) -> None:
        if dirty != self._dirty:
            self._dirty = dirty
            self._update_title()

    def _update_title(self) -> None:
        name = self.project_path.stem if self.project_path else "Untitled"
        self.setWindowTitle(f"{'*' if self._dirty else ''}{name} - PubliGraph Studio")

    def to_project(self) -> Project:
        self._stash_graph()
        datasets = [DatasetRecord(key, str(ds.path or ""), ds.df, [f.to_dict() for f in ds.functions],
                                  ds.region.to_dict() if ds.region else None, ds.part)
                    for key, ds in self.registry.datasets.items()]
        return Project(datasets, list(self.graphs), self.active_graph, self.figure_tab.to_dict())

    def save_project(self) -> bool:
        if self.project_path is None:
            return self.save_project_as()
        return self._write_project(self.project_path)

    def save_project_as(self) -> bool:
        start = str(Path(self.settings.value("last_dir", str(Path.home())))
                    / f"{self.project_path.stem if self.project_path else 'Untitled'}{EXTENSION}")
        path, _ = QFileDialog.getSaveFileName(
            self, "Save project", start, f"PubliGraph project (*{EXTENSION})")
        return bool(path) and self._write_project(Path(path))

    def _write_project(self, path: Path) -> bool:
        try:
            self.project_path = save_project(path, self.to_project())
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Could not save project", f"{path}\n\n{exc}")
            return False
        self.settings.setValue("last_dir", str(self.project_path.resolve().parent))
        self._clear_recovery()
        self._dirty = False
        self._update_title()
        self.render_label.setText(f"Saved {self.project_path.name}")
        return True

    def _confirm_discard(self) -> bool:
        """Ask to save unsaved work (only when the window is on screen)."""
        if not self._dirty or not self.isVisible():
            return True
        answer = QMessageBox.question(
            self, "Save changes?", "Save changes to this project first?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Save:
            return self.save_project()
        return answer == QMessageBox.StandardButton.Discard

    def new_project(self) -> None:
        if self._confirm_discard():
            self._load_project(Project(graphs=[GraphDoc("Graph 1", ChartSpec().to_dict())]), None)

    def open_project(self, path: str | Path | None = None) -> None:
        if not path:
            if not self._confirm_discard():
                return
            start = self.settings.value("last_dir", str(Path.home()))
            path, _ = QFileDialog.getOpenFileName(
                self, "Open project", start, f"PubliGraph project (*{EXTENSION});;All files (*)")
            if not path:
                return
        try:
            project = load_project(path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Could not open project", f"{path}\n\n{exc}")
            return
        self.settings.setValue("last_dir", str(Path(path).resolve().parent))
        self._load_project(project, Path(path))

    def _load_project(self, project: Project, path: Path | None) -> None:
        self.annotator.commit_text()
        self._render_timer.stop()
        self.registry.clear()
        for d in project.datasets:
            self.registry.add(d.key, d.df, d.source or None,
                              [ColumnFunction.from_dict(f) for f in d.functions],
                              TableRegion.from_dict(d.region) if d.region else None, d.part)
        self.graphs = project.graphs or [GraphDoc("Graph 1", ChartSpec().to_dict())]
        self._updating = True
        self.dataset_combo.clear()
        self.dataset_combo.addItems(self.registry.keys())
        self._updating = False
        self._tabs_busy = True
        try:
            while self.graph_bar.count():
                self.graph_bar.removeTab(0)
            for g in self.graphs:
                self.graph_bar.addTab(g.name)
            self.graph_bar.setCurrentIndex(project.active_graph)
        finally:
            self._tabs_busy = False
        self.graph_bar.setTabsClosable(len(self.graphs) > 1)
        self.data_tab.refresh()
        self.data_tab.clear_history()
        if not len(self.registry):
            self.data_label.setText("No dataset loaded")
        self._activate_graph(project.active_graph)
        self.figure_tab.from_dict(project.figure)  # after the graphs, so it can draw them
        self.project_path = path
        self._dirty = False
        self._update_title()

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt API)
        if self._confirm_discard():
            self._clear_recovery()
            event.accept()
        else:
            event.ignore()

    # ------------------------------------------------------------------
    # Rendering
    # ------------------------------------------------------------------

    def schedule_render(self, *_args) -> None:
        if self._updating or not hasattr(self, "live_check"):
            return
        if self.live_check.isChecked():
            self._render_timer.start()

    def fit_to_figure(self) -> None:
        if self.figure.axes:
            self.selection.fit_to_figure()

    def render(self) -> None:
        if self._updating or not hasattr(self, "render_label"):
            return
        key = self.dataset_combo.currentText()
        if key not in self.registry:
            self._show_placeholder()
            return
        spec = self.spec
        df = self.graph_df(key, spec)
        self.spec_label.setText(spec.summary())
        self._update_chart_label()
        self.annotator.reset_overlays()
        # the chart is laid out at its real size; the window only zooms it
        self.chart_frame.set_chart_size(spec.style.figure_width_in, spec.style.figure_height_in)
        self.figure.set_size_inches(*self.canvas.chart_size, forward=False)
        try:
            data = plotter.draw(self.figure, df, spec)
        except Exception as exc:  # noqa: BLE001 - surface any plotting problem
            self.last_data = None
            self._show_message(str(exc))
            self.render_label.setText("⚠ " + str(exc).splitlines()[0])
            return
        self.last_data = data
        self.selection.redraw()  # the selection box follows the redrawn element
        self.act_invert.setChecked(spec.style.inverted)
        # what shows behind a "No Fill" chart: white, or black for an inverted one
        pal = self.canvas.palette()
        pal.setColor(QPalette.ColorRole.Window, QColor("#000000" if spec.style.inverted else "#ffffff"))
        self.canvas.setPalette(pal)
        self.refresh_text_bar(self.selection.target)
        self._generation += 1
        self.nav_toolbar.update()  # old zoom history belongs to the previous drawing
        self.canvas.draw_idle()
        self._record_state()
        context = (id(spec), tuple(data.values.columns), tuple(map(str, df.columns)),
                   tuple(a.kind for a in spec.annotations), spec.variant, tuple(spec.secondary_y))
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
        """Export → choose file type and DPI/quality → choose where to save."""
        key = self.dataset_combo.currentText()
        if key not in self.registry:
            return
        spec = self.current_spec()
        start = Path(self.settings.value("last_dir", str(Path.home()))) / key
        got = ask_export(self, ["png", "jpg", "svg", "pdf"], start,
                         (spec.style.figure_width_in, spec.style.figure_height_in),
                         self.settings, "Export graph")
        if got is None:
            return
        path, opts = got
        try:
            plotter.export(self.graph_df(key, spec), spec, str(path), dpi=opts.dpi, quality=opts.quality)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Export failed", str(exc))
            return
        self.render_label.setText(f"Exported {path.name}")

    def copy_graph(self) -> bool:
        """Ctrl+C on the Graph sheet: put the graph on the clipboard as a PNG."""
        import io

        from PyQt6.QtCore import QMimeData
        from PyQt6.QtGui import QGuiApplication

        from .widgets import put_picture_on_mime

        key = self.dataset_combo.currentText()
        if key not in self.registry or self.last_data is None:
            return False
        self.annotator.commit_text()
        buf = io.BytesIO()
        dpi = int(self.settings.value("export_dpi", 300))
        spec = self.current_spec()
        plotter.export(self.graph_df(key, spec), spec, buf, dpi=dpi, fmt="png")
        png = buf.getvalue()
        mime = QMimeData()
        put_picture_on_mime(mime, png)  # PNG formats keep a "No Fill" background transparent
        QGuiApplication.clipboard().setMimeData(mime)
        self.render_label.setText(f"Copied the graph as a picture ({dpi} dpi)")
        return True


class _GraphProvider:
    """What the Figure sheet needs to know about the window's graphs."""

    def __init__(self, window: MainWindow) -> None:
        self.w = window

    def graphs(self) -> list[tuple[str, str]]:
        return [(g.uid, g.name) for g in self.w.graphs]

    def _spec_and_data(self, uid: str):
        d = self.w.graph_spec(uid)
        if d is None:
            return None, None
        key = d.get("dataset_key")
        df = self.w.graph_df(key, ChartSpec.from_dict(d)) if key in self.w.registry else None
        return d, df

    def graph_size(self, uid: str) -> tuple[float, float]:
        """The graph's chart size (Format › Chart Area), in points."""
        d = self.w.graph_spec(uid) or {}
        st = d.get("style", {})
        return float(st.get("figure_width_in", 6.4)) * 72, float(st.get("figure_height_in", 4.0)) * 72

    def graph_token(self, uid: str) -> str | None:
        import json

        import pandas as pd

        d, df = self._spec_and_data(uid)
        if d is None:
            return None
        data = "" if df is None else str(int(pd.util.hash_pandas_object(df, index=False).sum())) \
            + "|" + "|".join(map(str, df.columns))
        return json.dumps(d, sort_keys=True, default=str) + data

    def render_svg(self, uid: str, w_pt: float, h_pt: float) -> bytes | None:
        d, df = self._spec_and_data(uid)
        if d is None or df is None:
            return None
        return plotter.render_svg(df, ChartSpec.from_dict(d), w_pt / 72, h_pt / 72)
