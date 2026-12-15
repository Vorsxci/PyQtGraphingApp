"""Excel-style "Format …" side pane.

Pick (or click on the chart) an element — Chart Area, Plot Area, Chart Title,
an axis, the Legend or a data series — and the pane shows collapsible
sections of options for it. Every control writes straight into the
:class:`ChartSpec` and emits :attr:`FormatPane.changed`.
"""

from __future__ import annotations

from typing import Any, Callable

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from . import plotter
from .chart_spec import (
    CAP_STYLES,
    DASH_STYLES,
    DATA_LABEL_POSITIONS,
    ERROR_BAR_KINDS,
    ERROR_DIRECTIONS,
    ERROR_ENDS,
    ERROR_STYLES,
    JOIN_STYLES,
    LEGEND_POSITIONS,
    MARKER_SHAPES,
    TRENDLINE_KINDS,
    ChartSpec,
)
from .data_loader import guess_error_column
from .transforms import SMOOTH_METHODS
from .widgets import CollapsibleSection, ColorButton

FONTS = ["sans-serif", "serif", "Arial", "Helvetica", "Calibri", "Times New Roman",
         "DejaVu Sans", "Liberation Sans"]

FIXED_TARGETS = [
    ("chart_area", "Chart Area"),
    ("plot_area", "Plot Area"),
    ("title", "Chart Title"),
    ("x_axis", "Horizontal (X) Axis"),
    ("axis_title_x", "Horizontal Axis Title"),
    ("y_axis", "Vertical (Y) Axis"),
    ("axis_title_y", "Vertical Axis Title"),
    ("legend", "Legend"),
]

# Click targets that map onto a pane target (+ the section to open).
_ALIASES: dict[str, tuple[str, str]] = {}


def _float_or_none(text: str) -> float | None:
    try:
        return float(text.replace(",", "."))
    except ValueError:
        return None


