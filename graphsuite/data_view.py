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
from PyQt6.QtCore import QAbstractTableModel, QModelIndex, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QGuiApplication, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from .data_functions import FUNCTIONS, ColumnFunction, apply_functions, default_name, rename_in_functions

FUNCTION_BG = QColor("#eef3fb")
MISSING_BG = QColor("#fdf3f3")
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
        self._functions: set[str] = set()
        self.editor = None  # callable(row, col, text) -> bool, set by DataTab

    def set_frame(self, df: pd.DataFrame | None, functions: set[str] | None = None) -> None:
        self.beginResetModel()
        self._df = df if df is not None else pd.DataFrame()
        self._functions = set(functions or ())
        self.endResetModel()

    def refresh_values(self) -> None:
        """Cells changed but the shape didn't: repaint without losing the selection."""
        if self.rowCount() and self.columnCount():
            self.dataChanged.emit(self.index(0, 0),
                                  self.index(self.rowCount() - 1, self.columnCount() - 1))

    def frame(self) -> pd.DataFrame:
        return self._df

    def is_function(self, col: int) -> bool:
        return 0 <= col < self._df.shape[1] and str(self._df.columns[col]) in self._functions

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802 (Qt API)
        return 0 if parent.isValid() else len(self._df)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else self._df.shape[1]

    def flags(self, index):
        f = super().flags(index)
        if index.isValid() and not self.is_function(index.column()) and self.editor:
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
        if role == Qt.ItemDataRole.BackgroundRole:
            if self.is_function(index.column()):
                return FUNCTION_BG
            if pd.isna(value):
                return MISSING_BG  # make gaps easy to spot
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
            mark = "  ƒ" if name in self._functions else ""
            return f"{_excel_letters(section)}{mark}\n{name}"
        return str(section + 1)


class FunctionDialog(QDialog):
    """Pick a function and the columns it summarises (row by row)."""

    def __init__(self, columns: list[str], existing: list[str], preset: ColumnFunction | None = None,
                 selected: list[str] | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Edit Function" if preset else "Add Function")
        self._existing = [c for c in existing if not preset or c != preset.name]
        self._name_edited = bool(preset)
        self.func = QComboBox()
        self.func.addItems(list(FUNCTIONS))
        self.cols = QListWidget()
        self.cols.setMinimumHeight(160)
        picked = set(preset.columns if preset else (selected or []))
        for c in columns:
            if preset and c == preset.name:
                continue
            item = QListWidgetItem(c)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if c in picked else Qt.CheckState.Unchecked)
            self.cols.addItem(item)
        self.name = QLineEdit()
        self.name.textEdited.connect(lambda _t: setattr(self, "_name_edited", True))
        self.with_sd = QCheckBox("Also add its standard deviation (linked as error bars)")
        self.with_sd.setChecked(not preset)
        self.with_sd.setVisible(not preset)
        self.msg = QLabel()
        self.msg.setStyleSheet("color: #b00;")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        self.ok = buttons.button(QDialogButtonBox.StandardButton.Ok)

        form = QFormLayout(self)
        form.addRow("Function", self.func)
        form.addRow("Of columns", self.cols)
        hint = QLabel("Worked out row by row, and kept up to date when the data changes.")
        hint.setStyleSheet("color: #666;")
        form.addRow(hint)
        form.addRow("New column name", self.name)
        form.addRow(self.with_sd)
        form.addRow(self.msg)
        form.addRow(buttons)

        if preset:
            self.func.setCurrentText(preset.func)
            self.name.setText(preset.name)
        self.func.currentTextChanged.connect(self._update)
        self.cols.itemChanged.connect(self._update)
        self._update()

    def picked(self) -> list[str]:
        return [self.cols.item(i).text() for i in range(self.cols.count())
                if self.cols.item(i).checkState() == Qt.CheckState.Checked]

    def _update(self, *_a) -> None:
        func = self.func.currentText()
        if not self._name_edited:
            self.name.setText(default_name(func, self.picked(), self._existing))
        self.with_sd.setEnabled(func in ("Average", "Median"))
        self.ok.setEnabled(bool(self.picked()))

    def wants_sd(self) -> bool:
        return not self.with_sd.isHidden() and self.with_sd.isEnabled() and self.with_sd.isChecked()

    def _accept(self) -> None:
        name = self.name.text().strip()
        if not name:
            self.msg.setText("Give the column a name.")
        elif name in self._existing:
            self.msg.setText(f'There is already a column called "{name}".')
        elif self.wants_sd() and f"{name} stdev" in self._existing:
            self.msg.setText(f'There is already a column called "{name} stdev".')
        else:
            self.accept()

    def results(self) -> list[ColumnFunction]:
        name = self.name.text().strip()
        out = [ColumnFunction(name, self.func.currentText(), self.picked())]
        if self.wants_sd():
            out.append(ColumnFunction(f"{name} stdev", "Standard deviation", self.picked()))
        return out


