"""Excel-style "Change Chart Type" dialog with previews drawn from the user's data."""

from __future__ import annotations

import pandas as pd
from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QIcon, QPixmap
from PyQt6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import plotter
from .chart_spec import CHART_FAMILIES, ChartSpec

THUMB = QSize(120, 80)
VARIANTS_PER_ROW = 6
PREVIEW = QSize(460, 290)


class ChangeChartTypeDialog(QDialog):
    """Pick a chart family on the left, a variant on top, see it with your data."""

    def __init__(self, df: pd.DataFrame | None, spec: ChartSpec, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Change Chart Type")
        self.df = df
        self.base = spec.copy()
        self.family = spec.chart_family
        self.variant = spec.variant
        self._thumb_cache: dict[str, QPixmap | str] = {}

        self.family_list = QListWidget()
        self.family_list.addItems(CHART_FAMILIES)
        self.family_list.setFixedWidth(150)
        self.family_list.currentTextChanged.connect(self._family_selected)

        self.variant_row = QGridLayout()  # wraps after VARIANTS_PER_ROW thumbnails
        self.variant_row.setSpacing(4)
        self.variant_group = QButtonGroup(self)
        self.variant_group.setExclusive(True)
        self.variant_name = QLabel()
        self.variant_name.setStyleSheet("font-size: 14px; font-weight: bold;")
        self.preview = QLabel()
        self.preview.setFixedSize(PREVIEW)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setStyleSheet("border: 3px solid #7f7f7f; background: white;")
        self.preview.setWordWrap(True)

        right = QVBoxLayout()
        row_holder = QWidget()
        row_holder.setLayout(self.variant_row)
        right.addWidget(row_holder, 0, Qt.AlignmentFlag.AlignLeft)
        right.addWidget(self.variant_name)
        right.addWidget(self.preview)
        right.addStretch(1)

        body = QHBoxLayout()
        body.addWidget(self.family_list)
        body.addLayout(right, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.addLayout(body, 1)
        lay.addWidget(buttons)

        items = self.family_list.findItems(self.family, Qt.MatchFlag.MatchExactly)
        self.family_list.setCurrentItem(items[0] if items else self.family_list.item(0))

    # ------------------------------------------------------------------

    def _spec_for(self, family: str, variant: str) -> ChartSpec:
        s = self.base.copy()
        s.chart_family, s.variant = family, variant
        return s

    def _render(self, family: str, variant: str, size: QSize) -> QPixmap | str:
        """Return a pixmap, or an explanation if this data cannot be drawn so."""
        if self.df is None:
            return "Open a CSV to preview"
        try:
            png = plotter.render_png(self.df, self._spec_for(family, variant),
                                     size.width(), size.height())
        except Exception as exc:  # noqa: BLE001 - show why a variant does not fit
            return str(exc).splitlines()[0]
        pm = QPixmap()
        pm.loadFromData(png, "PNG")
        return pm

    def _family_selected(self, family: str) -> None:
        if not family:
            return
        while self.variant_row.count():
            w = self.variant_row.takeAt(0).widget()
            if w:
                self.variant_group.removeButton(w)
                w.deleteLater()
        for n, variant in enumerate(CHART_FAMILIES[family]):
            btn = QToolButton(checkable=True)
            btn.setToolTip(variant)
            btn.setIconSize(THUMB)
            btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            key = f"{family}|{variant}"
            if key not in self._thumb_cache:
                self._thumb_cache[key] = self._render(family, variant, THUMB)
            thumb = self._thumb_cache[key]
            if isinstance(thumb, QPixmap):
                btn.setIcon(QIcon(thumb))
            else:
                btn.setText("n/a")
                btn.setFixedSize(THUMB + QSize(8, 8))
            btn.clicked.connect(lambda _=False, f=family, v=variant: self._variant_selected(f, v))
            self.variant_group.addButton(btn)
            self.variant_row.addWidget(btn, n // VARIANTS_PER_ROW, n % VARIANTS_PER_ROW)
        keep = self.variant if self.variant in CHART_FAMILIES[family] else CHART_FAMILIES[family][0]
        idx = CHART_FAMILIES[family].index(keep)
        self.variant_group.buttons()[idx].setChecked(True)
        self._variant_selected(family, keep)

    def _variant_selected(self, family: str, variant: str) -> None:
        self.family, self.variant = family, variant
        self.variant_name.setText(variant)
        result = self._render(family, variant, PREVIEW)
        if isinstance(result, QPixmap):
            self.preview.setPixmap(result)
        else:
            self.preview.setPixmap(QPixmap())
            self.preview.setText(f"Not available for this data:\n{result}")

    def selection(self) -> tuple[str, str]:
        return self.family, self.variant
