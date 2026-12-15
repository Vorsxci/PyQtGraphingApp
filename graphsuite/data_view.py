"""The Data sheet: a spreadsheet over the loaded table.

* Cells are edited in place; rows and columns can be inserted, deleted and
  renamed from the right-click menus (on cells or on the row/column headers).
* Copy/paste works with Excel (tab-separated text on the clipboard).
* **Add Function…** makes a live column (Average, Standard deviation, SEM,
  Median, Min, Max, Sum, Count of the picked columns, row by row). Function
  columns are shaded, can't be typed over, and update when their inputs do.
* The model reads straight from the DataFrame and Qt only asks for the cells
  on screen, so large tables stay fast.

All changes go through :class:`DataTab`, which keeps its own undo history and
emits ``dataEdited(key)`` so the window can redraw graphs that use the data.
Original CSV files are never written.
"""

from __future__ import annotations

import pandas as pd
from PyQt6.QtCore import QAbstractTableModel, QModelIndex, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QGuiApplication, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QToolBar,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from .data_functions import (
    FUNCTIONS,
    ColumnFunction,
    apply_functions,
    column_letters,
    default_name,
    formula_cells,
    parse_range,
    rename_in_functions,
    rows_deleted,
    rows_inserted,
)
from .icons import set_icon

FUNCTION_TINT = QColor("#3a78d8")  # blended lightly into the app's own cell colour


def function_background() -> QColor:
    """Formula cells: the app's cell colour with a faint blue tint, so it reads
    well in both light and dark Windows themes."""
    from PyQt6.QtGui import QPalette
    base = QGuiApplication.palette().color(QPalette.ColorRole.Base)
    a = 0.16
    return QColor(
        round(base.red() * (1 - a) + FUNCTION_TINT.red() * a),
        round(base.green() * (1 - a) + FUNCTION_TINT.green() * a),
        round(base.blue() * (1 - a) + FUNCTION_TINT.blue() * a),
    )

MAX_UNDO = 50


def _excel_letters(i: int) -> str:
    out = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        out = chr(65 + r) + out
    return out


def _parse_number(text: str) -> float | None:
    """A float for ``text``, NaN for blank, None if it isn't a number."""
    t = text.strip()
    if not t:
        return float("nan")
    try:
        return float(t)
    except ValueError:
        return None


def set_cell(df: pd.DataFrame, row: int, col: int, text: str, lenient: bool = False) -> bool:
    """Write ``text`` into ``df`` keeping column types sensible.

    Numeric columns take numbers (or blank). Text in a numeric column is
    refused unless the column is empty or ``lenient`` (pasting) is set, in
    which case the column becomes a text column.
    """
    name = df.columns[col]
    series = df[name]
    if pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series):
        value = _parse_number(text)
        if value is None:
            if not (lenient or series.isna().all()):
                return False
            df[name] = series.astype(object)
            df.iat[row, col] = text.strip()
            return True
        if pd.api.types.is_integer_dtype(series) and (pd.isna(value) or not float(value).is_integer()):
            df[name] = series.astype(float)
        if pd.api.types.is_integer_dtype(df[name]):
            value = int(value)
        df.iat[row, col] = value
        return True
    t = text.strip()
    value = _parse_number(t)
    others = series.drop(index=series.index[row])
    if value is not None and t and others.isna().all():  # an empty text column becomes numeric
        df[name] = pd.Series(float("nan"), index=df.index)
        df.iat[row, col] = value
        return True
    df.iat[row, col] = t if t else None
    return True