class DataTab(QWidget):
    """Dataset picker + editable table."""

    dataEdited = pyqtSignal(str)  # dataset key whose values or columns changed
    datasetAdded = pyqtSignal(str)
    columnRenamed = pyqtSignal(str, str, str)  # key, old, new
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
        new_btn = QPushButton("New Table")
        new_btn.setToolTip("Start an empty table to type or paste data into")
        new_btn.clicked.connect(lambda: self.new_table())
        fn_btn = QPushButton("Add Function…")
        fn_btn.setToolTip("Add a live column: Average, Stdev, SEM, Min, Max, Count… of other columns")
        fn_btn.clicked.connect(lambda: self.add_function())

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
        top.addWidget(new_btn)
        top.addWidget(fn_btn)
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
            self.model.set_frame(ds.df, {f.name for f in ds.functions})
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
            text += f"  ·  {n} function column{'s' if n > 1 else ''} (ƒ)"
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
            self.model.set_frame(ds.df, {f.name for f in ds.functions})
        else:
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

    def edit_cell(self, row: int, col: int, text: str) -> bool:
        ds = self.dataset
        if ds is None or self.model.is_function(col):
            return False
        before = ds.df.copy()
        if not set_cell(ds.df, row, col, text):
            self.status.emit(f'"{text}" is not a number; column "{ds.df.columns[col]}" holds numbers')
            return False
        if ds.df.equals(before) and (before.dtypes == ds.df.dtypes).all():
            return True
        self._push_undo(self.key, before, ds.functions)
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
        funcs = {f.name for f in ds.functions}
        skipped = 0
        for i, line in enumerate(grid):
            for j, cell in enumerate(line):
                if str(df.columns[c0 + j]) in funcs:
                    skipped += 1
                    continue
                set_cell(df, r0 + i, c0 + j, cell, lenient=True)
        self._changed(structural=True)
        self.table.setCurrentIndex(self.model.index(r0, c0))
        if skipped:
            self.status.emit("Function columns (ƒ) are worked out for you; pasted values there were skipped")

    def clear_selection(self) -> None:
        cells = [(r, c) for r, c in self._selected_cells() if not self.model.is_function(c)]
        if not cells or self.dataset is None:
            return
        self._snapshot()
        for r, c in cells:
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
        self._changed(structural=True)

    def delete_rows(self, rows: list[int]) -> None:
        ds = self.dataset
        if ds is None or not rows:
            return
        self._snapshot()
        ds.df = ds.df.drop(index=ds.df.index[sorted(set(rows))]).reset_index(drop=True)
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

    def add_function(self, at: int | None = None, functions: list[ColumnFunction] | None = None) -> None:
        """Add function column(s) after column ``at`` (default: the end)."""
        ds = self.dataset
        if ds is None:
            return
        if functions is None:
            cols = self.numeric_columns()
            selected = {str(ds.df.columns[c]) for _, c in self._selected_cells()}
            dlg = FunctionDialog(cols, list(map(str, ds.df.columns)),
                                 selected=[c for c in cols if c in selected], parent=self)
            if not dlg.exec():
                return
            functions = dlg.results()
        self._snapshot()
        pos = ds.df.shape[1] if at is None else at + 1
        for f in functions:
            ds.df.insert(min(pos, ds.df.shape[1]), f.name, pd.Series(float("nan"), index=ds.df.index))
            ds.functions.append(f)
            pos += 1
        self._changed(structural=True)
        self.status.emit("Added " + ", ".join(f'"{f.name}" = {f.describe()}' for f in functions))

    def function_for(self, col: int) -> ColumnFunction | None:
        ds = self.dataset
        if ds is None or not self.model.is_function(col):
            return None
        name = str(ds.df.columns[col])
        return next((f for f in ds.functions if f.name == name), None)

    def edit_function(self, col: int, new: ColumnFunction | None = None) -> None:
        ds = self.dataset
        f = self.function_for(col)
        if f is None:
            return
        if new is None:
            dlg = FunctionDialog(self.numeric_columns(exclude=f.name), list(map(str, ds.df.columns)),
                                 preset=f, parent=self)
            if not dlg.exec():
                return
            new = dlg.results()[0]
        old_name = f.name
        self._snapshot()
        f.func, f.columns = new.func, list(new.columns)
        if new.name != old_name:
            ds.df = ds.df.rename(columns={old_name: new.name})
            rename_in_functions(ds.functions, old_name, new.name)
            self.columnRenamed.emit(self.key, old_name, new.name)
        self._changed(structural=True)

    def convert_to_values(self, col: int) -> None:
        """Freeze a function column: keep its numbers, drop the recipe."""
        ds = self.dataset
        f = self.function_for(col)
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

    # ------------------------------------------------------------------
    # Menus
    # ------------------------------------------------------------------

    def _selected_rows(self, fallback: int) -> list[int]:
        rows = sorted({r for r, _ in self._selected_cells()})
        return rows if fallback in rows else [fallback]

    def _selected_cols(self, fallback: int) -> list[int]:
        cols = sorted({c for _, c in self._selected_cells()})
        return cols if fallback in cols else [fallback]

    def _add_function_actions(self, m: QMenu, col: int) -> None:
        m.addAction("Add Function…", lambda: self.add_function(at=col))
        f = self.function_for(col)
        if f is not None:
            info = m.addAction(f"ƒ  {f.describe()}")
            info.setEnabled(False)
            m.addAction("Edit Function…", lambda: self.edit_function(col))
            m.addAction("Convert to Values", lambda: self.convert_to_values(col))

    def _cell_menu(self, pos) -> None:
        if self.dataset is None:
            return
        index = self.table.indexAt(pos)
        row, col = (index.row(), index.column()) if index.isValid() else (len(self.dataset.df), 0)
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
        self._add_function_actions(m, col if index.isValid() else self.dataset.df.shape[1] - 1)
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
        self._add_function_actions(m, col)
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
