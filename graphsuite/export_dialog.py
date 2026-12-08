"""The export options popup: file type, then DPI / quality, then where to save."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QLabel,
    QSpinBox,
    QWidget,
)

FORMATS = {
    "png": ("PNG image", "Sharp picture; keeps transparent (No Fill) backgrounds."),
    "jpg": ("JPEG image", "Picture for places that require JPG. No transparency; white is used instead."),
    "svg": ("SVG vector", "Scales to any size; editable in Inkscape, Illustrator, PowerPoint."),
    "pdf": ("PDF vector", "Vector PDF with embedded fonts."),
}


@dataclass
class ExportOptions:
    fmt: str = "png"
    dpi: int = 300
    quality: int = 95

    @property
    def extension(self) -> str:
        return "." + self.fmt


class ExportDialog(QDialog):
    """Pick the file type and resolution/quality before choosing where to save."""

    def __init__(self, formats: list[str], size_in: tuple[float, float] | None = None,
                 settings: QSettings | None = None, title: str = "Export", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(380)
        self.settings = settings
        self.size_in = size_in
        self.fmt = QComboBox()
        for f in formats:
            self.fmt.addItem(f"{FORMATS[f][0]} (.{f})", f)
        self.about = QLabel()
        self.about.setWordWrap(True)
        self.about.setStyleSheet("color: #555;")
        self.dpi = QSpinBox()
        self.dpi.setRange(72, 2400)
        self.dpi.setSingleStep(50)
        self.dpi.setSuffix(" dpi")
        self.quality = QSpinBox()
        self.quality.setRange(10, 100)
        self.quality.setSuffix(" %")
        self.pixels = QLabel()
        self.pixels.setStyleSheet("color: #555;")

        last = self._setting("export_format", formats[0])
        self.fmt.setCurrentIndex(max(0, self.fmt.findData(last)))
        self.dpi.setValue(int(self._setting("export_dpi", 300)))
        self.quality.setValue(int(self._setting("export_quality", 95)))

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        save = buttons.addButton("Save As…", QDialogButtonBox.ButtonRole.AcceptRole)
        save.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        form = QFormLayout(self)
        form.addRow("File type", self.fmt)
        form.addRow(self.about)
        form.addRow("Resolution", self.dpi)
        form.addRow("JPG quality", self.quality)
        form.addRow(self.pixels)
        form.addRow(buttons)
        self.fmt.currentIndexChanged.connect(self._update)
        self.dpi.valueChanged.connect(self._update)
        self._update()

    def _setting(self, key: str, default):
        return self.settings.value(key, default) if self.settings is not None else default

    def _update(self, *_a) -> None:
        f = self.fmt.currentData()
        raster = f in ("png", "jpg")
        self.about.setText(FORMATS[f][1])
        self.dpi.setEnabled(raster)
        self.quality.setEnabled(f == "jpg")
        if raster and self.size_in:
            w, h = (round(v * self.dpi.value()) for v in self.size_in)
            self.pixels.setText(f"About {w:,} × {h:,} pixels")
        else:
            self.pixels.setText("Vector: no fixed pixel size" if not raster else "")

    def options(self) -> ExportOptions:
        return ExportOptions(self.fmt.currentData(), self.dpi.value(), self.quality.value())

    def remember(self) -> None:
        if self.settings is not None:
            o = self.options()
            self.settings.setValue("export_format", o.fmt)
            self.settings.setValue("export_dpi", o.dpi)
            self.settings.setValue("export_quality", o.quality)


def ask_export(parent: QWidget, formats: list[str], start: Path, size_in=None,
               settings: QSettings | None = None, title: str = "Export") -> tuple[Path, ExportOptions] | None:
    """Options popup, then a Save dialog. Returns (path, options) or None if cancelled."""
    dlg = ExportDialog(formats, size_in, settings, title, parent)
    if not dlg.exec():
        return None
    dlg.remember()
    opts = dlg.options()
    name = FORMATS[opts.fmt][0]
    path, _ = QFileDialog.getSaveFileName(parent, title, str(start.with_suffix(opts.extension)),
                                          f"{name} (*{opts.extension})")
    if not path:
        return None
    path = Path(path)
    if path.suffix.lower() not in (opts.extension, ".jpeg" if opts.fmt == "jpg" else opts.extension):
        path = path.with_name(path.name + opts.extension)
    if settings is not None:
        settings.setValue("last_dir", str(path.resolve().parent))
    return path, opts
