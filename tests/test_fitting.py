import numpy as np
import pandas as pd
import pytest

from graphsuite import fitting, plotter
from graphsuite.chart_spec import ChartSpec
from graphsuite.transforms import fit_trendline, prepare, smooth_curve

RNG = np.random.default_rng(0)


@pytest.mark.parametrize("kind,truth,f", [
    ("gaussian", {"x0": 5.0}, lambda x: 4 * np.exp(-((x - 5) ** 2) / 2) + 1),
    ("exp_decay", {"τ": 2.0}, lambda x: 3 * np.exp(-x / 2) + 1),
    ("sigmoid", {"x50": 5.0}, lambda x: 1 + 9 / (1 + np.exp((5 - x) / 0.8))),
    ("michaelis_menten", {"Km": 2.0}, lambda x: 10 * x / (2 + x)),
])
def test_nonlinear_models_recover_parameters(kind, truth, f):
    x = np.linspace(0.1, 10, 60)
    res = fitting.fit_model(x, f(x) + RNG.normal(0, 0.02, x.size), kind)
    for name, value in truth.items():
        assert res.params[name] == pytest.approx(value, rel=0.05)
    assert res.r2 > 0.99 and (res.lower < res.y).all() and (res.upper > res.y).all()


def test_custom_equation_and_safety():
    x = np.linspace(0, 5, 40)
    res = fitting.fit_model(x, 2 * np.exp(-1.5 * x) + 0.5, "custom", expr="y = a*exp(-b*x) + c")
    assert list(res.params) == ["a", "b", "c"]
    assert res.params["b"] == pytest.approx(1.5, rel=1e-3)
    assert fitting.parse_equation("k*x^2")[1] == ["k"]
    for bad in ("__import__('os')", "a.b*x", "open(x)", "'text'*a", ""):
        with pytest.raises(ValueError):
            fitting.parse_equation(bad)


def test_excel_trendlines_get_a_confidence_band():
    x = np.linspace(1, 10, 30)
    y = 2 * x + 1 + RNG.normal(0, 0.5, x.size)
    for kind in ("linear", "polynomial", "logarithmic", "exponential", "power"):
        tl = fit_trendline(x, np.abs(y), kind, confidence=True)
        assert tl.lower is not None and (tl.upper >= tl.lower).all(), kind
        assert fit_trendline(x, np.abs(y), kind).lower is None  # only when asked
    # the band is narrowest near the middle of the data, as it should be
    tl = fit_trendline(x, y, "linear", confidence=True)
    width = tl.upper - tl.lower
    assert width[len(width) // 2] < width[0] and width[len(width) // 2] < width[-1]


def test_peak_deconvolution_finds_overlapping_peaks():
    x = np.linspace(400, 700, 300)
    y = (50 * np.exp(-((x - 480) / 10) ** 2 / 2) + 30 * np.exp(-((x - 510) / 12) ** 2 / 2)
         + 20 * np.exp(-((x - 600) / 8) ** 2 / 2) + 5 + RNG.normal(0, 0.5, x.size))
    fit = fitting.fit_peaks(x, y, "gaussian")
    assert [round(p.center) for p in fit.peaks] == [480, 510, 600]
    assert fit.peaks[0].fwhm == pytest.approx(2.3548 * 10, rel=0.1)
    assert fit.r2 > 0.99
    assert len(fitting.fit_peaks(x, y, "voigt", count=2).peaks) == 2


def test_peak_fit_chart_draws_components_and_table():
    x = np.linspace(400, 700, 200)
    df = pd.DataFrame({"x": x, "y": 40 * np.exp(-((x - 500) / 15) ** 2 / 2) + 2})
    spec = ChartSpec(chart_family="X Y (Scatter)", variant="Peak Fit (Deconvolution)", x="x", y=["y"])
    ax = plotter.render(df, spec).axes[0]
    assert any(t.get_gid() == "peak_table" and "500" in t.get_text() for t in ax.texts)
    assert any(c.get_gid() == "trendline:y" for c in ax.collections)  # shaded peak


def test_ci95_asymmetric_and_x_errors():
    df = pd.DataFrame({"t": [1, 1, 1, 2, 2, 2], "y": [1.0, 2, 3, 4, 5, 6]})
    spec = ChartSpec(x="t", y=["y"], transforms={"aggregate": "mean"})
    spec.elements.error_bars = "ci95"
    d = prepare(df, spec)
    assert d.errors_plus["y"].tolist() == pytest.approx([2.4841, 2.4841], rel=1e-3)  # t(2) * sem
    df = pd.DataFrame({"t": [1.0, 2, 3], "y": [5.0, 6, 7], "up": [1.0, 1, 1], "down": [0.5, 0.5, 0.5],
                       "xe": [0.2, 0.2, 0.2]})
    spec = ChartSpec(chart_family="X Y (Scatter)", variant="Scatter", x="t", y=["y"])
    spec.elements.error_bars = "custom"
    st = spec.series_style("y")
    st.error_column, st.error_minus_column, st.x_error_column = "up", "down", "xe"
    d = prepare(df, spec)
    assert d.errors_plus["y"].tolist() == [1.0, 1, 1] and d.errors_minus["y"].tolist() == [0.5, 0.5, 0.5]
    assert d.x_errors["y"].tolist() == [0.2, 0.2, 0.2]
    ax = plotter.render(df, spec).axes[0]
    assert sum(1 for c in ax.collections if c.get_gid() == "errorbars:y") == 2  # vertical + horizontal


@pytest.mark.parametrize("method", ["cubic", "akima", "pchip", "bspline"])
def test_spline_methods(method):
    x = np.array([0.0, 1, 2, 3, 4, 5])
    y = np.array([0.0, 0, 1, 1, 0, 0])
    xs, ys = smooth_curve(x, y, method=method, amount=0 if method == "bspline" else 1)
    assert xs[0] == 0 and xs[-1] == 5 and len(xs) > 50
    if method == "pchip":
        assert ys.min() >= -1e-9 and ys.max() <= 1 + 1e-9  # never overshoots
    if method != "bspline":
        for xi, yi in zip(x, y):
            assert np.interp(xi, xs, ys) == pytest.approx(yi, abs=1e-6)


def test_sigmoid_on_doses_spanning_decades_uses_hill_form():
    x = np.repeat(np.logspace(-2, 2, 10), 3)
    y = 10 + 90 / (1 + (1.0 / x) ** 1.2) + np.random.default_rng(3).normal(0, 2, x.size)
    fit = fitting.fit_model(x, y, "sigmoid")
    assert fit is not None and "(x50/x)^slope" in fit.equation
    assert abs(fit.params["x50"] - 1.0) < 0.3 and fit.r2 > 0.95


def test_peak_fit_ignores_single_noisy_points():
    rng = np.random.default_rng(3)
    x = np.linspace(1000, 1800, 400)
    g = lambda c, h, w: h * np.exp(-(x - c) ** 2 / (2 * w ** 2))  # noqa: E731
    y = g(1350, 80, 25) + g(1420, 55, 30) + g(1590, 100, 20) + 0.01 * x + rng.normal(0, 2, x.size)
    res = fitting.fit_peaks(x, y, "gaussian")
    assert [round(p.center, -1) for p in res.peaks] == [1350, 1420, 1590]
