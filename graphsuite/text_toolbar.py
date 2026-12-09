"""Office-style Font toolbar for the Graph sheet.

It edits the text of whatever is selected on the chart: the chart title, an
axis title, an axis's numbers, the legend, a text box or a point label. With
the chart area (or nothing) selected it sets the font of the whole chart.
Controls a selection has no setting for are greyed out.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QAction, QActionGroup
from PyQt6.QtWidgets import QComboBox, QToolBar

from .icons import set_icon
from .widgets import ColorButton

FONTS = ["sans-serif", "serif", "monospace", "Arial", "Helvetica", "Calibri", "Cambria",
         "Times New Roman", "Georgia", "Verdana", "Courier New", "DejaVu Sans", "Liberation Sans"]
#: Excel's size list: Grow/Shrink Font step through it.
SIZES = [6, 7, 8, 9, 10, 10.5, 11, 12, 14, 16, 18, 20, 24, 28, 32, 36, 40, 44, 48, 54, 60, 66, 72]


@dataclass
class Prop:
    get: Callable[[], Any]
    set: Callable[[Any], None]


def text_props(spec, target: str | None, auto_size: float | None = None) -> dict[str, Prop]:
    """The text settings ``target`` has: font, size, bold, italic, color, align.

    Getters return the value in use (sizes resolved from "automatic").
    """
    s, el = spec.style, spec.elements
    fs = s.font_size

    def attr(obj, name, default=None, none_is_auto=True):
        def get():
            v = getattr(obj, name)
            return default if (v is None and none_is_auto) else v
        return Prop(get, lambda v: setattr(obj, name, v))

    if target == "title":
        return {"font": attr(s, "title_font", s.font_family), "size": attr(s, "title_size", fs * 1.2),
                "bold": attr(s, "title_bold"), "italic": attr(s, "title_italic"),
                "color": attr(s, "title_color", None), "align": attr(s, "title_loc")}
    if target in ("axis_title_x", "axis_title_y"):
        p = "xlabel" if target.endswith("x") else "ylabel"
        return {"font": attr(s, f"{p}_font", s.font_family), "size": attr(s, f"{p}_size", fs),
                "bold": attr(s, f"{p}_bold"), "italic": attr(s, f"{p}_italic"),
                "color": attr(s, f"{p}_color", None)}
    if target in ("x_axis", "y_axis"):
        opts = spec.x_axis if target == "x_axis" else spec.y_axis
        return {"font": attr(opts, "tick_label_font", s.font_family),
                "size": attr(opts, "tick_label_size", auto_size or fs * 0.9),
                "color": attr(opts, "tick_label_color", None)}
    if target == "legend":
        return {"size": attr(el, "legend_font_size", fs * 0.9)}
    if target and target.startswith("annotation:") and not target.endswith(":ring"):
        i = int(target.split(":")[1])
        if i < len(spec.annotations) and spec.annotations[i].kind in ("text", "point"):
            a = spec.annotations[i]
            return {"font": attr(a, "font", s.font_family),
                    "size": attr(a, "size", fs if a.kind == "text" else fs * 0.85),
                    "bold": attr(a, "bold"), "italic": attr(a, "italic"),
                    "color": attr(a, "color", None), "align": attr(a, "align")}
        return {}
    if target in (None, "", "chart_area", "plot_area"):  # the whole chart
        return {"font": attr(s, "font_family", none_is_auto=False),
                "size": attr(s, "font_size", none_is_auto=False)}
    return {}


def step_size(size: float, up: bool) -> float:
    """Next size in Excel's list (Grow Font / Shrink Font)."""
    if up:
        return next((v for v in SIZES if v > size + 1e-6), size + 6)
    return next((v for v in reversed(SIZES) if v < size - 1e-6), max(1.0, size - 1))


class FontColorButton(ColorButton):
    """Office's "Font Color" button: an A over a bar of the current colour."""

    def _refresh(self) -> None:
        from PyQt6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap

        color = self._color if self._color not in (None, "none") else (self._auto_color or "#000000")
        dpr = 2
        pm = QPixmap(20 * dpr, 20 * dpr)
        pm.setDevicePixelRatio(dpr)
        pm.fill(QColor(0, 0, 0, 0))
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont()
        font.setPixelSize(14)
        font.setBold(True)
        p.setFont(font)
        p.setPen(self.palette().color(self.foregroundRole()))
        p.drawText(0, 0, 20, 15, 0x0084, "A")  # AlignHCenter | AlignVCenter
        p.fillRect(2, 16, 16, 4, QColor(color))
        p.end()
        self.setIcon(QIcon(pm))
        self.setText("")


