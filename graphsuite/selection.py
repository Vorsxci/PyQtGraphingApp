"""Excel-style selection on the Graph canvas.

The clicked chart element gets a dashed box with eight handles. Elements that
can be moved (titles, axis titles, legend, plot area, point labels, text
boxes, drawings) are dragged by their box; resizable ones by the handles:

* point labels and text boxes: the box size (text wraps to it);
* titles, axis titles and the legend: the font size, keeping the position;
* the plot area: its size inside the chart;
* drawings: scaled into the new box.

A series shows small handles on its points instead (it can't be moved). The
overlay is drawn on the canvas figure only; exports are drawn from the spec, so
it never shows up in a saved picture.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import matplotlib.transforms as mtransforms
from matplotlib.patches import Rectangle
from PyQt6.QtCore import Qt

from . import plotter

if TYPE_CHECKING:  # pragma: no cover
    from .main_window import MainWindow

OVERLAY_GID = "selection_overlay"
HANDLE_PX = 7  # handle size in screen pixels (before device pixel ratio)
DRAG_START_PX = 3
BLUE = "#1a73e8"

MOVABLE = ("title", "axis_title_x", "axis_title_y", "legend", "plot_area")
_CURSORS = {"tl": Qt.CursorShape.SizeFDiagCursor, "br": Qt.CursorShape.SizeFDiagCursor,
            "tr": Qt.CursorShape.SizeBDiagCursor, "bl": Qt.CursorShape.SizeBDiagCursor,
            "t": Qt.CursorShape.SizeVerCursor, "b": Qt.CursorShape.SizeVerCursor,
            "l": Qt.CursorShape.SizeHorCursor, "r": Qt.CursorShape.SizeHorCursor}


def is_ring(target: str | None) -> bool:
    """``annotation:<i>:ring``: the circle on a point label's point."""
    return bool(target) and target.startswith("annotation:") and target.endswith(":ring")


