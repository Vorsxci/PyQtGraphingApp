"""Curve fitting beyond Excel's trendlines: nonlinear models, a user's own
equation, 95% confidence bands, and peak deconvolution (Gaussian,
Lorentzian, Voigt). Qt-free; uses SciPy.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field

import numpy as np

#: Nonlinear models: key -> (label, parameter names, equation template, function)
MODELS: dict[str, tuple[str, tuple[str, ...], str]] = {
    "gaussian": ("Gaussian", ("A", "x0", "σ", "y0"), "y = A·exp(−(x−x0)²/2σ²) + y0"),
    "lorentzian": ("Lorentzian", ("A", "x0", "γ", "y0"), "y = A·γ²/((x−x0)² + γ²) + y0"),
    "sigmoid": ("Sigmoid (4-parameter logistic)", ("bottom", "top", "x50", "slope"),
                "y = bottom + (top − bottom)/(1 + exp((x50 − x)/slope))"),
    "exp_decay": ("Exponential decay with offset", ("A", "τ", "y0"), "y = A·exp(−x/τ) + y0"),
    "exp_rise": ("Exponential rise to maximum", ("A", "k", "y0"), "y = y0 + A·(1 − exp(−k·x))"),
    "michaelis_menten": ("Michaelis-Menten", ("Vmax", "Km"), "y = Vmax·x/(Km + x)"),
    "custom": ("Custom equation", (), "y = f(x)"),
}

#: Functions allowed in a custom equation, besides x, parameters and numbers.
SAFE_FUNCS = {
    "exp": np.exp, "log": np.log, "ln": np.log, "log10": np.log10, "sqrt": np.sqrt,
    "sin": np.sin, "cos": np.cos, "tan": np.tan, "abs": np.abs, "tanh": np.tanh,
    "pi": np.pi, "e": np.e,
}


def _model_func(kind: str):
    if kind == "gaussian":
        return lambda x, a, x0, s, y0: a * np.exp(-((x - x0) ** 2) / (2 * s ** 2)) + y0
    if kind == "lorentzian":
        return lambda x, a, x0, g, y0: a * g ** 2 / ((x - x0) ** 2 + g ** 2) + y0
    if kind == "sigmoid":
        return lambda x, lo, hi, x50, k: lo + (hi - lo) / (1 + np.exp((x50 - x) / k))
    if kind == "exp_decay":
        return lambda x, a, tau, y0: a * np.exp(-x / tau) + y0
    if kind == "exp_rise":
        return lambda x, a, k, y0: y0 + a * (1 - np.exp(-k * x))
    if kind == "michaelis_menten":
        return lambda x, vmax, km: vmax * x / (km + x)
    raise ValueError(f"Unknown model '{kind}'.")


def _dose_like(x: np.ndarray) -> bool:
    """All positive and spread over more than ~1.5 decades (a dose series)."""
    return len(x) > 0 and bool(np.all(x > 0)) and float(x.max() / x.min()) > 30


def _hill_log(x, lo, hi, log_x50, k):
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        return lo + (hi - lo) / (1 + 10 ** ((log_x50 - np.log10(x)) * k))


def _initial_guess(kind: str, x: np.ndarray, y: np.ndarray) -> list[float]:
    span_x = float(np.ptp(x)) or 1.0
    lo, hi = float(np.min(y)), float(np.max(y))
    if kind in ("gaussian", "lorentzian"):
        return [hi - lo, float(x[np.argmax(y)]), span_x / 6, lo]
    if kind == "sigmoid":
        mid = (lo + hi) / 2
        x50 = float(x[np.argmin(np.abs(y - mid))])
        rising = np.corrcoef(x, y)[0, 1] >= 0 if len(x) > 2 else True
        return [lo, hi, x50, (span_x / 10) * (1 if rising else -1)] if rising else [hi, lo, x50, span_x / 10]
    if kind == "exp_decay":
        return [float(y[np.argmin(x)] - y[np.argmax(x)]), span_x / 3, float(y[np.argmax(x)])]
    if kind == "exp_rise":
        return [hi - lo, 3.0 / span_x, lo]
    if kind == "michaelis_menten":
        return [hi, float(np.median(x)) or 1.0]
    return []


# -- custom equations ------------------------------------------------------------------


def parse_equation(expr: str) -> tuple[ast.Expression, list[str]]:
    """Check a custom equation such as ``a*exp(-b*x) + c`` and return its
    parsed form and parameter names (every name other than x and the allowed
    functions), in order of appearance. Raises ValueError if it is unsafe."""
    text = expr.split("=", 1)[1] if "=" in expr else expr
    text = text.replace("^", "**").strip()
    if not text:
        raise ValueError("Type an equation, e.g. a*exp(-b*x) + c")
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"Could not read the equation: {exc.msg}") from None
    found: list[tuple[int, str]] = []
    allowed = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Call, ast.Name, ast.Load,
               ast.Constant, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.USub,
               ast.UAdd, ast.Mod)
    for node in ast.walk(tree):
        if not isinstance(node, allowed):
            raise ValueError(f"Not allowed in an equation: {type(node).__name__}")
        if isinstance(node, ast.Call) and not (isinstance(node.func, ast.Name)
                                               and node.func.id in SAFE_FUNCS):
            raise ValueError("Only exp, log, ln, log10, sqrt, sin, cos, tan, tanh and abs "
                             "can be used as functions.")
        if isinstance(node, ast.Constant) and not isinstance(node.value, (int, float)):
            raise ValueError("Only numbers can be used as constants.")
        if isinstance(node, ast.Name) and node.id != "x" and node.id not in SAFE_FUNCS:
            found.append((node.col_offset, node.id))
    params = list(dict.fromkeys(name for _, name in sorted(found)))  # as written
    if not params:
        raise ValueError("The equation needs at least one parameter to fit (e.g. a, b).")
    return tree, params


def _custom_func(expr: str):
    tree, params = parse_equation(expr)
    code = compile(tree, "<equation>", "eval")

    def f(x, *p):
        env = dict(SAFE_FUNCS)
        env.update(zip(params, p))
        env["x"] = x
        with np.errstate(all="ignore"):
            return eval(code, {"__builtins__": {}}, env) * np.ones_like(x)  # noqa: S307 - checked AST
    return f, params


# -- results -----------------------------------------------------------------------------


@dataclass
class FitResult:
    x: np.ndarray
    y: np.ndarray
    equation: str
    r2: float | None
    lower: np.ndarray | None = None  # confidence band
    upper: np.ndarray | None = None
    params: dict[str, float] = field(default_factory=dict)
    errors: dict[str, float] = field(default_factory=dict)  # standard errors


def fit_grid(x: np.ndarray, n_points: int = 200) -> np.ndarray:
    """Where to draw a fitted curve: evenly spaced, or evenly on a log scale when
    X spans more than two decades (so it stays smooth on a log axis)."""
    lo, hi = float(np.min(x)), float(np.max(x))
    if lo > 0 and hi / lo > 100:
        return np.geomspace(lo, hi, n_points)
    return np.linspace(lo, hi, n_points)


def t_multiplier(dof: int, level: float = 0.95) -> float:
    from scipy import stats
    return float(stats.t.ppf(0.5 + level / 2, max(dof, 1)))


def linear_band(design: np.ndarray, design_line: np.ndarray, y: np.ndarray,
                level: float = 0.95) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Least squares y ~ design @ beta; returns (fit on the line, lower, upper) of
    the confidence band of the mean."""
    beta, *_ = np.linalg.lstsq(design, y, rcond=None)
    resid = y - design @ beta
    dof = len(y) - design.shape[1]
    fit = design_line @ beta
    if dof <= 0:
        return fit, None, None
    s2 = float(resid @ resid) / dof
    cov = s2 * np.linalg.pinv(design.T @ design)
    se = np.sqrt(np.einsum("ij,jk,ik->i", design_line, cov, design_line))
    t = t_multiplier(dof, level)
    return fit, fit - t * se, fit + t * se


