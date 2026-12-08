import json

from graphsuite.chart_spec import CHART_FAMILIES, ChartSpec, StyleOptions, default_variant


def test_round_trip_through_json():
    spec = ChartSpec(chart_family="Bar/Column", variant="Stacked Column", x="month",
                     y=["north", "south"], transforms={"aggregate": "sum"},
                     style=StyleOptions(title="Sales", font_size=12))
    spec.elements.legend = "bottom"
    spec.y_axis.minimum = 0
    spec.series_style("north").color = "#123456"
    again = ChartSpec.from_dict(json.loads(json.dumps(spec.to_dict())))
    assert again == spec
    assert again.series["north"].color == "#123456"


def test_from_dict_ignores_unknown_keys_and_accepts_single_y():
    spec = ChartSpec.from_dict({"y": "north", "future_field": 1, "style": {"title": "T", "bogus": 2}})
    assert spec.y == ["north"]
    assert spec.style.title == "T"


def test_validate_ok(wide_df):
    spec = ChartSpec(x="month", y=["north"])
    assert spec.validate(wide_df) == []


def test_validate_reports_problems(wide_df):
    spec = ChartSpec(chart_family="Line", variant="Clustered Column", x="nope", y=["month"])
    problems = " ".join(spec.validate(wide_df))
    assert "not a variant" in problems
    assert "'nope'" in problems
    assert "not numeric" in problems


def test_validate_requires_y():
    assert any("Y column" in p for p in ChartSpec(y=[]).validate())


def test_every_family_has_a_default_variant():
    for fam in CHART_FAMILIES:
        assert default_variant(fam) in CHART_FAMILIES[fam]


def test_summary_mentions_family_and_columns():
    s = ChartSpec(x="month", y=["north", "south"], transforms={"aggregate": "mean"}).summary()
    assert "Line" in s and "north, south" in s and "agg=mean" in s


def test_annotations_round_trip():
    from graphsuite.chart_spec import Annotation
    spec = ChartSpec(y=["a"])
    spec.annotations = [Annotation(kind="stroke", points=[[0, 1], [2, 3]], alpha=0.4),
                        Annotation(kind="text", text="hi", coords="figure")]
    again = ChartSpec.from_dict(json.loads(json.dumps(spec.to_dict())))
    assert again.annotations == spec.annotations
