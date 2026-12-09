"""The Graph sheet's canvas: the chart at its real size, scaled to fit.

The chart is always laid out at its own size in inches (Format › Chart Area ›
Width/Height), the same size that Copy, Export and Add to Figure use. Only the
zoom changes with the window: the canvas keeps the chart's proportions and the
figure's dpi is set so that the chart fills it. So what is on screen is what
gets exported, text size and proportions included.
"""

from __future__ import annotations

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from PyQt6.QtGui import QPalette
from PyQt6.QtWidgets import QSizePolicy, QWidget

MARGIN_PX = 10


class ChartCanvas(FigureCanvasQTAgg):
    def __init__(self, figure, width_in: float = 6.4, height_in: float = 4.0) -> None:
        super().__init__(figure)
        self.chart_size = (width_in, height_in)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.setMinimumSize(40, 30)

    def set_chart_size(self, width_in: float, height_in: float) -> None:
        self.chart_size = (max(0.3, float(width_in)), max(0.3, float(height_in)))
        self._fit_dpi(self.width())

    def zoom(self) -> float:
        """Screen pixels per point of the chart (1.0 = 72 dpi)."""
        return self.figure._original_dpi / 72.0  # noqa: SLF001

    def _fit_dpi(self, logical_w: int) -> None:
        fig = self.figure
        if logical_w > 1:
            base = logical_w / self.chart_size[0]
            fig._original_dpi = base  # noqa: SLF001 - what the device pixel ratio multiplies
            fig._set_dpi(base * self.device_pixel_ratio, forward=False)  # noqa: SLF001
        fig.set_size_inches(*self.chart_size, forward=False)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        self._fit_dpi(event.size().width())
        super().resizeEvent(event)


class ChartFrame(QWidget):
    """Holds the canvas at the chart's proportions, centred, on a grey desk."""

    def __init__(self, canvas: ChartCanvas, parent=None) -> None:
        super().__init__(parent)
        self.canvas = canvas
        canvas.setParent(self)
        self.setBackgroundRole(QPalette.ColorRole.Mid)
        self.setAutoFillBackground(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(120, 90)

    def set_chart_size(self, width_in: float, height_in: float) -> None:
        if self.canvas.chart_size != (width_in, height_in):
            self.canvas.set_chart_size(width_in, height_in)
            self._place()

    def _place(self) -> None:
        w_in, h_in = self.canvas.chart_size
        avail_w = max(20, self.width() - 2 * MARGIN_PX)
        avail_h = max(15, self.height() - 2 * MARGIN_PX)
        scale = min(avail_w / w_in, avail_h / h_in)
        w, h = max(20, int(w_in * scale)), max(15, int(h_in * scale))
        self.canvas.setGeometry((self.width() - w) // 2, (self.height() - h) // 2, w, h)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._place()