def fit_model(x: np.ndarray, y: np.ndarray, kind: str, expr: str | None = None,
              level: float = 0.95, n_points: int = 200) -> FitResult | None:
    """Nonlinear least squares (SciPy ``curve_fit``) with a confidence band from
    the parameter covariance (delta method). ``None`` if it does not converge."""
    from scipy.optimize import curve_fit

    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    if kind == "custom":
        f, names = _custom_func(expr or "")
        p0 = [1.0] * len(names)
        template = "y = " + (expr.split("=", 1)[1] if expr and "=" in expr else (expr or "")).strip()
    elif kind == "sigmoid" and _dose_like(x):
        # Doses spread over decades: the usual 4PL (Hill) form, fitted with log10(x50)
        # so the optimiser works on a sensible scale; reported as x50 below.
        f = _hill_log
        names = list(MODELS[kind][1])
        lo, hi = float(np.min(y)), float(np.max(y))
        t = np.log10(x)
        rising = len(x) < 3 or np.corrcoef(t, y)[0, 1] >= 0
        mid = float(t[np.argmin(np.abs(y - (lo + hi) / 2))])
        p0 = [lo, hi, mid, 1.0] if rising else [hi, lo, mid, 1.0]
        template = "y = bottom + (top − bottom)/(1 + (x50/x)^slope)"
    else:
        f = _model_func(kind)
        names = list(MODELS[kind][1])
        p0 = _initial_guess(kind, x, y)
        template = MODELS[kind][2]
    if len(x) <= len(p0):
        return None
    import warnings
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # no covariance -> simply no band
            popt, pcov = curve_fit(f, x, y, p0=p0, maxfev=20000)
    except (RuntimeError, ValueError, TypeError, FloatingPointError):
        return None
    pred = f(x, *popt)
    ss_res = float(np.sum((y - pred) ** 2))
    ss_tot = float(np.sum((y - y.mean()) ** 2))
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else None
    xl = fit_grid(x, n_points)
    yl = f(xl, *popt)
    lower = upper = None
    errs = {}
    if np.all(np.isfinite(pcov)):
        # gradient of the curve with respect to each parameter, numerically
        grads = []
        for i, p in enumerate(popt):
            h = 1e-6 * max(abs(p), 1e-3)
            pp = popt.copy()
            pp[i] = p + h
            grads.append((f(xl, *pp) - yl) / h)
        g = np.array(grads).T
        se = np.sqrt(np.maximum(np.einsum("ij,jk,ik->i", g, pcov, g), 0))
        t = t_multiplier(len(x) - len(popt), level)
        lower, upper = yl - t * se, yl + t * se
        errs = {n: float(np.sqrt(pcov[i, i])) for i, n in enumerate(names)}
    values = {n: float(v) for n, v in zip(names, popt)}
    if f is _hill_log:
        values["x50"] = float(10 ** popt[2])
        if "x50" in errs:
            errs["x50"] = values["x50"] * np.log(10) * errs["x50"]
    eq = template + "\n" + ", ".join(f"{n} = {v:.4g}" for n, v in values.items())
    return FitResult(xl, yl, eq, r2, lower, upper, values, errs)


