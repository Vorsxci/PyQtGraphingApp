# PubliGraph Studio

PubliGraph Studio is a desktop application for turning CSV data into
publication-quality charts. It pairs a familiar, Excel-style editing workflow
with a **matplotlib** rendering engine inside a **PyQt6** interface, so what you
see on screen is exactly what you export.

![Main window with the Format pane](docs/screenshot-format-pane.png)

## Highlights

- **Over 30 chart types**, from line, scatter and bar charts to box plots,
  violins, ternary, polar, energy diagrams, heatmaps and 3D surfaces.
- **Excel-style editing**: click any chart element to format it, *Add Chart
  Element*, *Change Chart Type* with live previews of your own data.
- **Curve fitting and peak deconvolution** powered by SciPy.
- **CSV smart-select** that finds the data table inside messy instrument exports.
- **Figure composer** for multi-panel figures with layout templates and panel labels.
- **Projects** (`.pgs`) that keep data and every graph in one file. Source CSVs
  are never modified.
- Export to **PNG, JPG, SVG and PDF** at any resolution.
- English, Japanese and Simplified Chinese interface; light and dark themes.

## Installation

### Windows installer (recommended)

1. Open the [latest release](https://github.com/Vorsxci/PyQtGraphingApp/releases/latest).
2. Download and run **`PubliGraphStudio-Setup-X.Y.Z.exe`**.

The installer needs no administrator rights. It installs for the current user,
adds a Start menu entry and an uninstaller, and can associate `.pgs` project
files with the app. Because the installer is not code-signed, Windows
SmartScreen may show a warning: choose *More info* > *Run anyway*.

The app checks for new versions at startup and offers to install them.
Settings, recent files and AutoRecover backups are kept across updates.
A portable zip is also attached to every release.

### From source

Requires Python 3.10 or newer.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m graphsuite               # optionally pass a file: python -m graphsuite examples/monthly_sales.csv
```

`pip install -e .` also works and adds a `graphsuite` command.

## Getting started

1. **Open data**: *Open Data…* (`Ctrl+O`) opens CSV files, Excel workbooks
   (`.xlsx`, `.xlsm`, `.xls`) and Andor `.sif` files, or paste cells from Excel
   into a new table.
2. **Map columns**: in the left panel choose the X column and one or more series.
   An optional *Group by* column handles long-format data.
3. **Pick a chart**: *Change Chart Type…* (`Ctrl+T`) previews every variant with your data. With large data the previews are quick sketches (the first 8 series, a few hundred points that keep every peak); the chart itself always draws everything.
4. **Style it**: click any part of the chart to open its options in the Format
   pane (`Ctrl+1`), or use *Add Chart Element* for titles, legends, error bars,
   gridlines and trendlines.
5. **Export**: *Export…* (`Ctrl+E`) to PNG, JPG, SVG or PDF, or `Ctrl+C` to copy
   the graph as a picture for PowerPoint, Word or email.

The workspace has three sheets, selected with the tabs along the bottom:
**Data** (an editable table), **Graph** (the chart editor, with one sub-tab per
graph) and **Figure** (a page for composing multi-panel figures).

## CSV smart-select

Lab instruments such as plate readers, spectrophotometers and data loggers
often export CSV files that wrap the actual data in instrument settings, dates,
user names and notes. PubliGraph Studio handles these files automatically:

- The file is scanned for blocks that look like a table: a header row followed
  by mostly numeric rows with a consistent number of columns. Surrounding
  metadata is ignored.
- Comma, semicolon, tab and pipe delimiters are detected automatically.
- Kinetic time stamps such as `0:10:00` are converted to minutes, and
  overflow markers such as `OVRFLW` become empty values.
- If a file is not a plain table, an import window shows the raw file with the
  detected table highlighted. You can pick another table when the file holds
  several, or click a line to make it the header row.
- The chosen region is saved with the dataset, so *Reload* (`F5`) reads the same
  table again after the file changes.

*File › Import with Options…* opens the import window for any file.

![Import an instrument CSV](docs/screenshot-import.png)

**Error columns are linked automatically.** Columns such as `S1 stdev`, `S1_sd`
or `SEM S1` next to `S1` are attached to that series and can be shown with
*Add Chart Element › Error Bars › Custom (from columns)*.

## Working with data

- **Edit cells** directly, copy and paste to and from Excel, and insert, delete
  or rename rows and columns from the right-click menu. `Ctrl+Z` undoes data edits.
- **Functions**: select a target cell and choose *Add Function…* to compute the
  Average, Standard deviation, SEM, Median, Min, Max, Sum or Count of a range.
  Results stay live as the data changes and can fill a whole column (for
  example, the mean of replicates for each time point).
- **Combine repeated X values** (mean, median, sum, min, max, count, std) and
  **sort by X** from the *Chart* menu.
- **Excel workbooks** open directly, no CSV export needed. A workbook with
  several sheets asks which sheet to load (open it again for another sheet);
  each sheet is then read like a CSV, so notes above the table are skipped the
  same way. Values are the ones Excel last saved, and the workbook is never
  changed. *Reload* (`F5`) reads the same sheet again.
- **Andor `.sif` files** (Raman and other spectrometers) open as a table with
  pixel, wavelength and Raman shift columns. CCD images also open as a heatmap.
- **Table names**: *Rename Table…* (Data toolbar, or right-click a table in
  the Series list) sets the name graphs and legends show, so a legend can read
  "10 µM (Calibration)" instead of a raw file name. The file keeps its name.
  *Add Chart Element › Legend › Show Table Names* drops the "(table)" part.

![The Data sheet with function columns](docs/screenshot-data-tab.png)

## Editing graphs

| Task | How |
| --- | --- |
| Format an element | Click it (series, error bars, trendline, title, axis, legend, plot or chart area) to open its options in the Format pane. `Ctrl`+click more elements to format them together (only the options they share are shown) |
| Style the legend | *Format Legend*: quick styles (plain, box, rounded, shadow, shaded, thin outline, dark), then fill, border, font, title, columns, sample length, spacing and reverse order |
| Move and resize | Drag titles, the legend, the plot area, labels and annotations; drag their handles to resize. Right-click › *Reset Position and Size* restores them |
| Annotate | The crosshair pins point values as callouts, the text tool adds text boxes, and the pen draws or highlights. Annotations are saved and exported with the chart |
| Error bars | Standard error, standard deviation, 95% confidence interval, percentage, fixed value or custom columns, set per series. Show them as bars, a shaded band, or both |
| Fonts | The Font toolbar appears when text is selected: font, size, bold, italic, colour and alignment |
| Colours | Every colour button offers theme colours, standard colours, a colour-blind-safe palette and recent colours |
| High contrast | *Chart › Invert Colors* produces a black background with white text and axes, for dark slide decks |
| Transparent background | *Format Chart Area* or *Plot Area* › *Fill* › *No Fill* exports a transparent PNG, SVG or PDF |
| Multiple graphs | Use the **+** tab (`Ctrl+Shift+N`) above the chart. Each graph keeps its own settings and undo history |
| Undo | `Ctrl+Z` / `Ctrl+Y` cover chart type, data choices, formatting, elements, annotations and zoom |
| Copy a graph | `Ctrl+C` on the Graph sheet copies it as a PNG |

The Graph sheet displays the chart at its true export size (*Format Chart Area ›
Chart Size*), scaled to fit the window, so font sizes and proportions match the
exported file. For large files, untick **Live update** and press **Render** when ready.

![Point label with an arrow connector](docs/screenshot-selection.png)

## Composing figures

The **Figure** sheet is a page for assembling multi-panel figures:

- Insert live graphs (they redraw when the graph or its data changes), images,
  text and shapes.
- Set the page to a free size in millimetres or a preset (single, 1.5 or double
  journal column, A4, Letter, 16:9), or crop it to the content.
- Align, distribute and match sizes, or apply a **layout template** (1×2, 2×2,
  3×3, …) to place graphs in an even grid.
- Add **panel labels** (A, B, C… or a, (a), A. and similar) in reading order.
- Export to PNG (optionally transparent), JPG or SVG. In SVG, graphs stay as
  vectors and text stays editable.

![A 2 × 2 layout template with panel labels](docs/screenshot-figure-template.png)

## Chart types

![Change Chart Type dialog](docs/screenshot-chart-type.png)

- **Line**: Line, Line with Markers, Step, Area, Stacked Area, Range Area
- **X Y (Scatter)**: Scatter with or without smooth or straight lines, Stem,
  Offset Lines (Waterfall), Bubble, Two Y Axes, Log-Log, Semi-Log (X or Y),
  Stacked Panels (Shared X), Peak Fit (Deconvolution)
- **Bar/Column**: Clustered, Stacked and 100% Stacked, vertical or horizontal
- **Statistical**: Histogram, Histogram with Density Curve, Box and Whisker,
  Violin, Raincloud
- **Method Comparison**: Parity Plot, Bland-Altman
- **Heatmap**: Heatmap, Contour Map
- **Polar**: Polar Line, Polar Scatter, Radar, Filled Radar
- **Ternary**: Ternary Scatter, Ternary Line
- **Energy Diagram**: energy levels with straight or curved connectors
- **3D**: Surface, Wireframe, Scatter, Line

**Curve fitting** (*Format Data Series › Trendline*): linear, exponential,
logarithmic, polynomial, power and moving average, plus Gaussian, Lorentzian,
4-parameter sigmoid, exponential decay and rise, Michaelis-Menten and custom
equations such as `y = a*exp(-b*x) + c`. Fitted parameters, R² and an optional
95% confidence band can be shown on the chart.

**Peak deconvolution** splits overlapping peaks into Gaussian, Lorentzian or
Voigt components on a linear baseline, with automatic or fixed peak count, and
reports centre, height, FWHM and area for each component.

## Settings

The **Settings** menu provides:

- **Display Language**: English, 日本語 (Japanese), 中文 (Simplified Chinese).
- **Dark Mode**. The first start follows the Windows setting. Graph colours are
  unaffected, so the screen always matches the export.
- **AutoRecover**: unsaved work is backed up every 2 minutes and offered back after a crash.
- **Check for Updates**, **Click Chart to Format**, **Open Settings Folder** and **Reset All Settings**.

## Development

### Scripting

The plotting core does not depend on Qt, so any chart can be produced from a
script or a test:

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

Sample data is in `examples/`.

### Project layout

| Module | Role | Qt? |
| --- | --- | --- |
| `graphsuite/chart_spec.py` | `ChartSpec` and its style, element, axis and per-series options; chart catalogue, validation, JSON round-trip | no |
| `graphsuite/data_loader.py` | CSV loading, dataset registry, reload, recent files | no |
| `graphsuite/table_finder.py` | CSV smart-select: finds the data table inside instrument exports | no |
| `graphsuite/excel_reader.py` | Excel sheets to CSV-style lines (openpyxl, xlrd) | no |
| `graphsuite/sif_reader.py` | Andor `.sif` spectra and CCD images (adapted from sif_parser, BSD licence) | no |
| `graphsuite/transforms.py` | Grouping, aggregation, error values, smoothing, trendlines | no |
| `graphsuite/fitting.py`, `graphsuite/distributions.py` | Curve fitting, peak deconvolution, statistical charts | no |
| `graphsuite/plotter.py` | `render(df, spec) -> Figure`, export, previews, click hit-testing | no |
| `graphsuite/data_functions.py` | Live function columns (Average, Stdev, SEM, …) | no |
| `graphsuite/project.py` | `.pgs` project files (zip of `project.json` plus each dataset as CSV) | no |
| `graphsuite/main_window.py` | Main window, sheets, graph tabs, menus, project save/open | yes |
| `graphsuite/data_view.py` | Data sheet: editable table, paste, Add Function dialog | yes |
| `graphsuite/import_dialog.py` | Import window for CSV smart-select | yes |
| `graphsuite/figure_canvas.py` | Figure sheet: page items, layout, export | yes |
| `graphsuite/format_pane.py`, `graphsuite/chart_type_dialog.py` | Format pane, Change Chart Type dialog | yes |
| `graphsuite/tools.py`, `graphsuite/textbox.py` | Crosshair, text and pen tools; floating text box | yes |
| `graphsuite/settings_menu.py`, `graphsuite/i18n.py`, `graphsuite/theme.py` | Settings, translations, light/dark themes | yes |
| `packaging/` | PyInstaller spec, Inno Setup installer script, icon generator | n/a |

### Tests

```bash
pip install pytest
pytest
```

Window tests run headless (`QT_QPA_PLATFORM=offscreen`) and are skipped when
PyQt6 is not installed.

### Building the executable

Run **`build_exe.bat`** on Windows (Python 3.10+ required). It creates a virtual
environment, installs the dependencies and PyInstaller, and builds
`dist\PubliGraphStudio\PubliGraphStudio.exe`. Keep the whole folder together,
since the exe needs its `_internal` directory. `build_exe.bat onefile` builds a
single, slower-starting exe instead.

Every push to `main` builds the installer on GitHub Actions. When the version in
`graphsuite/__init__.py` has no release yet, the workflow publishes one with the
installer and a portable zip.

## Credits

Toolbar icons are [Fluent UI System Icons](https://github.com/microsoft/fluentui-system-icons)
(MIT licence). The `.sif` reader is adapted from
[sif_parser](https://github.com/fujiisoup/sif_parser) (BSD licence).
