"""Graphs with series from several files (graphsuite.sources), without Qt."""

import numpy as np
import pandas as pd
from matplotlib.figure import Figure

from graphsuite import plotter
from graphsuite.chart_spec import ChartSpec
from graphsuite.sources import (
    drop_dataset,
    graph_frame,
    legend_suffix,
    link_error_columns,
    tagged,
    untag,
)
from graphsuite.transforms import prepare


def _frames():
    a = pd.DataFrame({"Time": [0, 10, 20, 30], "S1": [1.0, 2.0, 3.0, 4.0]})
    # another instrument run: other X points, its own column names
    b = pd.DataFrame({"t (min)": [5, 15, 25], "S1": [9.0, 8.0, 7.0], "S1 stdev": [0.1, 0.2, 0.3]})
    return {"run_a": a, "run_b": b}


def _spec(**kw):
    spec = ChartSpec(chart_family="X Y (Scatter)", variant="Scatter with Straight Lines",
                     dataset_key="run_a", x="Time", y=["S1", tagged("S1", "run_b")], **kw)
    spec.extra_datasets["run_b"] = "t (min)"
    return spec


def test_single_file_frame_is_unchanged():
    frames = _frames()
    spec = ChartSpec(dataset_key="run_a", x="Time", y=["S1"])
    assert graph_frame(frames, spec) is frames["run_a"]
    assert graph_frame(frames, ChartSpec(dataset_key="gone")) is None


def test_each_file_keeps_its_own_x_values():
    spec = _spec()
    df = graph_frame(_frames(), spec)
    assert len(df) == 7 and "S1 (run_b)" in df and "S1 stdev (run_b)" in df
    data = prepare(df, spec)
    a = data.values["S1"].dropna()
    b = data.values["S1 (run_b)"].dropna()
    assert list(a.index) == [0, 10, 20, 30] and list(a) == [1, 2, 3, 4]
    assert list(b.index) == [5, 15, 25] and list(b) == [9, 8, 7]
    assert data.multi_source


def test_draws_both_lines_with_file_names_in_the_legend():
    spec = _spec()
    spec.variant = "Scatter with Smooth Lines"
    spec.transforms["sort_x"] = True  # interleaves the files' rows: lines must not break
    fig = Figure()
    plotter.draw(fig, graph_frame(_frames(), spec), spec)
    ax = fig.axes[0]
    lines = {ln.get_gid(): ln for ln in ax.lines if ln.get_gid()}
    xb = lines["series:S1 (run_b)"].get_xdata()
    assert np.isfinite(xb).all() and xb.min() == 5 and xb.max() == 25 and len(xb) > 3
    labels = [t.get_text() for t in ax.get_legend().get_texts()]
    assert labels == ["S1 (run_a)", "S1 (run_b)"]
    assert legend_suffix(ChartSpec(dataset_key="run_a", y=["S1"]), "S1") == ""


def test_other_files_error_columns_link_and_draw():
    frames = _frames()
    spec = _spec()
    link_error_columns(spec, "run_b", frames["run_b"])
    assert spec.series[tagged("S1", "run_b")].error_column == "S1 stdev (run_b)"
    spec.elements.error_bars = "custom"
    data = prepare(graph_frame(frames, spec), spec)
    assert list(data.errors_plus["S1 (run_b)"].dropna()) == [0.1, 0.2, 0.3]


def test_row_number_x_counts_per_file():
    spec = _spec()
    spec.x = None
    spec.extra_datasets["run_b"] = None
    data = prepare(graph_frame(_frames(), spec), spec)
    assert list(data.values["S1 (run_b)"].dropna().index) == [1, 2, 3]
    assert list(data.values["S1"].dropna().index) == [1, 2, 3, 4]


def test_shared_categories_line_up_in_bar_charts():
    frames = {"a": pd.DataFrame({"sample": ["x", "y"], "v": [1.0, 2.0]}),
              "b": pd.DataFrame({"name": ["y", "x", "z"], "v": [5.0, 4.0, 6.0]})}
    spec = ChartSpec(chart_family="Bar/Column", variant="Clustered Column", dataset_key="a",
                     x="sample", y=["v", "v (b)"], extra_datasets={"b": "name"})
    data = prepare(graph_frame(frames, spec), spec)
    assert list(data.values.index) == ["x", "y", "z"]
    assert list(data.values["v (b)"]) == [4.0, 5.0, 6.0]
    plotter.draw(Figure(), graph_frame(frames, spec), spec)


def test_untag_drop_and_old_specs():
    spec = _spec()
    assert untag("S1 (run_b)", spec) == ("run_b", "S1") and untag("S1", spec) == (None, "S1")
    spec.secondary_y = ["S1 (run_b)"]
    drop_dataset(spec, "run_b")
    assert spec.y == ["S1"] and spec.secondary_y == [] and spec.extra_datasets == {}
    old = _spec().to_dict()
    del old["extra_datasets"]  # project saved before 0.31
    assert ChartSpec.from_dict(old).extra_datasets == {}
    assert ChartSpec.from_dict(_spec().to_dict()).extra_datasets == {"run_b": "t (min)"}