# -- peak deconvolution -------------------------------------------------------------------

PEAK_SHAPES = {"gaussian": "Gaussian", "lorentzian": "Lorentzian", "voigt": "Voigt"}


@dataclass
class Peak:
    center: float
    height: float
    fwhm: float
    area: float
    y: np.ndarray  # this peak alone, on the fit grid (baseline added)


@dataclass
class PeakFit:
    x: np.ndarray
    envelope: np.ndarray
    baseline: np.ndarray
    peaks: list[Peak]
    r2: float | None


def _shape(shape: str, x, center, amp, w, w2=None):
    """Peak of height ``amp`` (Gaussian/Lorentzian) or area-scaled Voigt."""
    if shape == "gaussian":
        return amp * np.exp(-((x - center) ** 2) / (2 * w ** 2))
    if shape == "lorentzian":
        return amp * w ** 2 / ((x - center) ** 2 + w ** 2)
    from scipy.special import voigt_profile
    peak = voigt_profile(x - center, abs(w), abs(w2 if w2 is not None else w))
    top = voigt_profile(0.0, abs(w), abs(w2 if w2 is not None else w))
    return amp * peak / (top or 1.0)


def _fwhm(shape: str, w: float, w2: float | None) -> float:
    if shape == "gaussian":
        return 2.3548 * abs(w)
    if shape == "lorentzian":
        return 2 * abs(w)
    fg, fl = 2.3548 * abs(w), 2 * abs(w2 or 0)
    return 0.5346 * fl + np.sqrt(0.2166 * fl ** 2 + fg ** 2)  # Olivero & Longbothum