class TextToolbar(QToolBar):
    def __init__(self, window) -> None:
        super().__init__("Font")
        self.w = window
        self.setObjectName("FontToolbar")
        self.setMovable(False)
        self.setIconSize(QSize(18, 18))
        self._updating = False
        self.props: dict[str, Prop] = {}

        self.font_box = QComboBox()
        self.font_box.setEditable(True)
        self.font_box.addItems(FONTS)
        self.font_box.setMinimumWidth(140)
        self.font_box.setToolTip("Font")
        self.font_box.lineEdit().editingFinished.connect(
            lambda: self._apply("font", self.font_box.currentText().strip() or None))
        self.font_box.activated.connect(lambda _i: self._apply("font", self.font_box.currentText()))
        self.font_box.setProperty("_i18n_skip", True)  # font names are names
        self.addWidget(self.font_box)

        self.size_box = QComboBox()
        self.size_box.setEditable(True)
        self.size_box.addItems([f"{v:g}" for v in SIZES])
        self.size_box.setMinimumWidth(58)
        self.size_box.setToolTip("Font Size")
        self.size_box.lineEdit().editingFinished.connect(self._size_typed)
        self.size_box.activated.connect(lambda _i: self._size_typed())
        self.addWidget(self.size_box)

        self.act_grow = self._action("Increase Font Size", "font_increase",
                                     lambda: self._step(True), "Ctrl+Shift+>")
        self.act_shrink = self._action("Decrease Font Size", "font_decrease",
                                       lambda: self._step(False), "Ctrl+Shift+<")
        self.addSeparator()
        self.act_bold = self._action("Bold", "text_bold", lambda v: self._apply("bold", v), "Ctrl+B",
                                     checkable=True)
        self.act_italic = self._action("Italic", "text_italic", lambda v: self._apply("italic", v),
                                       "Ctrl+I", checkable=True)
        self.color_btn = FontColorButton(None, auto_color="#000000")
        self.color_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.color_btn.setToolTip("Font Color")
        self.color_btn.colorChanged.connect(lambda c: self._apply("color", c))
        self.addWidget(self.color_btn)
        self.addSeparator()
        group = QActionGroup(self)
        self.align_acts = {}
        for key, label, icon in (("left", "Align Left", "text_align_left"),
                                 ("center", "Center", "text_align_center"),
                                 ("right", "Align Right", "text_align_right")):
            act = self._action(label, icon, lambda _v=False, k=key: self._apply("align", k),
                               checkable=True)
            group.addAction(act)
            self.align_acts[key] = act
        self.refresh(None)

    def _action(self, text, icon, slot, shortcut=None, checkable=False) -> QAction:
        act = QAction(text, self)
        act.setCheckable(checkable)
        if shortcut:
            act.setShortcut(shortcut)
            act.setToolTip(f"{text} ({shortcut})")
        set_icon(act, icon)
        act.triggered.connect(slot)
        self.addAction(act)
        return act

    # -- state ------------------------------------------------------------------

    def _auto_tick_size(self, target) -> float | None:
        fig = self.w.figure
        if target in ("x_axis", "y_axis") and fig.axes:
            axis = fig.axes[0].xaxis if target == "x_axis" else fig.axes[0].yaxis
            labels = axis.get_ticklabels()
            return float(labels[0].get_fontsize()) if labels else None
        return None

    def refresh(self, target: str | None = None) -> None:
        """Show the settings of ``target`` (the chart's selection)."""
        spec = getattr(self.w, "spec", None)
        self.target = target
        self.props = text_props(spec, target, self._auto_tick_size(target)) if spec else {}
        p = self.props
        self._updating = True
        try:
            for name, widget in (("font", self.font_box), ("size", self.size_box),
                                 ("color", self.color_btn)):
                widget.setEnabled(name in p)
            self.act_grow.setEnabled("size" in p)
            self.act_shrink.setEnabled("size" in p)
            self.act_bold.setEnabled("bold" in p)
            self.act_italic.setEnabled("italic" in p)
            for act in self.align_acts.values():
                act.setEnabled("align" in p)
            self.font_box.setEditText(str(p["font"].get()) if "font" in p else "")
            self.size_box.setEditText(f"{float(p['size'].get()):g}" if "size" in p else "")
            self.act_bold.setChecked(bool(p["bold"].get()) if "bold" in p else False)
            self.act_italic.setChecked(bool(p["italic"].get()) if "italic" in p else False)
            self.color_btn.set_color(p["color"].get() if "color" in p else None)
            align = p["align"].get() if "align" in p else None
            for key, act in self.align_acts.items():
                act.setChecked(key == align)
        finally:
            self._updating = False

    # -- changes ------------------------------------------------------------------

    def _apply(self, name: str, value) -> None:
        if self._updating or name not in self.props:
            return
        if self.props[name].get() == value:
            return
        self.props[name].set(value)
        self.w.text_format_changed()

    def _size_typed(self) -> None:
        try:
            v = float(self.size_box.currentText().replace(",", "."))
        except ValueError:
            self.refresh(self.target)
            return
        if 1 <= v <= 400:
            self._apply("size", v)

    def _step(self, up: bool) -> None:
        if "size" in self.props:
            self._apply("size", step_size(float(self.props["size"].get()), up))
