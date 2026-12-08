"""The Data tab: a spreadsheet-style view of the loaded table.

The model reads straight from the pandas DataFrame and Qt only asks for the
cells on screen, so large tables scroll smoothly. (Editing, new rows/columns
and "Add Function" columns come next.)
"""

from __future__ import annotations

import pandas as pd
from PyQt6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QTableView, QVBoxLayout, QWidget


def _excel_letters(i: int) -> str:
    out = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        out = chr(65 + r) + out
    return out


class DataFrameModel(QAbstractTableModel):
    def __init__(self, df: pd.DataFrame | None = None, parent=None) -> None:
        super().__init__(parent)
        self._df = df if df is not None else pd.DataFrame()

    def set_frame(self, df: pd.DataFrame | None) -> None:
        self.beginResetModel()
        self._df = df if df is not None else pd.DataFrame()
        self.endResetModel()

    def frame(self) -> pd.DataFrame:
        return self._df

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802 (Qt API)
        return 0 if parent.isValid() else len(self._df)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else self._df.shape[1]

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        value = self._df.iat[index.row(), index.column()]
        if role == Qt.ItemDataRole.DisplayRole:
            if pd.isna(value):
                return ""
            if isinstance(value, float):
                return f"{value:.6g}"
            return str(value)
        if role == Qt.ItemDataRole.TextAlignmentRole:
            numeric = pd.api.types.is_numeric_dtype(self._df.dtypes.iloc[index.column()])
            return (Qt.AlignmentFlag.AlignRight if numeric else Qt.AlignmentFlag.AlignLeft) \
                | Qt.AlignmentFlag.AlignVCenter
        if role == Qt.ItemDataRole.BackgroundRole and pd.isna(value):
            return QColor("#fdf3f3")  # make gaps easy to spot
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if orientation == Qt.Orientation.Horizontal:
            if section < self._df.shape[1]:
                return f"{_excel_letters(section)}\n{self._df.columns[section]}"
            return None
        return str(section + 1)


class DataTab(QWidget):
    """Dataset picker + table."""

    def __init__(self, registry, parent=None) -> None:
        super().__init__(parent)
        self.registry = registry
        self.combo = QComboBox()
        self.combo.setMinimumWidth(200)
        self.combo.currentTextChanged.connect(self._show)
        self.info = QLabel()
        self.info.setStyleSheet("color: #555;")
        self.model = DataFrameModel()
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setDefaultSectionSize(22)
        self.table.horizontalHeader().setDefaultSectionSize(110)

        top = QHBoxLayout()
        top.addWidget(QLabel("Dataset"))
        top.addWidget(self.combo)
        top.addWidget(self.info, 1)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.table, 1)
        self.refresh()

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

    def _show(self, key: str) -> None:
        if key in self.registry:
            df = self.registry.get(key)
            self.model.set_frame(df)
            self.info.setText(f"{len(df):,} rows × {df.shape[1]} columns")
        else:
            self.model.set_frame(None)
            self.info.setText("Open a CSV file to see its data here  (Ctrl+O)")
