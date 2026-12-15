"""Import dialog for CSV files that carry instrument info around the table.

Shows the raw file with the detected table highlighted, lets the user pick
another detected table or set the header / first data line by hand, and
previews the columns that will be loaded.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QBrush, QColor, QFont, QGuiApplication, QPalette
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QSpinBox,
    QSplitter,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .data_view import DataFrameModel
from .excel_reader import data_sheets, is_excel_path, read_workbook
from .table_finder import (
    TableRegion,
    extend_region,
    find_tables,
    guess_delimiter,
    read_lines,
    read_region,
    split_lines,
)

MAX_RAW_LINES = 3000
MAX_RAW_COLS = 60
PREVIEW_ROWS = 200

_HEADER_TINT = QColor("#e0a030")
_DATA_TINT = QColor("#3a9a5a")


def _tint(color: QColor, amount: float) -> QColor:
    base = QGuiApplication.palette().color(QPalette.ColorRole.Base)
    return QColor(round(base.red() * (1 - amount) + color.red() * amount),
                  round(base.green() * (1 - amount) + color.green() * amount),
                  round(base.blue() * (1 - amount) + color.blue() * amount))


class ImportDialog(QDialog):
    """Pick the table to load from ``path``. :meth:`region` is the choice.

    For an Excel workbook a Sheet box comes first (:meth:`sheet` is the
    choice); the sheet is then shown like a CSV file, one row per line.
    """

    def __init__(self, path: str | Path, parent: QWidget | None = None,
                 sheet: str | None = None) -> None:
        super().__init__(parent)
        self.path = Path(path)
        self.setWindowTitle(f"Import {self.path.name}")
        self.resize(980, 680)
        self.book: dict[str, list[str]] | None = None
        self.sheets: list[str] = []
        if is_excel_path(self.path):
            self.book = read_workbook(self.path)
            self.sheets = data_sheets(self.book) or list(self.book)
            if not self.sheets:
                raise ValueError(f"{self.path.name} has no sheets.")
            if sheet not in self.sheets:
                sheet = self.sheets[0]
            self.lines = self.book[sheet]
        else:
            self.lines = read_lines(self.path)
        self.sep = guess_delimiter(self.lines)
        self.tables = find_tables(self.lines, self.sep)
        self._region: TableRegion | None = None
        self._df: pd.DataFrame | None = None
        self._syncing = False

        lay = QVBoxLayout(self)
        self.intro = QLabel()
        self.intro.setWordWrap(True)
        lay.addWidget(self.intro)

        form = QFormLayout()
        self.sheet_combo = QComboBox()
        if self.book is not None:
            self.sheet_combo.addItems(self.sheets)
            self.sheet_combo.setCurrentText(sheet)
            form.addRow("Sheet:", self.sheet_combo)
        self.table_combo = QComboBox()
        form.addRow("Table:", self.table_combo)

        lines_row = QHBoxLayout()
        self.header_check = QCheckBox("Header on line")
        self.header_check.setChecked(True)
        self.header_spin = QSpinBox()
        self.header_spin.setRange(1, max(1, len(self.lines)))
        self.first_spin = QSpinBox()
        self.first_spin.setRange(1, max(1, len(self.lines)))
        lines_row.addWidget(self.header_check)
        lines_row.addWidget(self.header_spin)
        lines_row.addSpacing(16)
        lines_row.addWidget(QLabel("Data starts on line"))
        lines_row.addWidget(self.first_spin)
        lines_row.addStretch(1)
        form.addRow("", lines_row)
        tip = QLabel("Tip: click a line in the file to use it as the header row.")
        tip.setEnabled(False)
        form.addRow("", tip)
        lay.addLayout(form)

        split = QSplitter(Qt.Orientation.Vertical)
        self.raw = QTableWidget()
        self.raw.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.raw.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.raw.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.raw.verticalHeader().setDefaultSectionSize(22)
        self._fill_raw()
        raw_box = QWidget()
        raw_lay = QVBoxLayout(raw_box)
        raw_lay.setContentsMargins(0, 0, 0, 0)
        raw_lay.addWidget(QLabel("<b>File</b> (header line in orange, data lines in green)"))
        raw_lay.addWidget(self.raw)
        split.addWidget(raw_box)

        prev_box = QWidget()
        prev_lay = QVBoxLayout(prev_box)
        prev_lay.setContentsMargins(0, 0, 0, 0)
        self.preview_label = QLabel()
        prev_lay.addWidget(self.preview_label)
        self.preview = QTableView()
        self.preview_model = DataFrameModel()
        self.preview.setModel(self.preview_model)
        prev_lay.addWidget(self.preview)
        split.addWidget(prev_box)
        split.setSizes([380, 260])
        lay.addWidget(split, 1)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                        | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Import")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)

        self._fill_tables()
        self.table_combo.currentIndexChanged.connect(self._table_picked)
        self.sheet_combo.currentTextChanged.connect(self._sheet_picked)
        self.header_check.toggled.connect(self._lines_changed)
        self.header_spin.valueChanged.connect(self._header_changed)
        self.first_spin.valueChanged.connect(self._lines_changed)
        self.raw.cellClicked.connect(self._raw_clicked)
        self._table_picked(0)

    # -- sheets and tables -----------------------------------------------------

    def _fill_tables(self) -> None:
        n = len(self.tables)
        if self.book is not None:
            found = (f"PubliGraph found {n} table{'s' if n != 1 else ''} on this sheet; only the "
                     "highlighted rows will be loaded." if n else
                     "No table was found automatically: set the rows below.")
            self.intro.setText("Pick the sheet to load. " + found
                               + " The workbook itself is never changed.")
        else:
            self.intro.setText(
                "This file has extra information (instrument, date, settings…) around the "
                "data. " + (f"PubliGraph found {n} table{'s' if n != 1 else ''} in it; only the "
                            "highlighted lines will be loaded." if n else
                            "No table was found automatically: set the lines below."))
        self.table_combo.blockSignals(True)
        self.table_combo.clear()
        for i, t in enumerate(self.tables):
            self.table_combo.addItem(f"Table {i + 1}: {t.describe()}")
        self.table_combo.addItem("Custom (set the lines below)")
        self.table_combo.blockSignals(False)
        self._syncing = True
        top = max(1, len(self.lines))
        self.header_spin.setRange(1, top)
        self.first_spin.setRange(1, top)
        self._syncing = False

    def _sheet_picked(self, name: str) -> None:
        if self.book is None or name not in self.book:
            return
        self.lines = self.book[name]
        self.sep = guess_delimiter(self.lines)
        self.tables = find_tables(self.lines, self.sep)
        self._fill_tables()
        self._fill_raw()
        self._table_picked(0)

    def sheet(self) -> str | None:
        """The chosen sheet of a workbook (None for a text file)."""
        return self.sheet_combo.currentText() if self.book is not None else None

    # -- raw view -------------------------------------------------------------

    def _fill_raw(self) -> None:
        self.raw.clearContents()
        rows = split_lines(self.lines[:MAX_RAW_LINES], self.sep)
        n_cols = min(MAX_RAW_COLS, max((len(r) for r in rows), default=1))
        self.raw.setRowCount(len(rows))
        self.raw.setColumnCount(max(1, n_cols))
        self.raw.setHorizontalHeaderLabels([chr(65 + i) if i < 26 else str(i + 1)
                                            for i in range(max(1, n_cols))])
        for r, cells in enumerate(rows):
            for c, text in enumerate(cells[:n_cols]):
                if text:
                    self.raw.setItem(r, c, QTableWidgetItem(text))
        self.raw.resizeColumnsToContents()
        for c in range(self.raw.columnCount()):
            self.raw.setColumnWidth(c, min(self.raw.columnWidth(c), 220))

    def _paint_raw(self) -> None:
        reg = self._region
        header_bg = QBrush(_tint(_HEADER_TINT, 0.35))
        data_bg = QBrush(_tint(_DATA_TINT, 0.18))
        bold = QFont()
        bold.setBold(True)
        plain = QFont()
        self.raw.setUpdatesEnabled(False)
        for r in range(self.raw.rowCount()):
            bg = QBrush()
            font = plain
            if reg is not None:
                if r == reg.header_row:
                    bg, font = header_bg, bold
                elif reg.first_row <= r <= reg.last_row:
                    bg = data_bg
            for c in range(self.raw.columnCount()):
                item = self.raw.item(r, c)
                if item is None:
                    item = QTableWidgetItem("")
                    self.raw.setItem(r, c, item)
                item.setBackground(bg)
                item.setFont(font)
        self.raw.setUpdatesEnabled(True)

    # -- choosing -------------------------------------------------------------

    def _table_picked(self, index: int) -> None:
        if index < len(self.tables):
            t = self.tables[index]
            self._syncing = True
            self.header_check.setChecked(t.header_row is not None)
            if t.header_row is not None:
                self.header_spin.setValue(t.header_row + 1)
            self.first_spin.setValue(t.first_row + 1)
            self._syncing = False
            self._set_region(t)
            top = t.header_row if t.header_row is not None else t.first_row
            QTimer.singleShot(0, lambda top=top: self._scroll_to(top))
        else:
            self._lines_changed()

    def _scroll_to(self, row: int) -> None:
        item = self.raw.item(min(max(row - 2, 0), self.raw.rowCount() - 1), 0)
        if item is not None:
            self.raw.scrollToItem(item, QTableWidget.ScrollHint.PositionAtTop)

    def _header_changed(self, value: int) -> None:
        if self._syncing:
            return
        self._syncing = True
        self.first_spin.setValue(min(value + 1, self.first_spin.maximum()))
        self._syncing = False
        self._lines_changed()

    def _raw_clicked(self, row: int, _col: int) -> None:
        self._syncing = True
        self.header_check.setChecked(True)
        self.header_spin.setValue(row + 1)
        self.first_spin.setValue(min(row + 2, self.first_spin.maximum()))
        self._syncing = False
        self._lines_changed()

    def _lines_changed(self, *_args) -> None:
        if self._syncing:
            return
        self.header_spin.setEnabled(self.header_check.isChecked())
        header = self.header_spin.value() - 1 if self.header_check.isChecked() else None
        first = self.first_spin.value() - 1
        if header is not None and first <= header:
            self._set_region(None, "The data must start below the header line.")
            return
        try:
            region = extend_region(self.lines, header, first, self.sep)
        except ValueError as exc:
            self._set_region(None, str(exc))
            return
        match = next((i for i, t in enumerate(self.tables)
                      if (t.header_row, t.first_row) == (region.header_row, region.first_row)), None)
        self.table_combo.blockSignals(True)
        self.table_combo.setCurrentIndex(match if match is not None else len(self.tables))
        self.table_combo.blockSignals(False)
        if match is not None:
            region = self.tables[match]
        self._set_region(region)

    def _set_region(self, region: TableRegion | None, problem: str = "") -> None:
        self._region = region
        self._df = None
        if region is not None:
            try:
                self._df = read_region(self.lines, region)
            except Exception as exc:  # noqa: BLE001 - shown in the dialog
                problem = f"Can't read those lines: {exc}"
                self._region = None
        ok = self._df is not None and not self._df.empty
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(ok)
        if ok:
            df = self._df
            self.preview_label.setText(
                f"<b>Will load</b> {len(df):,} rows × {df.shape[1]} columns"
                + (" (first rows shown)" if len(df) > PREVIEW_ROWS else ""))
            self.preview_model.set_frame(df.head(PREVIEW_ROWS))
        else:
            self.preview_label.setText(f"<b>Nothing to load.</b> {problem}")
            self.preview_model.set_frame(None)
        self.preview.resizeColumnsToContents()
        self._paint_raw()

    # -- result ---------------------------------------------------------------

    def region(self) -> TableRegion | None:
        return self._region


def ask_import(path: str | Path, parent: QWidget | None = None) -> TableRegion | None:
    """Show the dialog; the chosen region, or None if the user cancelled."""
    dlg = ImportDialog(path, parent)
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return None
    return dlg.region()


def ask_import_sheet(path: str | Path, parent: QWidget | None = None
                     ) -> tuple[str, TableRegion | None] | None:
    """Show the dialog for a workbook: (sheet, region), or None if cancelled."""
    dlg = ImportDialog(path, parent)
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return None
    return dlg.sheet(), dlg.region()