class FormatPane(QWidget):
    changed = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.spec: ChartSpec | None = None
        self.series_names: list[str] = []
        self.columns: list[str] = []
        self._building = False
        self._open_section: str | None = None
        self.extra_targets: list[str] = []  # more elements selected with Ctrl+click
        self._only_section: str | None = None
        self._shared = None
        self._shared_widgets: set[int] = set()
        self._last_key = None
        self._selecting = False
        self.was_multi = False

        self.title = QLabel("Format")
        self.title.setStyleSheet("font-size: 15px; font-weight: bold;")
        self.target_combo = QComboBox()
        self.target_combo.currentIndexChanged.connect(self._target_changed)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)

        lay = QVBoxLayout(self)
        lay.addWidget(self.title)
        lay.addWidget(self.target_combo)
        lay.addWidget(self.scroll, 1)
        self.setMinimumWidth(270)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_context(self, spec: ChartSpec, series_names: list[str], columns: list[str]) -> None:
        """Point the pane at ``spec``; keep the current target when possible."""
        current = self.current_target()
        self.spec = spec
        self.series_names = list(series_names)
        self.columns = list(columns)
        self._building = True
        self.target_combo.clear()
        for key, label in FIXED_TARGETS:
            self.target_combo.addItem(label, key)
        if plotter.secondary_series(spec, self.series_names):
            self.target_combo.addItem("Secondary Vertical (Y2) Axis", "y2_axis")
            self.target_combo.addItem("Secondary Vertical Axis Title", "axis_title_y2")
        for name in self.series_names:
            self.target_combo.addItem(f'Series "{name}"', f"series:{name}")
        for i, a in enumerate(spec.annotations):
            if a.kind == "text":
                label = f'Text "{a.text.splitlines()[0][:20] if a.text else ""}"'
            elif a.kind == "point":
                label = f"Point label ({a.series})"
            else:
                label = f"Pen stroke {i + 1}"
            self.target_combo.addItem(label, f"annotation:{i}")
        self._building = False
        self.select(current or "chart_area", rebuild_always=True)

    def current_target(self) -> str | None:
        return self.target_combo.currentData()

    @staticmethod
    def _resolve(target: str) -> tuple[str, str | None]:
        """Pane target and section to open for a clicked element."""
        if target in _ALIASES:
            return _ALIASES[target]
        if target.startswith("errorbars:"):
            return "series:" + target.split(":", 1)[1], "Error Bars"
        if target.startswith("trendline:"):
            return "series:" + target.split(":", 1)[1], "Trendline"
        if target.startswith("annotation:") and target.endswith(":ring"):
            return target.rsplit(":", 1)[0], "Circle"
        return target, None

    def select_many(self, targets: list[str]) -> None:
        """Show only the options that all of ``targets`` have (Ctrl+click); a
        change applies to every one of them."""
        targets = list(dict.fromkeys(targets))
        resolved = [self._resolve(t) for t in targets]
        self.extra_targets = [t for t, _ in resolved[1:]]
        sections = {sec for _, sec in resolved}
        # e.g. only circles or only error bars: just that section, like one of them
        self._only_section = sections.pop() if len(sections) == 1 and None not in sections else None
        self.select(targets[0], rebuild_always=True)

    def select(self, target: str, rebuild_always: bool = False) -> None:
        """Show the options of ``target`` (a gid from :func:`plotter.hit_test`)."""
        target, section = self._resolve(target)
        idx = self.target_combo.findData(target)
        if idx < 0:
            idx = 0
        self._open_section = section
        if idx != self.target_combo.currentIndex():
            self._selecting = True
            try:
                self.target_combo.setCurrentIndex(idx)  # triggers rebuild
            finally:
                self._selecting = False
        elif rebuild_always or section:
            self._rebuild()

    # ------------------------------------------------------------------
    # Building
    # ------------------------------------------------------------------

    def _target_changed(self, _index: int) -> None:
        if not self._selecting and not self._building:  # picked in the drop-down: just that one
            self.extra_targets, self._only_section = [], None
        if not self._building:
            self._rebuild()

    def _rebuild(self) -> None:
        target = self.current_target()
        holder = QWidget()
        self._lay = QVBoxLayout(holder)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._sections: dict[str, CollapsibleSection] = {}
        others = [t for t in self.extra_targets if t != target] if target else []
        self._shared = None
        self._shared_widgets = set()
        self.was_multi = bool(others)
        if others and self.spec is not None:
            self._shared = self._collect_others(others)
            self._fan_rows = []
            self._shared_widgets = set()
        if self.spec is None or target is None:
            self._lay.addWidget(QLabel("Open a CSV file to format its chart."))
        else:
            self._build_for(target)
        if self._shared is not None:
            self._hide_unshared(len(others) + 1)
            self._shared = None
            if self._only_section in self._sections:
                for name, sec in self._sections.items():
                    sec.setVisible(name == self._only_section and not sec.isHidden())
                self._sections[self._only_section].set_expanded(True)
        self._lay.addStretch(1)
        if self._open_section and self._open_section in self._sections:
            for name, sec in self._sections.items():
                sec.set_expanded(name == self._open_section or name == "Series Options")
        self._open_section = None
        old = self.scroll.takeWidget()
        if old is not None:
            old.deleteLater()
        self.scroll.setWidget(holder)

    # -- several elements at once (Ctrl+click) ------------------------------------

    def _collect_others(self, others: list[str]) -> list[dict]:
        """Build each other selected element's controls off screen, keeping only
        their setters by (section, label): the rows they share with the first
        element get those setters, so one change applies to all of them."""
        title = self.title.text()
        lay, sections = self._lay, self._sections
        found = []
        for t in others:
            t, _ = self._resolve(t)
            junk = QWidget()
            self._lay = QVBoxLayout(junk)
            self._sections = {}
            self._shared = {}
            self._fan_rows = None
            try:
                self._build_for(t)
            finally:
                found.append(self._shared)
                junk.deleteLater()
        self.title.setText(title)
        self._lay, self._sections = lay, sections
        return found

    def _fan(self, sec, label: str, set_: Callable[[Any], Any]) -> Callable[[Any], Any]:
        """Setter of a control; with several elements selected, it sets them all."""
        shared = getattr(self, "_shared", None)
        if shared is None:
            return set_
        title = sec.toggle.text()
        if isinstance(shared, dict):  # collecting another element's setters
            n = sum(1 for k in shared if k[:2] == (title, label))
            shared[(title, label, n)] = set_
            return set_
        n = sum(1 for k, _w in self._fan_rows if k[:2] == (title, label))
        key = (title, label, n)
        others = [d[key] for d in shared if key in d]
        self._fan_rows.append((key, None))
        self._last_key = key if len(others) == len(shared) else None

        def apply(v):
            set_(v)
            for other in others:
                other(v)
        return apply

    def _track(self, w: QWidget) -> None:
        """Remember which control a shared setter belongs to (shown later)."""
        if getattr(self, "_shared", None) is not None and not isinstance(self._shared, dict):
            if self._last_key is not None:
                self._shared_widgets.add(id(w))
            self._last_key = None

    def _hide_unshared(self, count: int) -> None:
        """Hide every row the selected elements do not all have."""
        for title, sec in list(self._sections.items()):
            form = sec.form
            visible = 0
            for row in range(form.rowCount()):
                item = form.itemAt(row, QFormLayout.ItemRole.FieldRole) or form.itemAt(
                    row, QFormLayout.ItemRole.SpanningRole)
                w = item.widget() if item is not None else None
                keep = w is not None and id(w) in self._shared_widgets
                form.setRowVisible(row, keep)
                visible += keep
            if not visible:
                sec.hide()
        if not any(not sec.isHidden() for sec in self._sections.values()):
            self._lay.addWidget(QLabel("The selected elements have no options in common."))
        self.title.setText(f"Format {count} Elements")

    def _build_for(self, target: str) -> None:
        """Build the controls of one target (sets the pane title too)."""
        if target is None:
            return
        elif target == "chart_area":
            self.title.setText("Format Chart Area")
            self._build_chart_area()
        elif target == "plot_area":
            self.title.setText("Format Plot Area")
            self._build_plot_area()
        elif target == "title":
            self.title.setText("Format Chart Title")
            self._build_title()
        elif target in ("x_axis", "y_axis", "y2_axis"):
            self.title.setText("Format Axis")
            self._build_axis(target.split("_")[0])
        elif target in ("axis_title_x", "axis_title_y", "axis_title_y2"):
            self.title.setText("Format Axis Title")
            self._build_axis_title(target.rsplit("_", 1)[1])
        elif target == "legend":
            self.title.setText("Format Legend")
            self._build_legend()
        elif target.startswith("series:"):
            self.title.setText("Format Data Series")
            self._build_series(target.split(":", 1)[1])
        elif target.startswith("annotation:"):
            self.title.setText("Format Annotation")
            self._build_annotation(int(target.split(":")[1]))

    def _section(self, title: str, expanded: bool = True) -> CollapsibleSection:
        sec = CollapsibleSection(title, expanded)
        self._sections[title] = sec
        self._lay.addWidget(sec)
        return sec

    # -- control factories (each binds a getter/setter on the spec) -----------

    def _emit(self) -> None:
        self.changed.emit()

    def _check(self, sec, label: str, get: Callable[[], bool], set_: Callable[[bool], Any]) -> QCheckBox:
        set_ = self._fan(sec, label, set_)
        w = QCheckBox(label)
        w.setChecked(bool(get()))
        w.toggled.connect(lambda v: (set_(v), self._emit()))
        self._track(w)
        sec.add_row("", w)
        return w

    def _combo(self, sec, label: str, options: dict[str, str] | list[str],
               get: Callable[[], Any], set_: Callable[[Any], Any]) -> QComboBox:
        set_ = self._fan(sec, label, set_)
        w = QComboBox()
        items = options.items() if isinstance(options, dict) else [(o, o.capitalize()) for o in options]
        for key, text in items:
            w.addItem(text, key)
        idx = w.findData(get())
        w.setCurrentIndex(max(idx, 0))
        w.currentIndexChanged.connect(lambda _i: (set_(w.currentData()), self._emit()))
        self._track(w)
        sec.add_row(label, w)
        return w

    def _spin(self, sec, label: str, lo: float, hi: float, step: float,
              get: Callable[[], float], set_: Callable[[float], Any], suffix: str = "",
              decimals: int = 2) -> QDoubleSpinBox:
        set_ = self._fan(sec, label, set_)
        w = QDoubleSpinBox()
        w.setRange(lo, hi)
        w.setSingleStep(step)
        w.setDecimals(decimals)
        w.setSuffix(suffix)
        w.setValue(float(get()))
        w.valueChanged.connect(lambda v: (set_(v), self._emit()))
        self._track(w)
        sec.add_row(label, w)
        return w

    def _int_spin(self, sec, label: str, lo: int, hi: int, get, set_) -> QSpinBox:
        set_ = self._fan(sec, label, set_)
        w = QSpinBox()
        w.setRange(lo, hi)
        w.setValue(int(get()))
        w.valueChanged.connect(lambda v: (set_(v), self._emit()))
        self._track(w)
        sec.add_row(label, w)
        return w

    def _text(self, sec, label: str, get: Callable[[], str], set_: Callable[[str], Any],
              placeholder: str = "") -> QLineEdit:
        # Typed text belongs to one element: never shared when several are selected.
        w = QLineEdit(get() or "")
        w.setPlaceholderText(placeholder)
        w.textChanged.connect(lambda v: (set_(v), self._emit()))
        sec.add_row(label, w)
        return w

    def _optional_float(self, sec, label: str, get: Callable[[], float | None],
                        set_: Callable[[float | None], Any]) -> QLineEdit:
        """Number field where empty means 'Auto' (like Excel's axis bounds)."""
        set_ = self._fan(sec, label, set_)
        v = get()
        w = QLineEdit("" if v is None else f"{v:g}")
        w.setPlaceholderText("Auto")
        w.editingFinished.connect(lambda: (set_(_float_or_none(w.text())), self._emit()))
        self._track(w)
        sec.add_row(label, w)
        return w

    def _color(self, sec, label: str, get: Callable[[], str | None],
               set_: Callable[[str | None], Any], auto_color: str | None = None,
               allow_auto: bool = True, allow_none: bool = False) -> ColorButton:
        set_ = self._fan(sec, label, set_)
        w = ColorButton(get(), allow_auto=allow_auto, auto_color=auto_color, allow_none=allow_none)
        w.colorChanged.connect(lambda c: (set_(c), self._emit()))
        self._track(w)
        sec.add_row(label, w)
        return w

    # ------------------------------------------------------------------
    # Targets
    # ------------------------------------------------------------------

    def _build_chart_area(self) -> None:
        s = self.spec.style
        sec = self._section("Fill")
        self._color(sec, "Background", lambda: s.background,
                    lambda c: setattr(s, "background", c or "#ffffff"), allow_auto=False,
                    allow_none=True)
        sec = self._section("Text")
        self._combo(sec, "Font", {f: f for f in FONTS}, lambda: s.font_family,
                    lambda v: setattr(s, "font_family", v))
        self._spin(sec, "Size", 5, 36, 0.5, lambda: s.font_size,
                   lambda v: setattr(s, "font_size", v), " pt", 1)
        if self.spec.variant == plotter.WATERFALL:
            sec = self._section("Offset Lines (Waterfall)")
            self._optional_float(sec, "Vertical offset", lambda: s.waterfall_offset,
                                 lambda v: setattr(s, "waterfall_offset", v))
            self._optional_float(sec, "Horizontal shift", lambda: s.waterfall_shift or None,
                                 lambda v: setattr(s, "waterfall_shift", v or 0.0))
        if self.spec.chart_family == "Statistical":
            sec = self._section("Distribution")
            if self.spec.variant.startswith("Histogram"):
                self._int_spin(sec, "Bins", 0, 500, lambda: s.hist_bins or 0,
                               lambda v: setattr(s, "hist_bins", v or None)).setSpecialValueText("Auto")
            else:
                if self.spec.variant != "Raincloud":
                    self._check(sec, "Show data points", lambda: s.dist_points,
                                lambda v: setattr(s, "dist_points", v))
                self._check(sec, "Mark the mean", lambda: s.dist_mean,
                            lambda v: setattr(s, "dist_mean", v))
            sec.add_row("", QLabel("Each series is one group; with Group by,\n"
                                   "the first series is split per group."))
        if self.spec.variant == plotter.PEAK_FIT:
            from .fitting import PEAK_SHAPES
            sec = self._section("Peak Fit")
            self._combo(sec, "Peak shape", PEAK_SHAPES, lambda: s.peak_shape,
                        lambda v: setattr(s, "peak_shape", v))
            self._int_spin(sec, "Number of peaks", 0, 12, lambda: s.peak_count,
                           lambda v: setattr(s, "peak_count", v)).setSpecialValueText("Find them")
            self._check(sec, "Straight baseline", lambda: s.peak_baseline,
                        lambda v: setattr(s, "peak_baseline", v))
            self._check(sec, "Show peak table", lambda: s.peak_table,
                        lambda v: setattr(s, "peak_table", v))
        if self.spec.variant == "Bubble":
            sec = self._section("Bubbles")
            self._spin(sec, "Largest bubble", 4, 120, 1, lambda: s.bubble_size,
                       lambda v: setattr(s, "bubble_size", v), " pt", 0)
        if self.spec.chart_family == "Heatmap":
            sec = self._section("Heatmap")
            self._combo(sec, "Color scale", {c: c for c in plotter.COLORMAPS},
                        lambda: s.colormap, lambda v: setattr(s, "colormap", v))
            self._text(sec, "Scale title", lambda: s.color_scale_label,
                       lambda v: setattr(s, "color_scale_label", v), "Automatic")
            el = self.spec.elements
            self._check(sec, "Show color scale", lambda: el.color_scale,
                        lambda v: setattr(el, "color_scale", v))
        sec = self._section("Series Colors")
        self._combo(sec, "Palette", {p: p for p in plotter.PALETTES}, lambda: s.palette,
                    lambda v: setattr(s, "palette", v))
        self._spin(sec, "Default line width", 0.25, 8, 0.25, lambda: s.line_width,
                   lambda v: setattr(s, "line_width", v), " pt")
        self._spin(sec, "Default marker size", 1, 20, 0.5, lambda: s.marker_size,
                   lambda v: setattr(s, "marker_size", v), " pt")
        self._spin(sec, "Bar width", 0.1, 1.0, 0.05, lambda: s.bar_width,
                   lambda v: setattr(s, "bar_width", v))
        sec = self._section("Chart Size", expanded=False)
        self._spin(sec, "Width", 1, 20, 0.1, lambda: s.figure_width_in,
                   lambda v: setattr(s, "figure_width_in", v), " in")
        self._spin(sec, "Height", 1, 20, 0.1, lambda: s.figure_height_in,
                   lambda v: setattr(s, "figure_height_in", v), " in")
        self._int_spin(sec, "DPI (SVG/PDF images)", 50, 1200, lambda: s.dpi,
                       lambda v: setattr(s, "dpi", v))

    def _build_plot_area(self) -> None:
        s, el = self.spec.style, self.spec.elements
        sec = self._section("Fill")
        self._color(sec, "Background", lambda: s.plot_background,
                    lambda c: setattr(s, "plot_background", c or "#ffffff"), allow_auto=False,
                    allow_none=True)
        sec = self._section("Gridlines")
        self._check(sec, "Major horizontal", lambda: el.gridlines_major_y,
                    lambda v: setattr(el, "gridlines_major_y", v))
        self._check(sec, "Major vertical", lambda: el.gridlines_major_x,
                    lambda v: setattr(el, "gridlines_major_x", v))
        self._check(sec, "Minor horizontal", lambda: el.gridlines_minor_y,
                    lambda v: setattr(el, "gridlines_minor_y", v))
        self._check(sec, "Minor vertical", lambda: el.gridlines_minor_x,
                    lambda v: setattr(el, "gridlines_minor_x", v))
        sec = self._section("Data Labels")
        self._combo(sec, "Position", DATA_LABEL_POSITIONS, lambda: el.data_labels,
                    lambda v: setattr(el, "data_labels", v))
        self._text(sec, "Number format", lambda: el.data_label_format,
                   lambda v: setattr(el, "data_label_format", v or "{:.3g}"), "{:.3g}")

    def _build_title(self) -> None:
        s, el = self.spec.style, self.spec.elements
        sec = self._section("Title Options")
        self._check(sec, "Show chart title", lambda: el.chart_title,
                    lambda v: setattr(el, "chart_title", v))
        self._text(sec, "Text", lambda: s.title, lambda v: setattr(s, "title", v), "Chart Title")
        self._combo(sec, "Alignment", ["center", "left", "right"], lambda: s.title_loc,
                    lambda v: setattr(s, "title_loc", v))
        self._text_format(s, "title", f"{s.font_size * 1.2:g} pt")

    def _text_format(self, obj, prefix: str, auto_size: str) -> None:
        """Font, size, colour, bold and italic of one title (``<prefix>_font`` etc.)."""
        sec = self._section("Text")
        fonts = {"": "Same as chart"} | {f: f for f in FONTS}
        self._combo(sec, "Font", fonts, lambda: getattr(obj, f"{prefix}_font") or "",
                    lambda v: setattr(obj, f"{prefix}_font", v or None))
        self._spin(sec, "Size", 0, 72, 0.5, lambda: getattr(obj, f"{prefix}_size") or 0,
                   lambda v: setattr(obj, f"{prefix}_size", v or None), " pt",
                   1).setSpecialValueText(f"Auto ({auto_size})")
        self._color(sec, "Color", lambda: getattr(obj, f"{prefix}_color"),
                    lambda c: setattr(obj, f"{prefix}_color", c), "#000000")
        self._check(sec, "Bold", lambda: getattr(obj, f"{prefix}_bold"),
                    lambda v: setattr(obj, f"{prefix}_bold", v))
        self._check(sec, "Italic", lambda: getattr(obj, f"{prefix}_italic"),
                    lambda v: setattr(obj, f"{prefix}_italic", v))

    def _match_labels_button(self, opts):
        from PyQt6.QtWidgets import QPushButton

        b = QPushButton("Labels Match Line Color")
        b.setToolTip("Give the tick labels the axis line's colour (e.g. all white on a dark chart)")
        b.clicked.connect(lambda: (setattr(opts, "tick_label_color", opts.line_color), self._emit(),
                                   self._rebuild()))
        return b

    def _build_axis_title(self, which: str) -> None:
        el, s = self.spec.elements, self.spec.style
        attr = "xlabel" if which == "x" else "ylabel"
        shown = "x" if which == "x" else "y"  # both vertical titles share their switch
        sec = self._section("Title Options")
        self._check(sec, "Show axis title", lambda: getattr(el, f"axis_title_{shown}"),
                    lambda v: setattr(el, f"axis_title_{shown}", v))
        text_attr = "y2label" if which == "y2" else attr
        self._text(sec, "Text", lambda: getattr(s, text_attr),
                   lambda v: setattr(s, text_attr, v), "Automatic")
        self._text_format(s, attr, f"{s.font_size:g} pt")

    def _build_axis(self, which: str) -> None:
        opts = {"x": self.spec.x_axis, "y": self.spec.y_axis, "y2": self.spec.y2_axis}[which]
        el = self.spec.elements
        forced = plotter.LOG_VARIANTS.get(self.spec.variant, (False, False))
        if forced[0 if which == "x" else 1]:
            self._section("Scale").add_row("", QLabel(
                "The chart type (Change Chart Type) makes this axis logarithmic."))
        which = "y" if which == "y2" else which  # show/hide switches are shared
        sec = self._section("Axis Options")
        self._check(sec, "Show axis", lambda: getattr(el, f"axis_{which}"),
                    lambda v: setattr(el, f"axis_{which}", v))
        self._optional_float(sec, "Minimum", lambda: opts.minimum, lambda v: setattr(opts, "minimum", v))
        self._optional_float(sec, "Maximum", lambda: opts.maximum, lambda v: setattr(opts, "maximum", v))
        self._optional_float(sec, "Major unit", lambda: opts.major_unit,
                             lambda v: setattr(opts, "major_unit", v))
        self._check(sec, "Logarithmic scale", lambda: opts.log_scale,
                    lambda v: setattr(opts, "log_scale", v))
        self._check(sec, "Values in reverse order", lambda: opts.reverse,
                    lambda v: setattr(opts, "reverse", v))
        sec = self._section("Line")
        self._color(sec, "Axis line color", lambda: opts.line_color,
                    lambda c: setattr(opts, "line_color", c), "#000000")
        self._spin(sec, "Axis line width", 0, 10, 0.25, lambda: opts.line_width or 0,
                   lambda v: setattr(opts, "line_width", v or None), " pt").setSpecialValueText("Auto")
        sec.add_row("", self._match_labels_button(opts))
        sec = self._section("Labels")
        fonts = {"": "Same as chart"} | {f: f for f in FONTS}
        self._combo(sec, "Tick label font", fonts, lambda: opts.tick_label_font or "",
                    lambda v: setattr(opts, "tick_label_font", v or None))
        self._spin(sec, "Tick label size", 0, 36, 0.5, lambda: opts.tick_label_size or 0,
                   lambda v: setattr(opts, "tick_label_size", v or None), " pt",
                   1).setSpecialValueText("Auto")
        self._color(sec, "Tick label color", lambda: opts.tick_label_color,
                    lambda c: setattr(opts, "tick_label_color", c), "#000000")
        sec = self._section("Axis Title")
        sec.add_row("", QLabel("Click the axis title itself for its font, size and colour."))
        self._check(sec, "Show axis title", lambda: getattr(el, f"axis_title_{which}"),
                    lambda v: setattr(el, f"axis_title_{which}", v))

    def _build_legend(self) -> None:
        el = self.spec.elements
        sec = self._section("Legend Options")
        self._combo(sec, "Position", LEGEND_POSITIONS, lambda: el.legend,
                    lambda v: setattr(el, "legend", v))
        self._spin(sec, "Font size", 0, 36, 0.5, lambda: el.legend_font_size or 0,
                   lambda v: setattr(el, "legend_font_size", v or None), " pt",
                   1).setSpecialValueText("Auto")
        if self.spec.extra_datasets:
            self._check(sec, "Show table names", lambda: el.legend_sources,
                        lambda v: setattr(el, "legend_sources", v))
        from .chart_spec import LEGEND_STYLES

        def style_of():
            return LEGEND_STYLES.get(el.legend_style, LEGEND_STYLES["plain"])

        def pick_style(key):
            el.legend_style = key
            # a quick style replaces the look picked before (as in Excel)
            el.legend_fill = el.legend_border = el.legend_text_color = None
            el.legend_fill_transparency = el.legend_border_width = None
            from PyQt6.QtCore import QTimer
            QTimer.singleShot(0, self._rebuild)  # show the new style's colours
        sec = self._section("Style")
        self._combo(sec, "Quick style", {k: v[0] for k, v in LEGEND_STYLES.items()},
                    lambda: el.legend_style, pick_style)

        sec = self._section("Fill")
        self._color(sec, "Fill", lambda: el.legend_fill or style_of()[2],
                    lambda c: setattr(el, "legend_fill", c or "none"), allow_auto=False,
                    allow_none=True)
        self._spin(sec, "Transparency", 0, 100, 5,
                   lambda: style_of()[3] if el.legend_fill_transparency is None
                   else el.legend_fill_transparency,
                   lambda v: setattr(el, "legend_fill_transparency", v), " %", 0)

        sec = self._section("Border")
        self._color(sec, "Color", lambda: el.legend_border or style_of()[4],
                    lambda c: setattr(el, "legend_border", c or "none"), allow_auto=False,
                    allow_none=True)
        self._spin(sec, "Width", 0, 12, 0.25,
                   lambda: style_of()[5] if el.legend_border_width is None else el.legend_border_width,
                   lambda v: setattr(el, "legend_border_width", v), " pt", 2)

        sec = self._section("Text")
        self._combo(sec, "Font", {"": "Same as chart"} | {f: f for f in FONTS},
                    lambda: el.legend_font or "", lambda v: setattr(el, "legend_font", v or None))
        self._color(sec, "Color", lambda: el.legend_text_color,
                    lambda c: setattr(el, "legend_text_color", c), style_of()[8] or "#000000")
        self._check(sec, "Bold", lambda: el.legend_bold, lambda v: setattr(el, "legend_bold", v))
        self._check(sec, "Italic", lambda: el.legend_italic,
                    lambda v: setattr(el, "legend_italic", v))
        self._check(sec, "Show title", lambda: el.legend_title != "",
                    lambda v: setattr(el, "legend_title", None if v else ""))
        self._text(sec, "Title", lambda: el.legend_title or "",
                   lambda v: setattr(el, "legend_title", v or None),
                   "Automatic (Group by column)")

        sec = self._section("Layout")
        self._int_spin(sec, "Columns", 0, 12, lambda: el.legend_columns,
                       lambda v: setattr(el, "legend_columns", v)).setSpecialValueText("Automatic")
        self._spin(sec, "Sample length", 0, 6, 0.25,
                   lambda: el.legend_marker_length if el.legend_marker_length is not None else 2.0,
                   lambda v: setattr(el, "legend_marker_length", v), " × font", 2)
        self._spin(sec, "Entry spacing", 0, 3, 0.1,
                   lambda: el.legend_spacing if el.legend_spacing is not None else 0.5,
                   lambda v: setattr(el, "legend_spacing", v), " × font", 2)
        self._check(sec, "Reverse order", lambda: el.legend_reverse,
                    lambda v: setattr(el, "legend_reverse", v))

    def _build_series(self, name: str) -> None:
        spec = self.spec
        st = spec.series_style(name)
        el = spec.elements
        idx = self.series_names.index(name) if name in self.series_names else 0
        auto_color = plotter.palette_colors(spec.style.palette)[idx % len(plotter.palette_colors(spec.style.palette))]

        sec = self._section("Series Options")
        self._text(sec, "Name", lambda: st.display_name or "",
                   lambda v: setattr(st, "display_name", v or None), name)
        self._check(sec, "Visible", lambda: st.visible, lambda v: setattr(st, "visible", v))
        if spec.chart_family in ("Line", "X Y (Scatter)") and spec.variant not in (
                plotter.WATERFALL, "Stacked Area", "Bubble", plotter.PANELS):
            on_y2 = name in plotter.secondary_series(spec, self.series_names)
            self._combo(sec, "Plot series on", {"primary": "Primary axis",
                                                "secondary": "Secondary axis"},
                        lambda: "secondary" if on_y2 else "primary",
                        lambda v: self._set_secondary(name, v == "secondary"))

        sec = self._section("Line")
        self._combo(sec, "Line", {"automatic": "Automatic", "solid": "Solid line", "none": "No line"},
                    lambda: st.line, lambda v: setattr(st, "line", v))
        self._color(sec, "Color", lambda: st.color, lambda c: setattr(st, "color", c), auto_color)
        self._spin(sec, "Transparency", 0, 100, 5, lambda: st.transparency * 100,
                   lambda v: setattr(st, "transparency", v / 100), " %", 0)
        self._spin(sec, "Width", 0, 12, 0.25, lambda: st.width or 0,
                   lambda v: setattr(st, "width", v or None), " pt").setSpecialValueText("Auto")
        self._combo(sec, "Dash type", {k: k.capitalize() for k in DASH_STYLES}, lambda: st.dash,
                    lambda v: setattr(st, "dash", v))
        self._combo(sec, "Cap type", CAP_STYLES, lambda: st.cap, lambda v: setattr(st, "cap", v))
        self._combo(sec, "Join type", JOIN_STYLES, lambda: st.join, lambda v: setattr(st, "join", v))
        self._combo(sec, "Smoothed line", {"auto": "From chart type", "on": "On", "off": "Off"},
                    lambda: "auto" if st.smooth is None else ("on" if st.smooth else "off"),
                    lambda v: setattr(st, "smooth", None if v == "auto" else v == "on"))
        self._combo(sec, "Smoothing method", SMOOTH_METHODS, lambda: st.smooth_method,
                    lambda v: setattr(st, "smooth_method", v))
        self._spin(sec, "Smoothing amount", 0, 20, 0.25, lambda: st.smooth_amount,
                   lambda v: setattr(st, "smooth_amount", v), "", 2).setToolTip(
                       "Smoothing spline only: 0 passes through every point; higher is smoother.")

        sec = self._section("Marker", expanded=False)
        self._combo(sec, "Marker", {"automatic": "Automatic", "none": "None", "built-in": "Built-in"},
                    lambda: st.marker, lambda v: setattr(st, "marker", v))
        self._combo(sec, "Type", {k: k.capitalize() for k in MARKER_SHAPES}, lambda: st.marker_shape,
                    lambda v: (setattr(st, "marker_shape", v), setattr(st, "marker", "built-in")))
        self._spin(sec, "Size", 0, 30, 0.5, lambda: st.marker_size or 0,
                   lambda v: setattr(st, "marker_size", v or None), " pt").setSpecialValueText("Auto")
        self._color(sec, "Fill", lambda: st.marker_fill, lambda c: setattr(st, "marker_fill", c),
                    st.color or auto_color)
        self._color(sec, "Border", lambda: st.marker_edge, lambda c: setattr(st, "marker_edge", c),
                    st.color or auto_color)

        sec = self._section("Fill (bars and areas)", expanded=False)
        self._color(sec, "Fill color", lambda: st.fill, lambda c: setattr(st, "fill", c),
                    st.color or auto_color)

        sec = self._section("Error Bars", expanded=False)
        sec.add_row("", QLabel("Type, amount and direction for this series only.\n"
                               "Add Chart Element › Error Bars sets every series."))
        kinds = {"chart": "Same as chart"} | ERROR_BAR_KINDS
        self._combo(sec, "Type", kinds, lambda: st.error_kind or "chart",
                    lambda v: self._set_series_error_kind(st, None if v == "chart" else v))
        dirs = {"chart": "Same as chart"} | {d: d.capitalize() for d in ERROR_DIRECTIONS}
        self._combo(sec, "Direction", dirs, lambda: st.error_direction or "chart",
                    lambda v: setattr(st, "error_direction", None if v == "chart" else v))
        self._optional_float(sec, "Amount (%, value or n×SD)", lambda: st.error_amount,
                             lambda v: setattr(st, "error_amount", v))
        self._check(sec, "End caps (all series)", lambda: el.error_cap,
                    lambda v: setattr(el, "error_cap", v))
        cols = {"": "(none)"} | {c: c for c in self.columns}
        self._combo(sec, "Custom error column", cols, lambda: st.error_column or "",
                    lambda v: setattr(st, "error_column", v or None))
        self._combo(sec, "Custom minus column", {"": "(same as above)"} | {c: c for c in self.columns},
                    lambda: st.error_minus_column or "",
                    lambda v: setattr(st, "error_minus_column", v or None))
        self._combo(sec, "X error column", cols, lambda: st.x_error_column or "",
                    lambda v: setattr(st, "x_error_column", v or None))
        self._combo(sec, "Show as", ERROR_STYLES, lambda: st.error_style,
                    lambda v: setattr(st, "error_style", v))
        sec.add_row("", QLabel("<b>Bars</b>"))
        self._color(sec, "Error bar color", lambda: st.error_color, lambda c: setattr(st, "error_color", c),
                    st.color or auto_color)
        self._spin(sec, "Error bar width", 0, 10, 0.25, lambda: st.error_width or 0,
                   lambda v: setattr(st, "error_width", v or None), " pt").setSpecialValueText("Auto")
        self._combo(sec, "Error bar dash type", {k: k.capitalize() for k in DASH_STYLES},
                    lambda: st.error_dash, lambda v: setattr(st, "error_dash", v))
        self._spin(sec, "Error bar transparency", 0, 95, 5, lambda: st.error_transparency * 100,
                   lambda v: setattr(st, "error_transparency", v / 100), " %", 0)
        self._combo(sec, "End style", ERROR_ENDS, lambda: st.error_end,
                    lambda v: setattr(st, "error_end", v))
        self._spin(sec, "End size", 0, 20, 0.5, lambda: st.error_cap_size,
                   lambda v: setattr(st, "error_cap_size", v), " pt")
        sec.add_row("", QLabel("<b>Shaded band</b>"))
        self._color(sec, "Band color", lambda: st.band_color, lambda c: setattr(st, "band_color", c),
                    st.color or auto_color)
        self._spin(sec, "Band transparency", 0, 95, 5, lambda: st.band_transparency * 100,
                   lambda v: setattr(st, "band_transparency", v / 100), " %", 0)
        self._combo(sec, "Band smoothing", {"auto": "Same as line", "on": "Smooth", "off": "Straight"},
                    lambda: {None: "auto", True: "on", False: "off"}[st.band_smooth],
                    lambda v: setattr(st, "band_smooth", {"auto": None, "on": True, "off": False}[v]))
        self._check(sec, "Band outline", lambda: st.band_outline,
                    lambda v: setattr(st, "band_outline", v))
        self._spin(sec, "Outline width", 0.25, 10, 0.25, lambda: st.band_outline_width,
                   lambda v: setattr(st, "band_outline_width", v), " pt")
        self._combo(sec, "Outline dash type", {k: k.capitalize() for k in DASH_STYLES},
                    lambda: st.band_outline_dash, lambda v: setattr(st, "band_outline_dash", v))

        sec = self._section("Trendline", expanded=False)
        kinds = {"chart": "Same as chart"} | TRENDLINE_KINDS
        self._combo(sec, "Type", kinds, lambda: st.trendline or "chart",
                    lambda v: setattr(st, "trendline", None if v == "chart" else v))
        self._int_spin(sec, "Polynomial order", 2, 6, lambda: st.trend_order,
                       lambda v: setattr(st, "trend_order", v))
        self._int_spin(sec, "Moving average period", 2, 50, lambda: st.trend_period,
                       lambda v: setattr(st, "trend_period", v))
        self._check(sec, "Display equation on chart", lambda: st.trend_show_equation,
                    lambda v: setattr(st, "trend_show_equation", v))
        self._check(sec, "Display R-squared on chart", lambda: st.trend_show_r2,
                    lambda v: setattr(st, "trend_show_r2", v))
        self._check(sec, "Show 95% confidence band", lambda: st.trend_confidence,
                    lambda v: setattr(st, "trend_confidence", v))
        self._text(sec, "Custom equation", lambda: st.trend_equation,
                   lambda v: setattr(st, "trend_equation", v), "y = a*exp(-b*x) + c")
        sec.add_row("", QLabel("Custom: x, your parameters (a, b, k…), + − * / ^,\n"
                               "exp, ln, log10, sqrt, sin, cos, tan, abs."))

    def _set_secondary(self, name: str, on: bool) -> None:
        spec = self.spec
        sec = plotter.secondary_series(spec, self.series_names)  # incl. Two Y Axes' default
        sec = [n for n in sec if n != name] + ([name] if on else [])
        spec.secondary_y = [n for n in self.series_names if n in sec]
        if not on and spec.variant == "Two Y Axes" and not spec.secondary_y:
            spec.variant = "Scatter with Straight Lines and Markers"  # else it puts one back

    def _set_series_error_kind(self, st, kind: str | None) -> None:
        st.error_kind = kind
        if kind and kind != "none":
            st.error_bars_visible = True  # picking a type brings back deleted bars
        if kind == "custom" and not st.error_column:
            name = next((n for n, s in self.spec.series.items() if s is st), None)
            st.error_column = guess_error_column(self.columns, name) if name else None

    def _build_box(self, a, point_label: bool) -> None:
        """Fill and border of a point label's or text box's box, like a shape."""
        sec = self._section("Box Fill")
        self._color(sec, "Fill", lambda: a.box_fill or "#ffffff",
                    lambda c: setattr(a, "box_fill", None if c in (None, "#ffffff") else c),
                    allow_auto=False, allow_none=True)
        default_t = 8 if point_label else 0
        self._spin(sec, "Transparency", 0, 100, 5,
                   lambda: default_t if a.box_fill_transparency is None else a.box_fill_transparency,
                   lambda v: setattr(a, "box_fill_transparency", v), " %", 0)
        sec = self._section("Box Border")
        same = self._check(sec, "Same color as text", lambda: a.box_line is None,
                           lambda v: setattr(a, "box_line", None if v else (a.color or "#000000")))
        color = self._color(sec, "Color", lambda: a.box_line,
                            lambda c: setattr(a, "box_line", c), a.color or "#000000",
                            allow_none=True)
        color.setToolTip("Automatic = same colour as the text")

        def picked(c):
            same.blockSignals(True)
            same.setChecked(c is None)
            same.blockSignals(False)
        color.colorChanged.connect(picked)
        same.toggled.connect(lambda _v: color.set_color(a.box_line))
        default_w = 0.7 if point_label else 0.8
        self._spin(sec, "Width", 0, 12, 0.25,
                   lambda: default_w if a.box_line_width is None else a.box_line_width,
                   lambda v: setattr(a, "box_line_width", v), " pt", 2)
        self._combo(sec, "Dash type", {k: k.capitalize() for k in DASH_STYLES},
                    lambda: a.box_line_dash, lambda v: setattr(a, "box_line_dash", v))
        self._combo(sec, "Corners", {"rounded": "Rounded", "square": "Square"},
                    lambda: a.box_corners or ("rounded" if point_label else "square"),
                    lambda v: setattr(a, "box_corners", v))

    def _build_annotation(self, index: int) -> None:
        if index >= len(self.spec.annotations):
            return
        a = self.spec.annotations[index]
        fs = self.spec.style.font_size
        if a.kind in ("text", "point"):
            sec = self._section("Text")
            self._text(sec, "Text", lambda: a.text, lambda v: setattr(a, "text", v),
                       "(x, y) value" if a.kind == "point" else "")
            self._spin(sec, "Size", 0, 72, 0.5, lambda: a.size or 0,
                       lambda v: setattr(a, "size", v or None), " pt", 1).setSpecialValueText(
                           f"Auto ({fs:g} pt)")
            self._color(sec, "Color", lambda: a.color, lambda c: setattr(a, "color", c),
                        "#000000")
            self._check(sec, "Bold", lambda: a.bold, lambda v: setattr(a, "bold", v))
            if a.kind == "text":
                self._check(sec, "Box around text", lambda: a.box, lambda v: setattr(a, "box", v))
                self._build_box(a, point_label=False)
            else:
                from .chart_spec import CONNECTORS
                self._combo(sec, "Connector", CONNECTORS, lambda: a.connector,
                            lambda v: setattr(a, "connector", v))
                self._build_box(a, point_label=True)
                ring = self._section("Circle")
                self._check(ring, "Show circle", lambda: a.ring, lambda v: setattr(a, "ring", v))
                self._spin(ring, "Size", 0, 72, 0.5, lambda: a.ring_size or 0,
                           lambda v: setattr(a, "ring_size", v or None), " pt", 1).setSpecialValueText(
                               f"Auto ({fs * 0.7:g} pt)")
                self._spin(ring, "Line width", 0.25, 12, 0.25, lambda: a.ring_width,
                           lambda v: setattr(a, "ring_width", v), " pt", 2)
                self._color(ring, "Line color", lambda: a.ring_color,
                            lambda c: setattr(a, "ring_color", c))
                self._color(ring, "Fill", lambda: a.ring_fill or "none",
                            lambda c: setattr(a, "ring_fill", None if c in (None, "none") else c),
                            allow_auto=False, allow_none=True)
                sec = ring
        else:
            sec = self._section("Pen")
            self._color(sec, "Color", lambda: a.color, lambda c: setattr(a, "color", c or "#000000"),
                        allow_auto=False)
            self._spin(sec, "Width", 0.5, 40, 0.5, lambda: a.width,
                       lambda v: setattr(a, "width", v), " pt")
            self._spin(sec, "Transparency", 0, 95, 5, lambda: (1 - a.alpha) * 100,
                       lambda v: setattr(a, "alpha", 1 - v / 100), " %", 0)
        from PyQt6.QtWidgets import QPushButton

        delete = QPushButton("Delete")
        delete.clicked.connect(lambda: (self.spec.annotations.remove(a), self._emit()))
        sec.add_row("", delete)