def find_peak_guesses(x: np.ndarray, y: np.ndarray, count: int = 0) -> list[tuple[float, float, float]]:
    """(center, height above the minimum, rough width) of the most prominent peaks."""
    from scipy.signal import find_peaks, peak_widths

    # a light moving average and a minimum width keep single noisy points out
    win = 5 if len(y) >= 25 else 1
    smooth = np.convolve(np.pad(y, win // 2, mode="edge"), np.ones(win) / win, mode="valid")
    base = smooth - np.min(smooth)
    span = float(np.ptp(base)) or 1.0
    idx, props = find_peaks(base, prominence=span * 0.1, width=3 if len(y) >= 25 else None)
    if idx.size == 0:
        idx = np.array([int(np.argmax(base))])
        props = {"prominences": np.array([span])}
    order = np.argsort(props["prominences"])[::-1]
    keep = idx[order[: (count if count > 0 else 8)]]
    keep.sort()
    widths = peak_widths(base, keep, rel_height=0.5)[0]
    dx = float(np.median(np.diff(np.sort(x)))) if len(x) > 1 else 1.0
    return [(float(x[i]), float(base[i]), max(float(w) * dx / 2.3548, dx)) for i, w in zip(keep, widths)]


def fit_peaks(x: np.ndarray, y: np.ndarray, shape: str = "gaussian", count: int = 0,
              baseline: bool = True, n_points: int = 600, max_peaks: int = 8) -> PeakFit | None:
    """Fit a sum of peaks (plus a straight baseline) to a spectrum.

    ``count`` = 0 finds the number itself: it starts from the clear maxima and
    adds a peak where the fit misses most (e.g. a shoulder) while that makes
    the fit clearly better (Bayesian information criterion)."""
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    ok = np.isfinite(x) & np.isfinite(y)
    order = np.argsort(x[ok])
    x, y = x[ok][order], y[ok][order]
    if len(x) < 5:
        return None
    guesses = find_peak_guesses(x, y, count)
    best = _fit_sum(x, y, shape, guesses, baseline)
    if best is None:
        return None
    target = count if count > 0 else max_peaks
    while len(guesses) < target:
        popt, ssr = best
        resid = y - _peak_model(x, shape, len(guesses), baseline, x.min())(x, *popt)
        # look for where the fit misses over a peak-wide stretch, not a single noisy point
        width = float(np.median([g[2] for g in guesses])) if guesses else float(np.ptp(x)) / 20
        dx = float(np.median(np.diff(x)))
        win = max(3, int(round(width / dx)) | 1)
        smooth = np.convolve(resid, np.ones(win) / win, mode="same")
        k = int(np.argmax(smooth))
        if smooth[k] <= 0:
            break
        trial = guesses + [(float(x[k]), float(smooth[k]), width)]
        fitted = _fit_sum(x, y, shape, trial, baseline)
        if fitted is None:
            break
        n = len(x)
        per = 4 if shape == "voigt" else 3

        def bic(ss, m):
            return n * np.log(max(ss, 1e-300) / n) + (m * per + 2 * baseline) * np.log(n)
        if count == 0 and bic(fitted[1], len(trial)) > bic(ssr, len(guesses)) - 10:
            break  # one more peak does not explain the data clearly better
        guesses, best = trial, fitted
    popt, ssr = best
    return _peak_result(x, y, shape, len(guesses), baseline, popt, n_points)


def _peak_model(x_all, shape, n_peaks, baseline, x0):
    per = 4 if shape == "voigt" else 3

    def model(xx, *p):
        total = np.zeros_like(xx, dtype=float)
        for k in range(n_peaks):
            q = p[k * per:(k + 1) * per]
            total += _shape(shape, xx, q[0], q[1], q[2], q[3] if shape == "voigt" else None)
        if baseline:
            total += p[-2] + p[-1] * (xx - x0)
        return total
    return model


def _fit_sum(x, y, shape, guesses, baseline):
    from scipy.optimize import curve_fit

    p0, lo, hi = [], [], []
    span = float(np.ptp(x)) or 1.0
    # a peak narrower than the point spacing is noise, not a band
    min_w = max(float(np.median(np.diff(x))) if len(x) > 1 else 0.0, span * 1e-4)
    for c, a, w in guesses:
        p0 += [c, max(a, 1e-12), w] + ([w] if shape == "voigt" else [])
        lo += [x.min(), 0.0, min_w] + ([0.0] if shape == "voigt" else [])
        hi += [x.max(), np.inf, span] + ([span] if shape == "voigt" else [])
    if baseline:
        p0 += [float(np.min(y)), 0.0]
        lo += [-np.inf, -np.inf]
        hi += [np.inf, np.inf]
    p0 = np.clip(p0, lo, hi)
    model = _peak_model(x, shape, len(guesses), baseline, x.min())
    import warnings
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            popt, _ = curve_fit(model, x, y, p0=p0, bounds=(lo, hi), maxfev=40000)
    except (RuntimeError, ValueError):
        return None
    return popt, float(np.sum((y - model(x, *popt)) ** 2))


def _peak_result(x, y, shape, n_peaks, baseline, popt, n_points) -> PeakFit:
    per = 4 if shape == "voigt" else 3
    model = _peak_model(x, shape, n_peaks, baseline, x.min())
    xl = np.linspace(x.min(), x.max(), n_points)
    base_l = (popt[-2] + popt[-1] * (xl - x.min())) if baseline else np.zeros_like(xl)
    peaks = []
    for k in range(n_peaks):
        q = popt[k * per:(k + 1) * per]
        w2 = q[3] if shape == "voigt" else None
        comp = _shape(shape, xl, q[0], q[1], q[2], w2)
        area = float(np.trapezoid(comp, xl)) if hasattr(np, "trapezoid") else float(np.trapz(comp, xl))
        peaks.append(Peak(float(q[0]), float(q[1]), float(_fwhm(shape, q[2], w2)), area,
                          comp + base_l))
    peaks.sort(key=lambda p: p.center)
    pred = model(x, *popt)
    ss_res = float(np.sum((y - pred) ** 2))
    ss_tot = float(np.sum((y - y.mean()) ** 2))
    return PeakFit(xl, model(xl, *popt), base_l, peaks, 1 - ss_res / ss_tot if ss_tot > 0 else None)