class SelectionController:
    def __init__(self, window: MainWindow) -> None:
        self.w = window
        self.target: str | None = None
        self.extras: list[str] = []  # more elements selected with Ctrl+click
        self._artists: list = []
        self._drag: dict | None = None
        canvas = window.canvas
        canvas.mpl_connect("motion_notify_event", self._on_move)
        canvas.mpl_connect("button_release_event", self._on_release)

    # -- helpers ----------------------------------------------------------

    @property
    def fig(self):
        return self.w.figure

    @property
    def spec(self):
        return self.w.spec

    def _ax(self):
        return self.fig.axes[0] if self.fig.axes else None

    def _renderer(self):
        get = getattr(self.fig.canvas, "get_renderer", None)
        return get() if get else self.fig._get_renderer()  # noqa: SLF001

    def _dpr(self) -> float:
        return float(getattr(self.w.canvas, "device_pixel_ratio", 1.0) or 1.0)

    def _annotation(self, target: str):
        if not target or not target.startswith("annotation:"):
            return None
        i = int(target.split(":")[1])
        return self.spec.annotations[i] if i < len(self.spec.annotations) else None

    def _trans(self, a):
        ax = self._ax()
        return ax.transData if a.coords == "data" else self.fig.transFigure

    def movable(self, target: str | None) -> bool:
        if not target or is_ring(target):  # a point's circle stays on its point
            return False
        return target in MOVABLE or self._annotation(target) is not None

    def resizable(self, target: str | None) -> bool:
        """Everything that moves can also be resized, and so can a point's circle."""
        return self.movable(target) or (is_ring(target) and self._annotation(target) is not None)

    # -- geometry -----------------------------------------------------------

    def bbox(self, target: str | None):
        """Display-pixel box of ``target`` on the canvas, or None if not drawn."""
        ax = self._ax()
        if ax is None or not target:
            return None
        r = self._renderer()
        try:
            if target == "plot_area":
                return ax.get_window_extent(r)
            if target == "chart_area":
                return self.fig.bbox
            if target == "legend":
                leg = ax.get_legend()
                return leg.get_window_extent(r) if leg is not None else None
            if target in ("title", "axis_title_x", "axis_title_y"):
                for t in (*ax.texts, ax.title, ax.xaxis.label, ax.yaxis.label):
                    if t.get_gid() == target and t.get_text() and t.get_visible():
                        return t.get_window_extent(r)
                return None
            if target in ("x_axis", "y_axis"):
                axis = ax.xaxis if target == "x_axis" else ax.yaxis
                return axis.get_tightbbox(r) if axis.get_visible() else None
            ax2 = getattr(ax, "_pgs_y2", None)
            if ax2 is not None and target == "y2_axis":
                return ax2.yaxis.get_tightbbox(r) if ax2.yaxis.get_visible() else None
            if ax2 is not None and target == "axis_title_y2" and ax2.yaxis.label.get_text():
                return ax2.yaxis.label.get_window_extent(r)
            a = self._annotation(target)
            if a is not None:
                return self._annotation_bbox(target, a)
        except Exception:  # noqa: BLE001 - an artist that can't report its extent
            return None
        return None

    def _annotation_bbox(self, target: str, a):
        ax = self._ax()
        r = self._renderer()
        px = self.fig.dpi / 72.0
        if is_ring(target):
            boxes = [ln.get_window_extent(r) for ln in ax.lines if ln.get_gid() == target]
            return boxes[0] if boxes else None
        if a.kind == "point":
            _text, _size, dx, dy, w, h = plotter.point_label_box(a, self.spec, self.w.last_data)
            x, y = self._trans(a).transform((a.x, a.y))
            return mtransforms.Bbox.from_extents(x + dx * px, y + (dy - h) * px,
                                                 x + (dx + w) * px, y + dy * px)
        if a.kind == "text":
            texts = [t for t in ax.texts if t.get_gid() == target]
            if not texts:
                return None
            ext = texts[0].get_window_extent(r)
            x0, y1 = self._trans(a).transform((a.x, a.y))
            w = a.box_width * px if a.box_width else ext.width
            h = max(ext.height, (a.box_height or 0) * px)
            return mtransforms.Bbox.from_extents(x0, y1 - h, x0 + w, y1)
        boxes = [ln.get_window_extent(r) for ln in ax.lines if ln.get_gid() == target]
        return mtransforms.Bbox.union(boxes) if boxes else None

    # -- drawing the overlay --------------------------------------------------

    def set_target(self, target: str | None) -> None:
        self.target = target
        self.extras = []
        self.redraw()
        self._tell_font_bar()

    def toggle_extra(self, target: str) -> None:
        """Ctrl+click: add ``target`` to the selection, or take it out again."""
        if target == self.target:
            if self.extras:
                self.target, self.extras = self.extras[0], self.extras[1:]
        elif target in self.extras:
            self.extras.remove(target)
        elif self.target is None:
            self.target = target
        else:
            self.extras.append(target)
        self._drag = None
        self.redraw()
        self._tell_font_bar()

    def all_targets(self) -> list[str]:
        return ([self.target] if self.target else []) + list(self.extras)

    def clear(self) -> None:
        self.target = None
        self.extras = []
        self._drag = None
        self.redraw()
        self._tell_font_bar()

    def _tell_font_bar(self) -> None:
        if hasattr(self.w, "text_bar"):
            self.w.refresh_text_bar(self.target)

    def _remove_overlay(self) -> None:
        for a in self._artists:
            try:
                a.remove()
            except Exception:  # noqa: BLE001 - already gone with a cleared figure
                pass
        self._artists = []

    def redraw(self, bbox=None) -> None:
        """(Re)draw the selection box; ``bbox`` overrides it while dragging."""
        self._remove_overlay()
        target = self.target
        if not target or self._ax() is None:
            self.w.canvas.draw_idle()
            return
        if self.extras:  # several elements: an outline (or point marks) on each, no handles
            for t in self.all_targets():
                if t.startswith(("series:", "trendline:", "errorbars:")):
                    self._draw_point_handles(t)
                    continue
                box = self.bbox(t)
                if box is not None and (box.width > 0 or box.height > 0):
                    self._outline(box, movable=False)
            self.w.canvas.draw_idle()
            return
        if target.startswith(("series:", "trendline:", "errorbars:")):
            self._draw_point_handles(target)
            self.w.canvas.draw_idle()
            return
        box = bbox if bbox is not None else self.bbox(target)
        if box is None or box.width <= 0 and box.height <= 0:
            self.w.canvas.draw_idle()
            return
        ident = mtransforms.IdentityTransform()
        dpr = self._dpr()
        pad = 2 * dpr
        self._outline(box, self.movable(target))
        if self.resizable(target) or target in ("chart_area", "x_axis", "y_axis"):
            hs = HANDLE_PX * dpr
            filled = self.resizable(target)
            for x, y in self._handle_points(box, pad).values():
                self._add(Rectangle((x - hs / 2, y - hs / 2), hs, hs, transform=ident,
                                    fc="white" if filled else "none", ec=BLUE, lw=1.0, zorder=1001,
                                    gid=OVERLAY_GID, in_layout=False))
        self.w.canvas.draw_idle()

    def _outline(self, box, movable: bool) -> None:
        pad = 2 * self._dpr()
        self._add(Rectangle((box.x0 - pad, box.y0 - pad), box.width + 2 * pad, box.height + 2 * pad,
                            transform=mtransforms.IdentityTransform(), fill=False, ec=BLUE, lw=1.0,
                            ls=(0, (4, 3)) if movable else "-", zorder=1000,
                            gid=OVERLAY_GID, in_layout=False))

    def _add(self, artist) -> None:
        self.fig.add_artist(artist)
        self._artists.append(artist)

    def _draw_point_handles(self, target: str) -> None:
        ax = self._ax()
        ident = mtransforms.IdentityTransform()
        hs = 5 * self._dpr()
        for ln in ax.lines:
            if ln.get_gid() != target:
                continue
            xy = ln.get_transform().transform(ln.get_xydata())
            step = max(1, len(xy) // 60)  # smoothed curves have many points
            for x, y in xy[::step]:
                self._add(Rectangle((x - hs / 2, y - hs / 2), hs, hs, transform=ident, fc="white",
                                    ec=BLUE, lw=1.0, zorder=1001, gid=OVERLAY_GID, in_layout=False))

    @staticmethod
    def _handle_points(box, pad: float = 0.0) -> dict[str, tuple[float, float]]:
        x0, y0, x1, y1 = box.x0 - pad, box.y0 - pad, box.x1 + pad, box.y1 + pad
        xm, ym = (x0 + x1) / 2, (y0 + y1) / 2
        # display y grows upwards: "t" is y1
        return {"tl": (x0, y1), "t": (xm, y1), "tr": (x1, y1), "r": (x1, ym),
                "br": (x1, y0), "b": (xm, y0), "bl": (x0, y0), "l": (x0, ym)}

    def handle_at(self, x: float, y: float) -> str | None:
        if self.extras or not self.resizable(self.target):
            return None
        box = self.bbox(self.target)
        if box is None:
            return None
        reach = (HANDLE_PX / 2 + 3) * self._dpr()
        for zone, (hx, hy) in self._handle_points(box, 2 * self._dpr()).items():
            if abs(x - hx) <= reach and abs(y - hy) <= reach:
                return zone
        return None

    # -- mouse ----------------------------------------------------------------

    def press_on_handle(self, event) -> bool:
        """A press on a handle of the current selection starts a resize."""
        if event.x is None or getattr(event, "button", 1) != 1:
            return False
        zone = self.handle_at(event.x, event.y)
        if zone is None:
            return False
        self._drag = dict(mode="resize", zone=zone, x=event.x, y=event.y,
                          box=self.bbox(self.target), active=True)
        return True

    def arm_move(self, event) -> None:
        """A press on a movable element: dragging past a few pixels moves it."""
        if (not self.extras and self.movable(self.target) and getattr(event, "button", 1) == 1
                and event.x is not None):
            box = self.bbox(self.target)
            if box is not None:
                self._drag = dict(mode="move", x=event.x, y=event.y, box=box, active=False)

    def _new_box(self, event, d=None):
        d = d or self._drag
        dx, dy = event.x - d["x"], event.y - d["y"]
        b = d["box"]
        if d["mode"] == "move":
            return mtransforms.Bbox.from_extents(b.x0 + dx, b.y0 + dy, b.x1 + dx, b.y1 + dy)
        zone, minimum = d["zone"], 6 * self._dpr()
        x0, y0, x1, y1 = b.x0, b.y0, b.x1, b.y1
        if "l" in zone:
            x0 = min(x0 + dx, x1 - minimum)
        if "r" in zone:
            x1 = max(x1 + dx, x0 + minimum)
        if "t" in zone:
            y1 = max(y1 + dy, y0 + minimum)
        if "b" in zone:
            y0 = min(y0 + dy, y1 - minimum)
        if is_ring(self.target):  # a circle grows from its centre and stays round
            side = max(x1 - x0 if "l" in zone or "r" in zone else 0,
                       y1 - y0 if "t" in zone or "b" in zone else 0, minimum)
            cx, cy = (b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2
            return mtransforms.Bbox.from_extents(cx - side / 2, cy - side / 2,
                                                 cx + side / 2, cy + side / 2)
        return mtransforms.Bbox.from_extents(x0, y0, x1, y1)

    def _on_move(self, event) -> None:
        if event.x is None:
            return
        d = self._drag
        if d is None:
            self._hover_cursor(event)
            return
        if not d["active"]:
            if abs(event.x - d["x"]) + abs(event.y - d["y"]) < DRAG_START_PX * self._dpr():
                return
            d["active"] = True
        self.redraw(self._new_box(event))

    def _hover_cursor(self, event) -> None:
        if self.w.annotator.tool or getattr(self.w.nav_toolbar.mode, "name", "") not in ("", "NONE"):
            return
        zone = self.handle_at(event.x, event.y)
        if zone:
            self.w.canvas.setCursor(_CURSORS[zone])
            return
        box = self.bbox(self.target) if self.movable(self.target) else None
        if box is not None and box.contains(event.x, event.y):
            self.w.canvas.setCursor(Qt.CursorShape.SizeAllCursor)
        else:
            self.w.canvas.setCursor(Qt.CursorShape.ArrowCursor)

    def _on_release(self, event) -> None:
        d, self._drag = self._drag, None
        if d is None or not d["active"] or event.x is None:
            return
        new = self._new_box(event, d)
        if self.apply(self.target, d["box"], new, resized=d["mode"] == "resize", zone=d.get("zone", "")):
            self.w.render()

    # -- applying a move / resize to the spec ---------------------------------

    def apply(self, target: str, old, new, resized: bool = False, zone: str = "") -> bool:
        """Store the element's new box (display pixels) in the spec."""
        fig, s, el = self.fig, self.spec.style, self.spec.elements
        to_fig = fig.transFigure.inverted()
        pt = 72.0 / fig.dpi  # display pixels -> points
        scale = new.height / old.height if old.height > 0 else 1.0
        ax = self._ax()
        if target == "plot_area":
            (l, b), (r, t) = to_fig.transform([(new.x0, new.y0), (new.x1, new.y1)])
            s.plot_rect = [round(float(v), 4) for v in (l, b, r - l, t - b)]
            return True
        if target in ("title", "axis_title_x", "axis_title_y"):
            cx, cy = to_fig.transform(((new.x0 + new.x1) / 2, (new.y0 + new.y1) / 2))
            xy = [round(float(cx), 4), round(float(cy), 4)]
            current = self._text_size(target)
            if target == "title":
                s.title_xy = xy
                if resized:
                    s.title_size = round(max(4.0, current * scale), 1)
            else:
                which = "x" if target == "axis_title_x" else "y"
                if resized:  # a rotated title grows with its width
                    ratio = (new.width / old.width if which == "y" else scale) if old.width else 1.0
                    setattr(s, f"{which}label_size", round(max(4.0, current * ratio), 1))
                setattr(s, f"{which}label_xy", xy)
            return True
        if target == "legend":
            x, y = to_fig.transform((new.x0, new.y1))
            el.legend_xy = [round(float(x), 4), round(float(y), 4)]
            if resized:
                leg = ax.get_legend()
                size = leg.get_texts()[0].get_fontsize() if leg and leg.get_texts() else s.font_size
                el.legend_font_size = round(max(4.0, size * scale), 1)
            return True
        a = self._annotation(target)
        if a is None:
            return False
        trans = self._trans(a)
        if is_ring(target):
            # the marker's box includes its line: the circle's size is what is inside
            a.ring_size = round(max(1.0, max(new.width, new.height) * pt - a.ring_width), 1)
            return True
        if a.kind == "point":
            px, py = trans.transform((a.x, a.y))
            a.dx, a.dy = (new.x0 - px) * pt, (new.y1 - py) * pt
            if resized:
                if any(z in zone for z in "lr"):
                    a.box_width = new.width * pt
                if any(z in zone for z in "tb"):
                    a.box_height = new.height * pt
            return True
        if a.kind == "text":
            x_disp, y_disp = new.x0, new.y1
            if ax.get_window_extent().contains(x_disp, y_disp):
                a.coords = "data"
                a.x, a.y = (float(v) for v in ax.transData.inverted().transform((x_disp, y_disp)))
            else:
                a.coords = "figure"
                a.x, a.y = (float(v) for v in to_fig.transform((x_disp, y_disp)))
            if resized:
                if any(z in zone for z in "lr") or not a.box_width:
                    a.box_width = new.width * pt
                if any(z in zone for z in "tb"):
                    a.box_height = new.height * pt
            return True
        if a.kind == "stroke" and a.points:
            disp = trans.transform(a.points)
            sx = new.width / old.width if old.width else 1.0
            sy = new.height / old.height if old.height else 1.0
            disp[:, 0] = new.x0 + (disp[:, 0] - old.x0) * sx
            disp[:, 1] = new.y0 + (disp[:, 1] - old.y0) * sy
            a.points = [[float(x), float(y)] for x, y in trans.inverted().transform(disp)]
            return True
        return False

    def _text_size(self, target: str) -> float:
        ax = self._ax()
        for t in (*ax.texts, ax.title, ax.xaxis.label, ax.yaxis.label):
            if t.get_gid() == target:
                return float(t.get_fontsize())
        return self.spec.style.font_size

    # -- reset ------------------------------------------------------------------

    def has_custom_layout(self, target: str | None) -> bool:
        s, el = self.spec.style, self.spec.elements
        a = self._annotation(target) if target else None
        return bool(
            (target == "title" and (s.title_xy or s.title_size))
            or (target == "axis_title_x" and (s.xlabel_xy or s.xlabel_size))
            or (target == "axis_title_y" and (s.ylabel_xy or s.ylabel_size))
            or (target == "legend" and (el.legend_xy or el.legend_font_size))
            or (target == "plot_area" and s.plot_rect)
            or (a is not None and is_ring(target) and a.ring_size is not None)
            or (a is not None and not is_ring(target) and a.kind == "point" and (a.dx is not None or a.box_width or a.box_height)))

    def fit_to_figure(self) -> None:
        """Fit the chart back inside the figure ("Fit to Figure").

        The plot area goes back to automatic size, and any dragged title, axis
        title or legend that sticks out of the figure is pulled back inside it.
        The layout then makes room around the moved titles again.
        """
        s, el = self.spec.style, self.spec.elements
        s.plot_rect = None
        self.w.render()
        fig = self.fig.bbox
        pad = 2.0 * self.fig.dpi / 72.0
        moved = [t for t, xy in (("title", s.title_xy), ("axis_title_x", s.xlabel_xy),
                                 ("axis_title_y", s.ylabel_xy), ("legend", el.legend_xy)) if xy]
        changed = False
        for target in moved:
            box = self.bbox(target)
            if box is None:
                continue
            dx = dy = 0.0
            if box.width + 2 * pad < fig.width:
                dx = max(0.0, fig.x0 + pad - box.x0) or min(0.0, fig.x1 - pad - box.x1)
            if box.height + 2 * pad < fig.height:
                dy = max(0.0, fig.y0 + pad - box.y0) or min(0.0, fig.y1 - pad - box.y1)
            if dx or dy:
                self.apply(target, box, box.translated(dx, dy))
                changed = True
        if changed:
            self.w.render()

    def reset_layout(self, target: str) -> None:
        """Put a moved/resized element back where the chart would place it."""
        s, el = self.spec.style, self.spec.elements
        if target == "title":
            s.title_xy, s.title_size = None, None
        elif target == "axis_title_x":
            s.xlabel_xy, s.xlabel_size = None, None
        elif target == "axis_title_y":
            s.ylabel_xy, s.ylabel_size = None, None
        elif target == "legend":
            el.legend_xy, el.legend_font_size = None, None
        elif target == "plot_area":
            s.plot_rect = None
        elif is_ring(target):
            a = self._annotation(target)
            if a is not None:
                a.ring_size = None
        else:
            a = self._annotation(target)
            if a is not None and a.kind == "point":
                a.dx = a.dy = a.box_width = a.box_height = None
        self.w.render()
