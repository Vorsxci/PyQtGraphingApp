"""Chart specification: a plain, Qt-free description of what to draw.

A :class:`ChartSpec` is the single contract between the GUI and the plot
engine. The GUI edits a spec; :func:`graphsuite.plotter.render` turns a
spec plus a DataFrame into a matplotlib ``Figure``. Because a spec is just a
dataclass that round-trips through ``dict``/JSON, it can also be saved as a
preset, diffed, or built by hand in a script.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from typing import Any

import pandas as pd

# ---------------------------------------------------------------------------
# Chart catalogue
# ---------------------------------------------------------------------------

#: Chart families and their variants, in menu order. Families listed here
#: but not yet in :data:`IMPLEMENTED_FAMILIES` are planned (see README).
CHART_FAMILIES: dict[str, list[str]] = {
    "Line": [
        "Line",
        "Line with Markers",
        "Step",
        "Stacked Area",
    ],
    "Bar/Column": [
        "Clustered Column",
        "Stacked Column",
        "100% Stacked Column",
        "Clustered Bar",
        "Stacked Bar",
        "100% Stacked Bar",
    ],
}

#: Families the plotter can draw today.
IMPLEMENTED_FAMILIES: tuple[str, ...] = ("Line", "Bar/Column")

#: Aggregations understood by :mod:`graphsuite.transforms`.
AGGREGATIONS: tuple[str, ...] = ("none", "mean", "median", "sum", "min", "max", "count", "std")

#: Error-bar sources available when aggregating.
ERROR_BARS: tuple[str, ...] = ("none", "std", "sem")


def variants_for(family: str) -> list[str]:
    """Return the variants of ``family`` (raises ``KeyError`` if unknown)."""
    return list(CHART_FAMILIES[family])


def default_variant(family: str) -> str:
    return CHART_FAMILIES[family][0]


# ---------------------------------------------------------------------------
# Spec dataclasses
# ---------------------------------------------------------------------------


@dataclass
class StyleOptions:
    """Labels and look of the figure."""

    title: str = ""
    xlabel: str = ""  # empty -> use the X column name
    ylabel: str = ""  # empty -> use the Y column name(s)
    legend: bool = True
    legend_loc: str = "best"
    grid: bool = True
    font_size: float = 10.0
    line_width: float = 1.8
    marker_size: float = 5.0
    bar_width: float = 0.8  # fraction of the category slot
    palette: str = "okabe-ito"
    figure_width_in: float = 6.4
    figure_height_in: float = 4.0
    dpi: int = 150


@dataclass
class ChartSpec:
    """Everything needed to draw one chart, independent of any GUI."""

    chart_family: str = "Line"
    variant: str = "Line"
    dataset_key: str | None = None
    x: str | None = None
    y: list[str] = field(default_factory=list)
    group: str | None = None
    z: str | None = None  # reserved for Surface / colour encodings
    secondary_y: list[str] = field(default_factory=list)  # reserved for Y2 axis
    transforms: dict[str, Any] = field(default_factory=dict)
    overlays: list[dict[str, Any]] = field(default_factory=list)  # reserved
    style: StyleOptions = field(default_factory=StyleOptions)

    # -- serialisation -----------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ChartSpec":
        known = {f.name for f in fields(cls)}
        kwargs = {k: v for k, v in data.items() if k in known}
        style = kwargs.get("style")
        if isinstance(style, dict):
            style_known = {f.name for f in fields(StyleOptions)}
            kwargs["style"] = StyleOptions(**{k: v for k, v in style.items() if k in style_known})
        if isinstance(kwargs.get("y"), str):
            kwargs["y"] = [kwargs["y"]]
        return cls(**kwargs)

    # -- validation --------------------------------------------------------

    def validate(self, df: pd.DataFrame | None = None) -> list[str]:
        """Return a list of human-readable problems (empty list = OK)."""
        problems: list[str] = []
        if self.chart_family not in CHART_FAMILIES:
            problems.append(f"Unknown chart family '{self.chart_family}'.")
        elif self.variant not in CHART_FAMILIES[self.chart_family]:
            problems.append(f"'{self.variant}' is not a variant of {self.chart_family}.")
        elif self.chart_family not in IMPLEMENTED_FAMILIES:
            problems.append(f"{self.chart_family} charts are not implemented yet.")

        if not self.y:
            problems.append("Choose at least one Y column.")
        if self.group and len(self.y) > 1:
            problems.append("Use either a Group column or several Y columns, not both.")

        agg = self.transforms.get("aggregate", "none")
        if agg not in AGGREGATIONS:
            problems.append(f"Unknown aggregation '{agg}'.")
        err = self.transforms.get("error_bars", "none")
        if err not in ERROR_BARS:
            problems.append(f"Unknown error-bar source '{err}'.")

        if df is not None:
            cols = set(map(str, df.columns))
            for label, col in [("X", self.x), ("Group", self.group), ("Z", self.z)]:
                if col and col not in cols:
                    problems.append(f"{label} column '{col}' is not in the dataset.")
            for col in [*self.y, *self.secondary_y]:
                if col not in cols:
                    problems.append(f"Y column '{col}' is not in the dataset.")
                elif agg != "count" and not pd.api.types.is_numeric_dtype(df[col]):
                    problems.append(f"Y column '{col}' is not numeric.")
        return problems

    def summary(self) -> str:
        """Short one-line description for the status bar."""
        ys = ", ".join(self.y) if self.y else "—"
        parts = [f"{self.chart_family} › {self.variant}", f"x={self.x or 'index'}", f"y={ys}"]
        if self.group:
            parts.append(f"group={self.group}")
        agg = self.transforms.get("aggregate", "none")
        if agg != "none":
            parts.append(f"agg={agg}")
        return " | ".join(parts)
