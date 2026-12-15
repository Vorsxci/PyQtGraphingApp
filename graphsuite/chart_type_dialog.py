"""Excel-style "Change Chart Type" dialog with previews drawn from the user's data.

Previews are drawn from a reduced copy of the data (preview_data), one
thumbnail per event-loop pass so the dialog stays responsive, and only for
the family on show. Finished previews are kept for the next time the dialog
opens, until the data or the chart's settings change.
"""

from __future__ import annotations

from collections import OrderedDict

import pandas as pd
from PyQt6.QtCore import QSize, Qt, QTimer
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

from . import plotter, preview_data
from .chart_spec import CHART_FAMILIES, ChartSpec

THUMB = QSize(120, 80)
VARIANTS_PER_ROW = 6
PREVIEW = QSize(460, 290)

#: Previews already drawn: (data+settings fingerprint, family, variant, size) ->
#: pixmap, or the reason the chart can't be drawn. Shared by every dialog.
_CACHE: OrderedDict[tuple, QPixmap | str] = OrderedDict()
_CACHE_SIZE = 400


def _cached(key: tuple) -> QPixmap | str | None:
    if key in _CACHE:
        _CACHE.move_to_end(key)
        return _CACHE[key]
    return None


def _store(key: tuple, value: QPixmap | str) -> None:
    _CACHE[key] = value
    while len(_CACHE) > _CACHE_SIZE:
        _CACHE.popitem(last=False)


class ChangeChartTypeDialog(QDialog):
    """Pick a chart family on the left, a variant on top, see it with your data."""

    def __init__(self, df: pd.DataFrame | None, spec: ChartSpec, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Change Chart Type")
        self.df = df
        self.base = spec.copy()
        self.family = spec.chart_family
        self.variant = spec.variant
        self._key = preview_data.fingerprint(df, self.base)
        self._buttons: dict[str, QToolButton] = {}  # variant -> its button (current family)
        self._pending: list[str] = []  # variants of the current family still to draw
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._draw_next)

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
        self.note = QLabel()
        self.note.setStyleSheet("color: #7f7f7f;")

        right = QVBoxLayout()
        row_holder = QWidget()
        row_holder.setLayout(self.variant_row)
        right.addWidget(row_holder, 0, Qt.AlignmentFlag.AlignLeft)
        right.addWidget(self.variant_name)
        right.addWidget(self.preview)
        right.addWidget(self.note)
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
        """Return a pixmap, or an explanation if this data cannot be drawn so.
        Cached; drawn from a reduced copy of the data."""
        if self.df is None:
            return "Open a CSV to preview"
        key = (self._key, family, variant, size.width(), size.height())
        hit = _cached(key)
        if hit is not None:
            return hit
        result: QPixmap | str
        try:
            small = preview_data.reduce(self.df, self._spec_for(family, variant))
            spec = small.spec
            if size.width() <= THUMB.width():  # thumbnails: just the plot
                spec.elements.legend = "none"
                spec.elements.chart_title = False
            png = plotter.render_png(small.df, spec, size.width(), size.height())
            result = QPixmap()
            result.loadFromData(png, "PNG")
        except Exception as exc:  # noqa: BLE001 - show why a variant does not fit
            result = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        _store(key, result)
        return result

    def _family_selected(self, family: str) -> None:
        if not family:
            return
        while self.variant_row.count():
            w = self.variant_row.takeAt(0).widget()
            if w:
                self.variant_group.removeButton(w)
                w.deleteLater()
        self._buttons = {}
        self._pending = []
        for n, variant in enumerate(CHART_FAMILIES[family]):
            btn = QToolButton(checkable=True)
            btn.setToolTip(variant)
            btn.setIconSize(THUMB)
            btn.setFixedSize(THUMB + QSize(8, 8))
            btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            btn.clicked.connect(lambda _=False, f=family, v=variant: self._variant_selected(f, v))
            self.variant_group.addButton(btn)
            self.variant_row.addWidget(btn, n // VARIANTS_PER_ROW, n % VARIANTS_PER_ROW)
            self._buttons[variant] = btn
            cached = self._cached_thumb(family, variant)
            if cached is not None:
                self._set_thumb(btn, cached)
            else:
                btn.setText("…")
                self._pending.append(variant)
        keep = self.variant if self.variant in CHART_FAMILIES[family] else CHART_FAMILIES[family][0]
        self._buttons[keep].setChecked(True)
        self._variant_selected(family, keep)
        if self._pending:
            self._timer.start()

    def _cached_thumb(self, family: str, variant: str) -> QPixmap | str | None:
        if self.df is None:
            return "n/a"
        return _cached((self._key, family, variant, THUMB.width(), THUMB.height()))

    @staticmethod
    def _set_thumb(btn: QToolButton, thumb: QPixmap | str) -> None:
        if isinstance(thumb, QPixmap):
            btn.setText("")
            btn.setIcon(QIcon(thumb))
        else:
            btn.setIcon(QIcon())
            btn.setText("n/a")

    def _draw_next(self) -> None:
        """Draw one preview, then come back for the next after Qt has handled
        clicks and painting: the big preview first, then the thumbnails."""
        if self._preview_due:
            self._preview_due = False
            self._show_preview()
        elif self._pending:
            variant = self._pending.pop(0)
            btn = self._buttons.get(variant)
            if btn is not None:
                self._set_thumb(btn, self._render(self.family, variant, THUMB))
        if self._preview_due or self._pending:
            self._timer.start()

    _preview_due = False

    def finish_drawing(self) -> None:
        """Draw every preview still waiting, now (tests, scripted use)."""
        self._timer.stop()
        while self._preview_due or self._pending:
            self._draw_next()
            self._timer.stop()

    def _variant_selected(self, family: str, variant: str) -> None:
        self.family, self.variant = family, variant
        self.variant_name.setText(variant)
        if self.df is None or _cached((self._key, family, variant,
                                       PREVIEW.width(), PREVIEW.height())) is not None:
            self._show_preview()
            return
        self.preview.setPixmap(QPixmap())
        self.preview.setText("Drawing preview…")
        self.note.clear()
        self._preview_due = True
        self._timer.start()

    def _show_preview(self) -> None:
        family, variant = self.family, self.variant
        result = self._render(family, variant, PREVIEW)
        if isinstance(result, QPixmap):
            self.preview.setPixmap(result)
        else:
            self.preview.setPixmap(QPixmap())
            self.preview.setText(f"Not available for this data:\n{result}")
        note = ""
        if self.df is not None and isinstance(result, QPixmap):
            try:
                note = preview_data.reduce(self.df, self._spec_for(family, variant)).note
            except Exception:  # noqa: BLE001 - the note is only a hint
                note = ""
        self.note.setText(note)

    def selection(self) -> tuple[str, str]:
        return self.family, self.variant