class DataFrameModel(QAbstractTableModel):
    def __init__(self, df: pd.DataFrame | None = None, parent=None) -> None:
        super().__init__(parent)
        self._df = df if df is not None else pd.DataFrame()
        self._cells: dict[tuple[int, str], ColumnFunction] = {}  # cells filled by a function
        self._fn_columns: set[str] = set()
        self.editor = None  # callable(row, col, text) -> bool, set by DataTab

    def set_frame(self, df: pd.DataFrame | None, functions: list | None = None) -> None:
        self.beginResetModel()
        self._df = df if df is not None else pd.DataFrame()
        self.set_functions(functions)
        self.endResetModel()

    def set_functions(self, functions: list | None) -> None:
        self._cells = formula_cells(list(functions or []), len(self._df))
        self._fn_columns = {name for _r, name in self._cells}

    def refresh_values(self) -> None:
        """Cells changed but the shape didn't: repaint without losing the selection."""
        if self.rowCount() and self.columnCount():
            self.dataChanged.emit(self.index(0, 0),
                                  self.index(self.rowCount() - 1, self.columnCount() - 1))

    def frame(self) -> pd.DataFrame:
        return self._df

    def function_at(self, row: int, col: int) -> ColumnFunction | None:
        if not (0 <= col < self._df.shape[1]):
            return None
        return self._cells.get((row, str(self._df.columns[col])))

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802 (Qt API)
        return 0 if parent.isValid() else len(self._df)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else self._df.shape[1]

    def flags(self, index):
        f = super().flags(index)
        if index.isValid() and self.editor:
            f |= Qt.ItemFlag.ItemIsEditable
        return f

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        value = self._df.iat[index.row(), index.column()]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            if pd.isna(value):
                return ""
            if isinstance(value, float):
                if role == Qt.ItemDataRole.EditRole:
                    return str(int(value)) if value.is_integer() else repr(float(value))
                return f"{value:.6g}"
            return str(value)
        if role == Qt.ItemDataRole.TextAlignmentRole:
            numeric = pd.api.types.is_numeric_dtype(self._df.dtypes.iloc[index.column()])
            return (Qt.AlignmentFlag.AlignRight if numeric else Qt.AlignmentFlag.AlignLeft) \
                | Qt.AlignmentFlag.AlignVCenter
        if role == Qt.ItemDataRole.ToolTipRole:
            f = self.function_at(index.row(), index.column())
            return f"= {f.describe([str(c) for c in self._df.columns])}" if f else None
        if role == Qt.ItemDataRole.BackgroundRole:
            # Empty cells keep the app's own colour (no tint), so typed text
            # stays readable in light and dark themes.
            if self.function_at(index.row(), index.column()):
                return function_background()
        return None

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole) -> bool:  # noqa: N802
        if role != Qt.ItemDataRole.EditRole or not index.isValid() or self.editor is None:
            return False
        return bool(self.editor(index.row(), index.column(), str(value)))

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if orientation == Qt.Orientation.Horizontal:
            if section >= self._df.shape[1]:
                return None
            name = str(self._df.columns[section])
            mark = "  ƒ" if name in self._fn_columns else ""
            return f"{_excel_letters(section)}{mark}\n{name}"
        return str(section + 1)


