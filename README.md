# Graph Suite

A desktop app for making publication-quality charts from CSV files, built on
**PyQt6** and **matplotlib**. Prepare your data in Excel (or anything else),
save it as CSV, and use Graph Suite to map columns, pick a chart family and
variant, style it, and export PNG / SVG / PDF.

![Clustered column chart](docs/screenshot-bar.png)

## Run it

Requires Python 3.10+.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m graphsuite               # or: python -m graphsuite examples/monthly_sales.csv
```

`pip install -e .` also works and adds a `graphsuite` command.

## Windows app (GraphSuite.exe)

To run Graph Suite like any other Windows program, with no terminal:

1. Install Python 3.10+ from [python.org](https://www.python.org/downloads/) (only needed to build).
2. Double-click **`build_exe.bat`** in the app folder. The first build takes a
   few minutes: it creates `.venv`, installs the dependencies plus
   PyInstaller, and builds the app.
3. Open **`dist\GraphSuite\`** and double-click **`GraphSuite.exe`**.

From there:

- **Pin to taskbar**: start the exe, right-click its taskbar icon, *Pin to taskbar*.
- **Start menu**: right-click the exe, *Pin to Start*.
- **Desktop shortcut**: right-click the exe, *Show more options* (Windows 11), *Send to* > *Desktop (create shortcut)*.
- **Open a CSV directly**: drag a `.csv` onto the exe or its shortcut, or use *Open with* > *Choose another app* > browse to `GraphSuite.exe`.

Keep the whole `dist\GraphSuite` folder together (the exe needs its
`_internal` folder) and point shortcuts at the exe inside it. You can move or
copy that folder anywhere, e.g. `C:\Apps\GraphSuite`, before making shortcuts.
After pulling new code, run `build_exe.bat` again; existing shortcuts and pins
keep working because the exe path stays the same.

Prefer one single file? Run `build_exe.bat onefile` in a terminal to get
`dist\GraphSuite.exe`. It is easier to move around but starts a few seconds
slower, because it unpacks itself on every launch.

Every push and pull request also builds the exe on GitHub (the *Windows exe*
workflow); the zipped `dist\GraphSuite` folder can be downloaded from the run's
*Artifacts* section if you'd rather not build it yourself.

The icon lives in `graphsuite/resources/`; `python packaging/make_icon.py` regenerates it.

### Using the app

| Action | How |
| --- | --- |
| Open one or more CSVs | **Open CSV…** or `Ctrl+O` (comma, semicolon and tab files are detected automatically) |
| Reload the current file after editing it in Excel | **Reload** or `F5` |
| Choose the chart | **Chart** family and variant drop-downs in the top bar |
| Map data | Left panel: X column, one or more Y columns (Ctrl/Shift-click), optional *Group by* column for long-format data |
| Aggregate repeated X values | *Aggregate per X*: mean, median, sum, min, max, count, std; add *Error bars* (std or SEM) |
| Style | Title, axis labels, palette, font size, line width, legend, grid |
| Zoom / pan | matplotlib toolbar above the chart |
| Export | **Export…** or `Ctrl+E` → PNG (300 dpi), SVG (editable text) or PDF (embedded fonts) |

Untick **Live update** for big files and press **Render** when ready.

Two sample files live in `examples/`: `monthly_sales.csv` (wide format, one
column per series) and `long_format_experiment.csv` (long format: group by
`condition`, aggregate with mean + SEM).

![Grouped line chart with SEM bands](docs/screenshot-line.png)

## Chart types available now

- **Line**: Line, Line with Markers, Step, Stacked Area
- **Bar/Column**: Clustered, Stacked and 100% Stacked, each as Column (vertical) or Bar (horizontal)

Planned next: hover-cascading chart menus, Pie, Scatter, Histogram, Surface,
secondary Y axis, rolling statistics and outlier detection (z-score / IQR).

## Architecture

The plotting core never imports Qt, so every chart can also be produced from
a script or a test:

```python
from graphsuite.chart_spec import ChartSpec
from graphsuite.data_loader import load_csv
from graphsuite import plotter

df = load_csv("examples/monthly_sales.csv")
spec = ChartSpec(chart_family="Bar/Column", variant="Stacked Column",
                 x="month", y=["north", "south", "east", "west"])
spec.style.title = "Monthly sales"
plotter.export(df, spec, "sales.svg")
```

| Module | Role | Qt? |
| --- | --- | --- |
| `graphsuite/chart_spec.py` | `ChartSpec` / `StyleOptions` dataclasses, chart catalogue, validation, JSON round-trip | no |
| `graphsuite/data_loader.py` | CSV loading, named dataset registry, reload, recent files | no |
| `graphsuite/transforms.py` | Shapes data for plotting: grouping, aggregation, error values, % of total | no |
| `graphsuite/plotter.py` | `render(df, spec) -> Figure`, `draw(fig, df, spec)`, `export(...)`, publication style | no |
| `graphsuite/main_window.py` | Window: top bar, left inspector, canvas + toolbar, status bar | yes |
| `graphsuite/app.py` | Entry point, app icon, error dialog | yes |
| `packaging/` | PyInstaller spec, launcher script, icon generator (`build_exe.bat` drives them) | n/a |

## Tests

```bash
pip install pytest
pytest
```

The window smoke tests run headless (`QT_QPA_PLATFORM=offscreen` is set in
`tests/conftest.py`) and are skipped if PyQt6 is not installed.
