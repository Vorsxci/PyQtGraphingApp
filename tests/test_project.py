import pandas as pd

from graphsuite.chart_spec import ChartSpec
from graphsuite.project import DatasetRecord, GraphDoc, Project, load_project, save_project


def test_round_trip_keeps_data_and_graphs(tmp_path, wide_df):
    spec = ChartSpec(dataset_key="sales", x="month", y=["north"]).to_dict()
    proj = Project([DatasetRecord("sales", "C:/data/sales.csv", wide_df)],
                   [GraphDoc("A", spec), GraphDoc("B", spec)], active_graph=1)
    path = save_project(tmp_path / "p.zip", proj)
    assert path.name == "p.pgs" and not (tmp_path / "p.pgs.tmp").exists()
    back = load_project(path)
    pd.testing.assert_frame_equal(back.datasets[0].df, wide_df)
    assert back.datasets[0].source == "C:/data/sales.csv"
    assert [g.name for g in back.graphs] == ["A", "B"] and back.active_graph == 1
    assert ChartSpec.from_dict(back.graphs[0].spec).y == ["north"]