class FunctionDialog(QDialog):
    """Like a simple Excel "=": pick a function and a range of cells; the result
    goes in the cell that was selected. Drag across cells in the table while
    this is open to choose the range (or type one like B2:B7)."""

    def __init__(self, all_columns: list[str], numeric: list[str], n_rows: int,
                 target_col: str | None, target_row: int, default_range: str = "",
                 preset: ColumnFunction | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Edit Function" if preset else "Add Function")
        self.setMinimumWidth(380)
        self._all = list(all_columns)
        self._numeric = list(numeric)
        self._n_rows = n_rows
        self.target_col = target_col  # None: a new column at the end
        self.target_row = target_row
        self._name_edited = False

        self.func = QComboBox()
        self.func.addItems(list(FUNCTIONS))
        self.range_edit = QLineEdit(default_range)
        self.range_edit.setPlaceholderText("e.g. B2:B7")
        hint = QLabel("Drag across cells in the table while this window is open, or type a range.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #666;")
        self.range_info = QLabel()
        self.range_info.setStyleSheet("color: #555;")
        self.range_info.setWordWrap(True)
        self.result = QComboBox()
        self.result.addItem("One value", "total")
        self.result.addItem("One per row (fills down the column)", "row")
        self.where = QLabel()
        self.where.setWordWrap(True)
        self.name = QLineEdit()
        self.name.textEdited.connect(lambda _t: setattr(self, "_name_edited", True))
        self.msg = QLabel()
        self.msg.setStyleSheet("color: #b00;")
        self.msg.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        self.ok = buttons.button(QDialogButtonBox.StandardButton.Ok)

        form = QFormLayout(self)
        form.addRow("Function", self.func)
        form.addRow("Of cells", self.range_edit)
        form.addRow(hint)
        form.addRow(self.range_info)
        form.addRow("Result", self.result)
        form.addRow(self.where)
        if target_col is None:
            form.addRow("New column name", self.name)
        self.name.setVisible(target_col is None)
        note = QLabel("Stays up to date when the data changes. Typing over the result replaces it.")
        note.setWordWrap(True)
        note.setStyleSheet("color: #666;")
        form.addRow(note)
        form.addRow(self.msg)
        form.addRow(buttons)

        if preset:
            self.func.setCurrentText(preset.func)
            self.result.setCurrentIndex(max(0, self.result.findData(preset.mode)))
            self.range_edit.setText(self._range_text(preset))
            self.result.setEnabled(False)  # edits keep where the results go
        self.func.currentTextChanged.connect(self._update)
        self.range_edit.textChanged.connect(self._update)
        self.result.currentIndexChanged.connect(self._update)
        self._update()

    def _range_text(self, f: ColumnFunction) -> str:
        if not f.columns or any(c not in self._all for c in f.columns):
            return ""
        a, b = self._all.index(f.columns[0]), self._all.index(f.columns[-1])
        if f.rows:
            return f"{column_letters(a)}{f.rows[0] + 1}:{column_letters(b)}{f.rows[1] + 1}"
        return f"{column_letters(a)}:{column_letters(b)}"

    def set_selection_range(self, text: str) -> None:
        """The table selection changed: use it as the range (like Excel)."""
        if text and self.isVisible():
            self.range_edit.setText(text)

    def _parsed(self):
        return parse_range(self.range_edit.text(), self._all, self._n_rows)

    def picked(self) -> list[str]:
        try:
            return self._parsed()[0]
        except ValueError:
            return []

    def _target_letter(self) -> str:
        if self.target_col is None:
            return column_letters(len(self._all))
        return column_letters(self._all.index(self.target_col))

    def _update(self, *_a) -> None:
        func = self.func.currentText()
        try:
            cols, rows = self._parsed()
            info = f"{', '.join(cols)}; " + (f"rows {rows[0] + 1}-{rows[1] + 1}" if rows else "all rows")
            bad = [c for c in cols if c not in self._numeric]
            if bad:
                info += f"  (not numbers: {', '.join(bad)})"
        except ValueError as exc:
            cols, rows, info = [], None, str(exc) if self.range_edit.text().strip() else ""
        self.range_info.setText(info)
        letter = self._target_letter()
        if self.result.currentData() == "total":
            self.where.setText(f"Result goes in <b>{letter}{self.target_row + 1}</b>")
        else:
            span = f"{letter}{rows[0] + 1}:{letter}{rows[1] + 1}" if rows else f"column {letter}"
            self.where.setText(f"Results go in <b>{span}</b>, one per row of the range")
        if self.target_col is None and not self._name_edited:
            self.name.setText(default_name(func, cols, self._all))
        self.ok.setEnabled(bool(cols))

    def _accept(self) -> None:
        name = self.target_col or self.name.text().strip()
        try:
            cols, rows = self._parsed()
        except ValueError as exc:
            self.msg.setText(str(exc))
            return
        if not name:
            self.msg.setText("Give the new column a name.")
        elif self.target_col is None and name in self._all:
            self.msg.setText(f'There is already a column called "{name}".')
        elif name in cols and (self.result.currentData() == "row" or rows is None
                               or rows[0] <= self.target_row <= rows[1]):
            self.msg.setText("The result can't go inside the range it summarises.")
        else:
            self.accept()

    def results(self) -> list[ColumnFunction]:
        cols, rows = self._parsed()
        mode = self.result.currentData()
        name = self.target_col or self.name.text().strip()
        return [ColumnFunction(name, self.func.currentText(), cols, rows, mode,
                               self.target_row if mode == "total" else None)]


class DataTab(QWidget):
    """Dataset picker + editable table."""

    dataEdited = pyqtSignal(str)  # dataset key whose values or columns changed
    datasetAdded = pyqtSignal(str)
    datasetRemoved = pyqtSignal(str)
    columnRenamed = pyqtSignal(str, str, str)  # key, old, new
    tableRenamed = pyqtSignal(str, str)  # old key, new key
    undoChanged = pyqtSignal()
    status = pyqtSignal(str)

    def __init__(self, registry, parent=None) -> None:
        super().__init__(parent)
        self.registry = registry
        self._undo: list[tuple] = []
        self._redo: list[tuple] = []
        self.combo = QComboBox()
        self.combo.setMinimumWidth(200)
        self.combo.currentTextChanged.connect(self._show)
        self.info = QLabel()
        self.info.setStyleSheet("color: #555;")
        # Data sheet toolbar (shown in the main window's toolbar row)
        tb = self.toolbar = QToolBar("Data")
        tb.setObjectName("DataToolbar")
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        tb.setIconSize(QSize(20, 20))
        for text, icon_name, tip, slot in (
                ("New Table", "table_add", "Start an empty table to type or paste data into",
                 lambda: self.new_table()),
                ("Rename Table…", "pen",
                 "Name this table as it should appear in graphs and legends (the file keeps its name)",
                 lambda: self.rename_table()),
                ("Delete Table", "table_dismiss", "Delete the table shown here from the project",
                 lambda: self.delete_table()),
                ("Add Function…", "math_formula",
                 "Average, Stdev, SEM, Min, Max, Count… of a range, into the selected cell",
                 lambda: self.add_function()),
                (None, None, None, None),
                ("Insert Row", "table_insert_row", "Insert a row below the selected cell",
                 self._toolbar_insert_row),
                ("Insert Column", "table_insert_column", "Insert a column right of the selected cell",
                 self._toolbar_insert_column),
                ("Delete Rows", "table_delete_row", "Delete the selected rows", self._toolbar_delete_rows),
                ("Delete Columns", "table_delete_column", "Delete the selected columns",
                 self._toolbar_delete_cols)):
            if text is None:
                tb.addSeparator()
                continue
            act = tb.addAction(text, slot)
            act.setToolTip(tip)
            set_icon(act, icon_name)

        self.model = DataFrameModel()
        self.model.editor = self.edit_cell
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setDefaultSectionSize(22)
        self.table.horizontalHeader().setDefaultSectionSize(110)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked
                                   | QAbstractItemView.EditTrigger.EditKeyPressed
                                   | QAbstractItemView.EditTrigger.AnyKeyPressed)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._cell_menu)
        for header, handler in ((self.table.horizontalHeader(), self._column_menu),
                                (self.table.verticalHeader(), self._row_menu)):
            header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            header.customContextMenuRequested.connect(handler)
        self.table.horizontalHeader().sectionDoubleClicked.connect(self.rename_column)
        for keys, slot in ((QKeySequence.StandardKey.Copy, self.copy_selection),
                           (QKeySequence.StandardKey.Paste, self.paste),
                           (QKeySequence.StandardKey.Delete, self.clear_selection)):
            sc = QShortcut(QKeySequence(keys), self.table)
            sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            sc.activated.connect(lambda slot=slot: slot())

        top = QHBoxLayout()
        top.addWidget(QLabel("Dataset"))
        top.addWidget(self.combo)
        top.addWidget(self.info, 1)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.table, 1)
        self.refresh()

    # ------------------------------------------------------------------
    # Showing data
    # ------------------------------------------------------------------

    @property
    def key(self) -> str:
        return self.combo.currentText()

    @property
    def dataset(self):
        return self.registry.datasets.get(self.key)

    def refresh(self, current: str | None = None) -> None:
        """Re-read the registry (after loading, reloading or opening a project)."""
        keys = self.registry.keys()
        current = current or self.combo.currentText()
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItems(keys)
        if current in keys:
            self.combo.setCurrentText(current)
        self.combo.blockSignals(False)
        self._show(self.combo.currentText())

    def clear_history(self) -> None:
        self._undo.clear()
        self._redo.clear()
        self.undoChanged.emit()

    def _show(self, key: str) -> None:
        ds = self.registry.datasets.get(key)
        if ds is not None:
            self.model.set_frame(ds.df, ds.functions)
        else:
            self.model.set_frame(None)
        self._update_info()

    def _update_info(self) -> None:
        ds = self.dataset
        if ds is None:
            self.info.setText("Open a CSV (Ctrl+O), or press New Table to type or paste data")
            return
        text = f"{len(ds.df):,} rows × {ds.df.shape[1]} columns"
        if ds.functions:
            n = len(ds.functions)
            text += f"  ·  {n} function{'s' if n > 1 else ''} (shaded cells; hover to see)"
        self.info.setText(text)

    # ------------------------------------------------------------------
    # Editing core: snapshot -> change -> recompute functions -> notify
    # ------------------------------------------------------------------

    def _push_undo(self, key: str, df: pd.DataFrame, functions: list) -> None:
        self._undo.append((key, df, [f.to_dict() for f in functions]))
        del self._undo[:-MAX_UNDO]
        self._redo.clear()
        self.undoChanged.emit()

    def _snapshot(self) -> None:
        ds = self.dataset
        self._push_undo(self.key, ds.df.copy(), ds.functions)

    def _changed(self, structural: bool) -> None:
        ds = self.dataset
        try:
            apply_functions(ds.df, ds.functions)
        except Exception as exc:  # noqa: BLE001
            self.status.emit(f"Function columns: {exc}")
        if structural:
            self.model.set_frame(ds.df, ds.functions)
        else:
            self.model.set_functions(ds.functions)
            self.model.refresh_values()
        self._update_info()
        self.dataEdited.emit(self.key)

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> None:
        self._step(self._undo, self._redo, "Undo")

    def redo(self) -> None:
        self._step(self._redo, self._undo, "Redo")

    def _step(self, source, target, label) -> None:
        if not source:
            self.status.emit(f"Nothing to {label.lower()}")
            return
        key, df, funcs = source.pop()
        ds = self.registry.datasets.get(key)
        if ds is None:
            self.undoChanged.emit()
            return
        target.append((key, ds.df.copy(), [f.to_dict() for f in ds.functions]))
        ds.df = df
        ds.functions = [ColumnFunction.from_dict(f) for f in funcs]
        if self.key != key:
            self.combo.setCurrentText(key)
        self._changed(structural=True)
        self.undoChanged.emit()
        self.status.emit(f"{label} done")

    # -- cells ---------------------------------------------------------

    def _take_over(self, row: int, col: int) -> bool:
        """Typing into a function's result cell replaces the function (like Excel).
        Returns False for cells of a one-per-row function, which can't be typed over."""
        f = self.model.function_at(row, col)
        if f is None:
            return True
        if f.mode == "row":
            self.status.emit(f'This cell is one of the results of "{f.describe()}". '
                             "Right-click › Convert to Values first to type over it.")
            return False
        self.dataset.functions.remove(f)
        return True

    def edit_cell(self, row: int, col: int, text: str) -> bool:
        ds = self.dataset
        if ds is None:
            return False
        before, funcs_before = ds.df.copy(), [ColumnFunction.from_dict(f.to_dict()) for f in ds.functions]
        had_function = self.model.function_at(row, col) is not None
        if not self._take_over(row, col):
            return False
        if not set_cell(ds.df, row, col, text):
            ds.functions = funcs_before
            self.status.emit(f'"{text}" is not a number; column "{ds.df.columns[col]}" holds numbers')
            return False
        if not had_function and ds.df.equals(before) and (before.dtypes == ds.df.dtypes).all():
            return True
        self._push_undo(self.key, before, funcs_before)
        self._changed(structural=before.dtypes.iloc[col] != ds.df.dtypes.iloc[col])
        return True

    def _selected_cells(self) -> list[tuple[int, int]]:
        return sorted((i.row(), i.column()) for i in self.table.selectionModel().selectedIndexes())

    def copy_selection(self) -> str:
        cells = self._selected_cells()
        if not cells:
            return ""
        rows = sorted({r for r, _ in cells})
        cols = sorted({c for _, c in cells})
        text = "\n".join("\t".join(self.model.data(self.model.index(r, c), Qt.ItemDataRole.EditRole) or ""
                                   for c in cols) for r in rows)
        QGuiApplication.clipboard().setText(text)
        return text

    def paste(self, text: str | None = None) -> None:
        """Paste tab-separated text (e.g. copied from Excel) at the current cell."""
        if text is None:
            text = QGuiApplication.clipboard().text()
        if not text.strip():
            return
        if self.dataset is None:
            self.new_table(rows=0, cols=0)
        ds = self.dataset
        grid = [line.split("\t") for line in text.replace("\r\n", "\n").rstrip("\n").split("\n")]
        cur = self.table.currentIndex()
        r0, c0 = (cur.row(), cur.column()) if cur.isValid() else (0, 0)
        self._snapshot()
        width = max(len(line) for line in grid)
        while ds.df.shape[1] < c0 + width:
            ds.df[self._new_column_name(ds.df)] = pd.Series(float("nan"), index=ds.df.index)
        if len(ds.df) < r0 + len(grid):
            self._append_blank_rows(r0 + len(grid) - len(ds.df))
        df = ds.df
        self.model.set_frame(df, ds.functions)
        skipped = 0
        for i, line in enumerate(grid):
            for j, cell in enumerate(line):
                f = self.model.function_at(r0 + i, c0 + j)
                if f is not None and f.mode == "row":
                    skipped += 1
                    continue
                if f is not None:
                    ds.functions.remove(f)
                    self.model.set_functions(ds.functions)
                set_cell(df, r0 + i, c0 + j, cell, lenient=True)
        self._changed(structural=True)
        self.table.setCurrentIndex(self.model.index(r0, c0))
        if skipped:
            self.status.emit("Cells filled by a one-per-row function were skipped")

    def clear_selection(self) -> None:
        if self.dataset is None:
            return
        cells = [(r, c) for r, c in self._selected_cells()
                 if (f := self.model.function_at(r, c)) is None or f.mode == "total"]
        if not cells:
            return
        self._snapshot()
        for r, c in cells:
            f = self.model.function_at(r, c)
            if f is not None and f in self.dataset.functions:
                self.dataset.functions.remove(f)  # clearing a result removes its function
            set_cell(self.dataset.df, r, c, "")
        self._changed(structural=False)

    # -- rows ----------------------------------------------------------

    @staticmethod
    def _blank(df: pd.DataFrame, count: int) -> pd.DataFrame:
        def dtype(c):
            d = df[c].dtype
            return float if pd.api.types.is_integer_dtype(d) or pd.api.types.is_bool_dtype(d) else d
        return pd.DataFrame({c: pd.Series([None] * count, dtype=dtype(c)) for c in df.columns})

    def _append_blank_rows(self, count: int) -> None:
        ds = self.dataset
        if ds.df.shape[1] == 0:
            ds.df = pd.DataFrame(index=range(len(ds.df) + count))
            return
        ds.df = pd.concat([ds.df, self._blank(ds.df, count)], ignore_index=True)

    def insert_rows(self, at: int, count: int = 1) -> None:
        ds = self.dataset
        if ds is None:
            return
        self._snapshot()
        df = ds.df
        at = max(0, min(at, len(df)))
        ds.df = pd.concat([df.iloc[:at], self._blank(df, count), df.iloc[at:]], ignore_index=True)
        rows_inserted(ds.functions, at, count)
        self._changed(structural=True)

    def delete_rows(self, rows: list[int]) -> None:
        ds = self.dataset
        if ds is None or not rows:
            return
        self._snapshot()
        ds.df = ds.df.drop(index=ds.df.index[sorted(set(rows))]).reset_index(drop=True)
        ds.functions = rows_deleted(ds.functions, rows)
        self._changed(structural=True)

    # -- columns -------------------------------------------------------

    @staticmethod
    def _new_column_name(df: pd.DataFrame) -> str:
        n = df.shape[1] + 1
        while f"Column {n}" in df.columns:
            n += 1
        return f"Column {n}"

    def insert_column(self, at: int, name: str | None = None) -> None:
        ds = self.dataset
        if ds is None:
            return
        if name is None:
            name, ok = QInputDialog.getText(self, "Insert column", "Column name:",
                                            text=self._new_column_name(ds.df))
            if not ok:
                return
        name = name.strip()
        if not name:
            return
        if name in ds.df.columns:
            self.status.emit(f'There is already a column called "{name}"')
            return
        self._snapshot()
        ds.df.insert(max(0, min(at, ds.df.shape[1])), name, pd.Series(float("nan"), index=ds.df.index))
        self._changed(structural=True)

    def delete_columns(self, cols: list[int]) -> None:
        ds = self.dataset
        if ds is None or not cols:
            return
        names = [str(ds.df.columns[c]) for c in sorted(set(cols))]
        self._snapshot()
        ds.df = ds.df.drop(columns=names)
        ds.functions = [f for f in ds.functions if f.name not in names]
        self._changed(structural=True)

    def rename_column(self, col: int, new: str | None = None) -> None:
        ds = self.dataset
        if ds is None or not 0 <= col < ds.df.shape[1]:
            return
        old = str(ds.df.columns[col])
        if new is None:
            new, ok = QInputDialog.getText(self, "Rename column", "Column name:", text=old)
            if not ok:
                return
        new = new.strip()
        if not new or new == old:
            return
        if new in ds.df.columns:
            self.status.emit(f'There is already a column called "{new}"')
            return
        self._snapshot()
        ds.df = ds.df.rename(columns={old: new})
        rename_in_functions(ds.functions, old, new)
        self.columnRenamed.emit(self.key, old, new)  # graphs follow the rename before they redraw
        self._changed(structural=True)

    # -- functions -----------------------------------------------------

    def numeric_columns(self, exclude: str | None = None) -> list[str]:
        df = self.dataset.df
        return [str(c) for c in df.columns if str(c) != exclude and pd.api.types.is_numeric_dtype(df[c])]

    def _autosum_range(self, row: int, col: int) -> str:
        """Excel's AutoSum guess: the numbers just above the cell, else just left of it."""
        df = self.dataset.df
        if col >= df.shape[1]:
            return ""

        def is_num(r: int, c: int) -> bool:
            return pd.notna(pd.to_numeric(pd.Series([df.iat[r, c]]), errors="coerce").iloc[0])

        r = min(row, len(df)) - 1
        top = None
        while r >= 0 and is_num(r, col):
            top, r = r, r - 1
        if top is not None:
            L = column_letters(col)
            return f"{L}{top + 1}:{L}{min(row, len(df))}"
        if row < len(df):
            c, left = col - 1, None
            while c >= 0 and is_num(row, c):
                left, c = c, c - 1
            if left is not None:
                return f"{column_letters(left)}{row + 1}:{column_letters(col - 1)}{row + 1}"
        return ""

    def add_function(self, row: int | None = None, col: int | None = None,
                     functions: list[ColumnFunction] | None = None) -> None:
        """Put a live function's result in the selected cell (like Excel's "=").

        With several cells selected, they are the range and the result goes in
        the cell just below them. With nothing selected, it goes in a new column.
        """
        ds = self.dataset
        if ds is None:
            return
        if functions is None:
            cells = self._selected_cells()
            default = ""
            if len(cells) > 1:  # a selected block: summarise it, result underneath
                default = self.selection_range()
                row = max(r for r, _ in cells) + 1
                col = min(c for _, c in cells)
            elif row is None or col is None:
                cur = self.table.currentIndex()
                row, col = (cur.row(), cur.column()) if cur.isValid() else (0, None)
            if col is not None and not default:
                default = self._autosum_range(row, col)
            target = str(ds.df.columns[col]) if col is not None else None
            dlg = FunctionDialog(list(map(str, ds.df.columns)), self.numeric_columns(), len(ds.df),
                                 target, row, default, parent=self)
            self._open_dialog(dlg, lambda: self.add_function(functions=dlg.results()))
            return
        self._snapshot()
        for f in functions:
            need = max(f.result_rows(10**9)[:1] or [0]) + 1 if f.mode == "total" else 0
            if need > len(ds.df):
                self._append_blank_rows(need - len(ds.df))
            if f.name not in ds.df.columns:
                ds.df[f.name] = pd.Series(float("nan"), index=ds.df.index)
            mine = set(f.result_rows(len(ds.df)))
            # A new function replaces any function already writing into the same cells.
            ds.functions = [g for g in ds.functions
                            if g.name != f.name or not mine & set(g.result_rows(len(ds.df)))]
            ds.functions.append(f)
        self._changed(structural=True)
        cols = list(map(str, ds.df.columns))
        self.status.emit("Added " + ", ".join(
            f"{column_letters(cols.index(f.name))}"
            f"{(f.result_rows(len(ds.df)) or [0])[0] + 1} = {f.describe(cols)}" for f in functions))

    def selection_range(self) -> str:
        """The selected cells as an Excel-style range ("B2:D7"), or ""."""
        cells = self._selected_cells()
        if not cells:
            return ""
        rows = [r for r, _ in cells]
        cols = [c for _, c in cells]
        return f"{column_letters(min(cols))}{min(rows) + 1}:{column_letters(max(cols))}{max(rows) + 1}"

    def _open_dialog(self, dlg: QDialog, on_ok) -> None:
        """Show a function dialog without blocking the table, so cells can be
        selected for its range while it is open."""
        dlg.setModal(False)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        sel = self.table.selectionModel()

        def follow(*_a) -> None:
            dlg.set_selection_range(self.selection_range())

        sel.selectionChanged.connect(follow)
        dlg.finished.connect(lambda _r: sel.selectionChanged.disconnect(follow))
        dlg.accepted.connect(on_ok)
        self._dialog = dlg
        dlg.show()

    def function_at(self, row: int, col: int) -> ColumnFunction | None:
        return self.model.function_at(row, col) if self.dataset is not None else None

    def edit_function(self, row: int, col: int, new: ColumnFunction | None = None) -> None:
        ds = self.dataset
        f = self.function_at(row, col)
        if f is None:
            return
        if new is None:
            dlg = FunctionDialog(list(map(str, ds.df.columns)), self.numeric_columns(), len(ds.df),
                                 f.name, f.cell if f.cell is not None else row, preset=f, parent=self)
            self._open_dialog(dlg, lambda: self.edit_function(row, col, dlg.results()[0]))
            return
        self._snapshot()
        f = self.function_at(row, col)  # same function, from the live list
        f.func, f.columns, f.rows = new.func, list(new.columns), new.rows
        self._changed(structural=True)

    def convert_to_values(self, row: int, col: int) -> None:
        """Keep the numbers, drop the function."""
        ds = self.dataset
        f = self.function_at(row, col)
        if f is None:
            return
        self._snapshot()
        ds.functions.remove(f)
        self._changed(structural=True)

    # -- new tables ----------------------------------------------------

    def new_table(self, rows: int = 20, cols: int = 3) -> str:
        n = 1
        while f"Table {n}" in self.registry:
            n += 1
        key = f"Table {n}"
        names = (["X"] + [f"Y{i}" for i in range(1, cols)]) if cols else []
        df = pd.DataFrame({c: pd.Series([float("nan")] * rows, dtype=float) for c in names},
                          index=range(rows))
        self.registry.add(key, df)
        self.refresh(key)
        self.datasetAdded.emit(key)
        return key

    def rename_table(self, key: str | None = None, new: str | None = None) -> bool:
        """Rename a table. The name is the app's own: the file on disk is never
        renamed, and graphs and legends follow the new name."""
        key = key or self.combo.currentText()
        if key not in self.registry:
            return False
        if new is None:
            new, ok = QInputDialog.getText(
                self, "Rename Table",
                "Table name (used in graphs and legends; the file keeps its name):", text=key)
            if not ok:
                return False
        new = new.strip()
        if not new or new == key:
            return False
        if new in self.registry:
            self.status.emit(f'There is already a table called "{new}"')
            return False
        self.registry.rename(key, new)
        self._undo = [((new if u[0] == key else u[0]), *u[1:]) for u in self._undo]
        self._redo = [((new if u[0] == key else u[0]), *u[1:]) for u in self._redo]
        self.refresh(new)
        self.tableRenamed.emit(key, new)
        self.status.emit(f'Renamed table "{key}" to "{new}"')
        return True

    def delete_table(self, key: str | None = None, confirm: bool = True) -> bool:
        """Remove a table from the project (the CSV file on disk is never touched).
        Graphs that used it stay, showing that their data is missing."""
        key = key or self.combo.currentText()
        if key not in self.registry:
            return False
        if confirm:
            from PyQt6.QtWidgets import QMessageBox
            answer = QMessageBox.question(
                self, "Delete Table",
                f'Delete the table "{key}" from this project?\n\n'
                "The CSV file on disk is not changed. Graphs that use this table will "
                "be empty until you open its data again. This can't be undone.")
            if answer != QMessageBox.StandardButton.Yes:
                return False
        self.registry.remove(key)
        self._undo = [u for u in self._undo if u[0] != key]
        self._redo = [u for u in self._redo if u[0] != key]
        self.undoChanged.emit()
        self.refresh()
        self.datasetRemoved.emit(key)
        self.status.emit(f'Deleted table "{key}"')
        return True

    # ------------------------------------------------------------------
    # Menus
    # ------------------------------------------------------------------

    def _selected_rows(self, fallback: int) -> list[int]:
        rows = sorted({r for r, _ in self._selected_cells()})
        return rows if fallback in rows else [fallback]

    def _selected_cols(self, fallback: int) -> list[int]:
        cols = sorted({c for _, c in self._selected_cells()})
        return cols if fallback in cols else [fallback]

    def _add_function_actions(self, m: QMenu, row: int | None, col: int | None) -> None:
        m.addAction("Add Function…", lambda: self.add_function(row, col))
        f = self.function_at(row, col) if row is not None and col is not None else None
        if f is not None:
            info = m.addAction(f"=  {f.describe(list(map(str, self.dataset.df.columns)))}")
            info.setEnabled(False)
            m.addAction("Edit Function…", lambda: self.edit_function(row, col))
            m.addAction("Convert to Values", lambda: self.convert_to_values(row, col))

    # toolbar: act on the current cell, or at the end when nothing is selected
    def _current(self) -> tuple[int, int] | None:
        if self.dataset is None:
            return None
        idx = self.table.currentIndex()
        if idx.isValid():
            return idx.row(), idx.column()
        return len(self.dataset.df) - 1, self.dataset.df.shape[1] - 1

    def _toolbar_insert_row(self) -> None:
        if (rc := self._current()) is not None:
            self.insert_rows(rc[0] + 1)

    def _toolbar_insert_column(self) -> None:
        if (rc := self._current()) is not None:
            self.insert_column(rc[1] + 1)

    def _toolbar_delete_rows(self) -> None:
        if self.dataset is not None and self.table.currentIndex().isValid():
            self.delete_rows(self._selected_rows(self.table.currentIndex().row()))

    def _toolbar_delete_cols(self) -> None:
        if self.dataset is not None and self.table.currentIndex().isValid():
            self.delete_columns(self._selected_cols(self.table.currentIndex().column()))

    def _cell_menu(self, pos) -> None:
        if self.dataset is None:
            return
        index = self.table.indexAt(pos)
        # Not on a cell: rows go at the bottom, columns next to the right-most column.
        row, col = (index.row(), index.column()) if index.isValid() else \
            (len(self.dataset.df), max(0, self.dataset.df.shape[1] - 1))
        m = QMenu(self)
        m.addAction("Copy", self.copy_selection)
        m.addAction("Paste", lambda: self.paste())
        m.addAction("Clear Contents", self.clear_selection)
        m.addSeparator()
        m.addAction("Insert Row Above", lambda: self.insert_rows(row))
        m.addAction("Insert Row Below", lambda: self.insert_rows(row + 1))
        m.addAction("Insert Column Left…", lambda: self.insert_column(col))
        m.addAction("Insert Column Right…", lambda: self.insert_column(col + 1))
        if index.isValid():
            m.addAction("Delete Row(s)", lambda: self.delete_rows(self._selected_rows(row)))
            m.addAction("Delete Column(s)", lambda: self.delete_columns(self._selected_cols(col)))
        m.addSeparator()
        if index.isValid():
            self._add_function_actions(m, row, col)
        else:
            self._add_function_actions(m, None, None)
        m.exec(self.table.viewport().mapToGlobal(pos))

    def _column_menu(self, pos) -> None:
        header = self.table.horizontalHeader()
        col = header.logicalIndexAt(pos)
        if self.dataset is None or col < 0:
            return
        m = QMenu(self)
        m.addAction("Rename…", lambda: self.rename_column(col))
        m.addAction("Insert Column Left…", lambda: self.insert_column(col))
        m.addAction("Insert Column Right…", lambda: self.insert_column(col + 1))
        m.addAction("Delete Column(s)", lambda: self.delete_columns(self._selected_cols(col)))
        m.addSeparator()
        m.addAction("Add Function of This Column…", lambda: (self.table.selectColumn(col), self.add_function()))
        m.exec(header.mapToGlobal(pos))

    def _row_menu(self, pos) -> None:
        header = self.table.verticalHeader()
        row = header.logicalIndexAt(pos)
        if self.dataset is None or row < 0:
            return
        m = QMenu(self)
        m.addAction("Insert Row Above", lambda: self.insert_rows(row))
        m.addAction("Insert Row Below", lambda: self.insert_rows(row + 1))
        m.addAction("Delete Row(s)", lambda: self.delete_rows(self._selected_rows(row)))
        m.exec(header.mapToGlobal(pos))
