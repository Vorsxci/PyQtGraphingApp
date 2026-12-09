# PubliGraph Studio

A desktop app for making publication-quality charts from CSV files, built on
**PyQt6** and **matplotlib**. Prepare your data in Excel (or anything else),
save it as CSV, and use PubliGraph Studio to map columns, pick a chart family and
variant, style it, and export PNG / SVG / PDF.

![Main window with the Format pane](docs/screenshot-format-pane.png)

## Run it

Requires Python 3.10+.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m graphsuite               # or: python -m graphsuite examples/monthly_sales.csv
```

`pip install -e .` also works and adds a `graphsuite` command.

## Install on Windows (recommended)

1. Open the [latest release](https://github.com/Vorsxci/PyQtGraphingApp/releases/latest).
2. Download **`PubliGraphStudio-Setup-X.Y.Z.exe`** and run it. No admin rights are
   needed: it installs for your user only, into `%LOCALAPPDATA%\Programs\PubliGraph Studio`,
   and adds a Start menu entry, an optional desktop shortcut, an uninstaller
   (Settings > Apps) and, optionally, opens `.pgs` project files with the app.
   Windows SmartScreen may warn that the publisher is unknown, because the
   installer isn't code-signed: click *More info* > *Run anyway*.

**Renamed from PubliGraph Suite (0.27.0).** The update from 0.25/0.26 installs
PubliGraph Studio, moves it to `%LOCALAPPDATA%\Programs\PubliGraph Studio` and
removes the old folder and shortcuts. Settings, recent files and AutoRecover are
kept. A taskbar pin of the old app stops working: unpin it and pin PubliGraph
Studio again (one time only).

**Updates**: when the app starts it asks GitHub whether a newer version exists.
If so it offers *Install Now* (downloads the installer, asks you to save unsaved
work, closes, updates and reopens), *Later* or *Skip This Version*.
*Settings > Check for Updates…* checks by hand; *Check for Updates at Startup*
turns the automatic check off. Settings, recent files and AutoRecover backups
are kept across updates and uninstalls.

**How releases are made**: every push to `main` runs the *Windows exe* workflow,
which builds the exe, builds the installer with [Inno Setup](https://jrsoftware.org/isinfo.php)
(`packaging/installer/publigraph.iss`), installs it silently and runs the
self-test on the installed copy. If the version in `graphsuite/__init__.py` has
no release yet, it publishes Release `vX.Y.Z` with the installer and a portable
zip. So a merged PR that bumps the version becomes an update automatically;
fix-up merges without a version bump don't publish anything.

## Build the exe yourself (PubliGraphStudio.exe)

To build and run PubliGraph Studio from the source folder, with no installer:

1. Install Python 3.10+ from [python.org](https://www.python.org/downloads/) (only needed to build).
2. Double-click **`build_exe.bat`** in the app folder. The first build takes a
   few minutes: it creates `.venv`, installs the dependencies plus
   PyInstaller, and builds the app.
3. Open **`dist\PubliGraphStudio\`** and double-click **`PubliGraphStudio.exe`**.

From there:

- **Pin to taskbar**: start the exe, right-click its taskbar icon, *Pin to taskbar*.
- **Start menu**: right-click the exe, *Pin to Start*.
- **Desktop shortcut**: right-click the exe, *Show more options* (Windows 11), *Send to* > *Desktop (create shortcut)*.
- **Open a CSV directly**: drag a `.csv` onto the exe or its shortcut, or use *Open with* > *Choose another app* > browse to `PubliGraphStudio.exe`.

Keep the whole `dist\PubliGraphStudio` folder together (the exe needs its
`_internal` folder) and point shortcuts at the exe inside it. You can move or
copy that folder anywhere, e.g. `C:\Apps\PubliGraphStudio`, before making shortcuts.
Older builds were called `GraphSuite.exe` and then `PubliGraphSuite.exe`; delete the old `dist\GraphSuite` or `dist\PubliGraphSuite` folder and re-pin the new exe.

After pulling new code, run `build_exe.bat` again; existing shortcuts and pins
keep working because the exe path stays the same.

Prefer one single file? Run `build_exe.bat onefile` in a terminal to get
`dist\PubliGraphStudio.exe`. It is easier to move around but starts a few seconds
slower, because it unpacks itself on every launch.

Every push and pull request also builds the exe on GitHub (the *Windows exe*
workflow); the zipped `dist\PubliGraphStudio` folder can be downloaded from the run's
*Artifacts* section if you'd rather not build it yourself.

The icon lives in `graphsuite/resources/`; `python packaging/make_icon.py` regenerates it.

### Settings

The **Settings** menu (next to Chart) has:

- **Display Language**: English, 日本語 (Japanese), 中文 (Chinese, Simplified). Menus, buttons, labels and tabs switch immediately; drop-down choices and long tooltips are still English.
- **Dark Mode** switch. The first start follows Windows' own light/dark setting. Graphs keep their own colours, so what you see is what exports.
- **AutoRecover**: every 2 minutes unsaved work is backed up; after a crash the app offers it back on the next start.
- **Click Chart to Format**, **Open Settings Folder**, **Reset All Settings…**
- An info block: version, creator, operating system, Python and library versions, and **Copy System Info** for bug reports.

![Settings menu](docs/screenshot-settings.png)

![Right-click on the graph](docs/screenshot-graph-menu.png)

![Selected point label with an arrow connector](docs/screenshot-selection.png)

![Right-click in the figure](docs/screenshot-figure-menu.png)

**Version numbers** follow `MAJOR.MINOR.PATCH`: PATCH goes up for a release that only fixes bugs, MINOR for one that adds features, MAJOR for changes that break old project files or workflows. While the first number is 0 the app is still settling; 1.0.0 is the first version meant for wider use. The version lives in `graphsuite/__init__.py` and `pyproject.toml` (a test keeps them equal).

Toolbar icons are [Fluent UI System Icons](https://github.com/microsoft/fluentui-system-icons) (MIT licence, `graphsuite/resources/icons/LICENSE-fluentui.txt`).

### Using the app

The chart tools follow Excel's layout:

| Action | How |
| --- | --- |
| Switch between sheets | Tabs along the bottom, like Excel: **Data** (an editable table), **Graph** (the chart editor) and **Figure** (lay out a figure) |
| Edit data | **Data** sheet: type into cells (double-click or just start typing), `Ctrl+C`/`Ctrl+V` to and from Excel (pasting grows the table as needed), `Delete` clears. Right-click a cell or a row/column header to insert, delete or rename rows and columns. **New Table** starts an empty sheet to paste into; **Delete Table** removes the shown table from the project (the CSV on disk is never touched). `Ctrl+Z` on the Data sheet undoes data edits |
| Functions (like Excel's `=`) | Click the cell that should hold the result, then right-click › **Add Function…** (or the button): Average, Standard deviation, SEM, Median, Min, Max, Sum or Count of a range of cells. The range is guessed like Excel's AutoSum (the numbers above, else to the left); drag across cells while the window is open, or type `B2:D7`, to change it. Select a block first and the result goes just below it. The result stays live (hover the shaded cell to see its formula), follows inserted/deleted rows, and typing over it replaces it. *Result › One per row* fills a column instead (e.g. the mean of S1–S3 for each time point). Right-click a result for *Edit Function…* or *Convert to Values* |
| Compose a figure | **Figure** sheet: *Insert Graph* (live: it redraws when the graph or its data changes, at its size on the page so fonts keep their point size), *Image…* (or drag a file in, or `Ctrl+V` a copied picture), *Text* (double-click to edit), *Shapes* (rectangle, rounded rectangle, ellipse, line, arrow). Drag to move, drag the handles to resize (`Shift` keeps proportions; pictures keep them by default), `Ctrl+C` / `Ctrl+X` / `Ctrl+V` copy, cut and paste items (a copy also goes to other apps as a picture), `Ctrl+D` duplicates, `Delete` removes. Right-click an item for Cut/Copy/Paste/Duplicate/Delete, *Arrange* (Bring Forward, Send Backward, Bring to Front, Send to Back), *Align* and *Flip Horizontal/Vertical*. With nothing selected, the panel on the right sets the page: free size in mm or a preset (single/1.5/double column, A4, Letter, 16:9), *Scale content with the page*, *Fit Page to Content* (crop), background (white, any colour, or No Fill). Select an item for its colours, line width, font and exact position/size in mm. `Ctrl+wheel` zooms |
| Align a figure | *Align ▾*: align left/center/right/top/middle/bottom (to each other, or tick *Align to Page*), distribute horizontally/vertically, *Same Size*, and **Layout Template** (1×2, 2×2, 3×3, …) which places your graphs in an even grid on the page, adding open graphs to fill empty cells. Arrow keys nudge by 1 pt (`Shift`: 10 pt). *Panel Labels ▾* labels the graphs A, B, C… in reading order (or a, (A), (a), A., a)); choosing again relabels after you rearrange |
| Export a figure | *Export Figure…*: a popup asks for the file type and DPI/quality, then where to save: **PNG** (transparent if the page background is No Fill), **JPG**, or **SVG** (graphs stay matplotlib vectors, text stays text). The page size is the exported size |
| Several graphs at once | Graph sub-tabs above the chart: **+** (`Ctrl+Shift+N`) adds one, double-click to rename, drag to reorder, right-click to duplicate or close. Each graph keeps its own settings and undo history |
| Save the whole session | *File › Save Project* (`Ctrl+S`) writes one `.pgs` file holding the data and every graph; *Open Project…* (`Ctrl+Shift+O`) or dropping a `.pgs` on the exe reopens it. Your original CSVs are never modified |
| Open one or more CSVs | **Open CSV…** or `Ctrl+O` (comma, semicolon and tab files are detected automatically) |
| Instrument exports (plate readers, spectrophotometers…) | Files with instrument info, dates or notes around the table open an import window: the table is found automatically and highlighted, extra info is skipped. Pick another table if the file holds several, or click a line to make it the header. Kinetic times like `0:10:00` become minutes, `OVRFLW` becomes a gap. **File › Import CSV with Options…** shows the window for any file. Reload reads the same table again |
| Andor `.sif` files (Raman / spectrometer) | **Open** a `.sif` from Andor Solis. The spectrum becomes a table with Pixel, Wavelength (nm) and Raman shift (cm⁻¹) (from the file's calibration and laser wavelength) plus the counts of each frame, and is graphed against Raman shift. If the file kept the camera image (several CCD rows), each image also gets a table (one column per CCD row) and a **Heatmap** graph. The file is only read, never changed |
| Reload the current file after editing it in Excel | **Reload** or `F5` |
| Map data | Left panel: X values, one or more series (Ctrl/Shift-click), optional *Group by* column for long-format data. **Chart › Combine Repeated X Values** plots one point per X (mean, median, sum, min, max, count, std) and **Chart › Sort by X** sorts the rows |
| Choose the chart | **Change Chart Type…** (`Ctrl+T`): families on the left, variants across the top, each previewed with your own data |
| Add or remove chart elements | **Add Chart Element ▾**: Axes, Axis Titles, Chart Title, Data Labels, Error Bars, Gridlines, Legend, Trendline |
| Format anything | Click any part of the chart (a series, its error bars or trendline, the title, an axis, the legend, the plot or chart area). The **Format** pane on the right (`Ctrl+1`) shows its options in collapsible sections, e.g. for a series: Line (colour, transparency, width, dash, cap, join, smoothed line), Marker, Fill, Error Bars, Trendline |
| Zoom / pan | matplotlib toolbar above the chart (turn the tool off again to click-select) |
| Export | **Export…** or `Ctrl+E`: a popup asks for the file type (PNG, JPG, SVG or PDF) and the resolution (DPI) / JPG quality, then where to save. The export size is set under *Format Chart Area › Size* |
| Copy a graph | `Ctrl+C` on the Graph sheet (or *Edit › Copy Graph as Picture*) puts the graph on the clipboard as a PNG, ready to paste into PowerPoint, Word or an email |

| Read and mark up the chart | Drawing tools in the row above the chart, next to zoom/pan: **crosshair** (hover to read x/y, click a point or anywhere on a curve to pin its value; click a pinned label to remove it), **text** (click and type straight into a floating text box; drag its border to move it and any of its eight handles to resize it (corners resize both ways); Esc or a click elsewhere finishes; click the text again to edit), **pen** (drag to draw; tick *Highlighter* for a wide translucent marker). *Clear* removes them all; `Esc` puts the tool down. Everything added is saved in the chart and exported |
| What you see is what you export | The Graph sheet shows the chart at its real size (Format › Chart Area › *Chart Size*), zoomed to fit the window, so text size and proportions on screen match Copy, Export and Add to Figure. A graph added to the Figure sheet comes in at that size (scaled down whole if the page is smaller; *Scale* in its panel) |
| Select, move and resize chart elements | Click an element: it gets a dashed box with handles, as in Excel. Drag the **chart title, axis titles, legend, plot area, point labels, text boxes or drawings** to move them; drag a handle to resize (titles and legend: font size; plot area: its size; point labels and text boxes: the box, text wraps; drawings: scaled). A series shows handles on its points. `Delete` removes the selection; right-click › *Reset Position and Size* puts a moved element back. The plot area makes room for a moved title as it goes and takes the space back when the title moves back in. **Fit to Figure** (the button right after Zoom, also in the right-click menu) resets the plot size and pulls titles or a legend dragged off the edge back inside |
| Point labels (callouts) | Pinned values (crosshair tool) are boxes you can drag away from the point; a **connector** then links them to it: *Line*, *Arrow* or *Triangle (callout)*, a speech-bubble tail joined to the box, or *None* (right-click › Connector, or the Format pane). The **circle** on the point is a shape of its own: click it for handles to make it bigger or smaller, set its line width, colour and fill (right-click or the Format pane's *Circle* section); `Delete` hides just the circle. Labels never get cut off: the plot makes room for them, and Copy/Export include them in full |
| Switching data keeps you in charge | Picking another dataset, X column or series on a graph that has drawings, text boxes or pinned points asks whether to **Keep** or **Clear** them (or Cancel), since they may not match the new data. Undo brings cleared ones back |
| Colours | Every colour button opens Excel's colour drop-down: *Automatic* / *No Fill*, **Theme Colors** with their lighter and darker shades, **Standard Colors**, the chart's colour-blind-safe colours, **Recent Colors** and *More Colors…* |
| Font toolbar | Office-style **Font** toolbar, shown while text is selected (Graph and Figure sheets): font, size (Excel's sizes, or type one), *Increase/Decrease Font Size* (`Ctrl+Shift+>` / `<`), **Bold** (`Ctrl+B`), *Italic* (`Ctrl+I`), *Font Color* and alignment. It edits only the selected text: the chart title, an axis title, an axis's numbers, the legend, a text box (also while typing in it) or a point label; on the Figure sheet, the selected text items. The whole chart's font is in Format › Chart Area. Options the selection doesn't have are greyed out |
| High contrast | *Chart › Invert Colors (High Contrast)*: black background with white text, axes and gridlines (greys flip, series colours stay), for presentations that ask for dark graphs. Saved with the graph and used by Copy, Export and the Figure sheet; click again for white |
| Axis colour | Format Axis › *Line*: axis line colour and width (line and tick marks), e.g. white axes on a black chart; *Labels Match Line Color* gives the numbers the same colour |
| Axis titles | Click an axis title for its own pane: text, font, size, colour, bold, italic, separate from the axis's tick labels (which have their own font, size and colour under Format Axis › Labels). The chart title has the same text options |
| Different error bars per series | Click a series' error bars (or *Format Data Series › Error Bars*): **Type** (standard error, percentage, standard deviation, fixed value, custom column or none), **Amount** and **Direction** apply to that series only, so S1 can use its stdev column while S2 shows 5 % and S3 none. *Same as chart* follows *Add Chart Element › Error Bars*; choosing a type there sets every series again |
| Error bars as bars or a band | Format › Error Bars › *Show as*: **Bars** (colour, width, dash, transparency, end style: cap, no cap, round, square or arrow, and end size), a **Shaded band** that widens with the error, like a confidence band (colour, transparency, smoothing, outline), or both. Also in *Add Chart Element › Error Bars* and the error bars' right-click menu. Smoothed lines follow X, so uneven time points (10, 60, …, 1440) never make the curve loop back |
| Right-click the graph | On any chart element: *Format …*, **Delete** (like Excel: hides a title, axis, axis title or legend, removes a series, its error bars or trendline, or a point label, text box or drawing; `Delete` does the same for the last clicked element), *Copy Graph as Picture*, **Paste Series** (`Ctrl+V` copied cells from Excel or the Data sheet: a header row names the series, a first column named like X is skipped; with no data open the paste becomes a new table), *Change Chart Type*, *Add Chart Element*, *Reset Zoom*, *Fit to Figure*, *Duplicate Graph*, *Add to Figure*, *Export* |
| Toolbars | One shared toolbar (Open CSV, Reload, Undo, Redo) and, next to it, the toolbar of the sheet you are on: Data (New Table, Add Function, insert/delete rows and columns), Graph (chart type, elements, Format pane, Export) or Figure |
| Undo anything | **Undo** `Ctrl+Z` / **Redo** `Ctrl+Y` (toolbar and *Edit* menu) cover chart type, data choices, Format pane edits, chart elements, annotations and zoom/pan |
| Click-to-format on/off | *View › Click Chart to Format*. When off, clicks on the chart do nothing (no accidental Format pane changes). It is paused automatically while a tool is in use |
| Transparent backgrounds | *Format Chart Area / Plot Area › Fill › No Fill*: shown as a checkerboard on screen, exported as a transparent PNG/SVG/PDF background |

Untick **Live update** for big files and press **Render** when ready.

![Graph sub-tabs and the bottom sheet tabs](docs/screenshot-graph-tabs.png)

![The Data sheet with Mean and Mean stdev function columns](docs/screenshot-data-tab.png)

![Add Function](docs/screenshot-add-function.png)

![Import an instrument CSV](docs/screenshot-import.png)

![The Figure sheet](docs/screenshot-figure.png)

![A 2 × 2 layout template with panel labels](docs/screenshot-figure-template.png)

![Tools: pinned point values, text and highlighter](docs/screenshot-tools.png)

![Typing into a text box on the chart](docs/screenshot-textbox.png)

**Error bars from your own columns.** If the CSV has columns such as
`S1 stdev`, `S1_sd` or `SEM S1` next to `S1`, they are linked to that series
automatically (and left out of the default series selection). Choose
*Add Chart Element › Error Bars › Custom (from columns)* to show them; any
series' column can be changed in *Format Data Series › Error Bars*.

Sample files in `examples/`:

- `replicate_timecourse.csv`: replicates `S1`–`S3` over time with a stdev column each (try *X Y (Scatter) › Scatter with Smooth Lines and Markers* plus custom error bars).
- `monthly_sales.csv`: wide format, one column per series.
- `long_format_experiment.csv`: long format; group by `condition`, Chart › Combine Repeated X Values › Mean.

![Change Chart Type dialog](docs/screenshot-chart-type.png)

## Chart types available now

- **Line**: Line, Line with Markers, Step, Area (fill under each curve), Stacked Area, Range Area (fill between two series)
- **X Y (Scatter)**: Scatter, with Smooth Lines and Markers, with Smooth Lines, with Straight Lines and Markers, with Straight Lines, **Stem** (drop lines, e.g. mass spectra; with or without markers), **Offset Lines (Waterfall)** (spectra stacked with a vertical offset and optional horizontal shift, set in Format Chart Area; the crosshair still reads true values), **Bubble** (size from the *Bubble size* column in the Data panel, or the last selected series), **Two Y Axes**, **Log-Log**, **Semi-Log (Log Y)** and **Semi-Log (Log X)**
- **Bar/Column**: Clustered, Stacked and 100% Stacked, each as Column (vertical) or Bar (horizontal)
- **X Y › Stacked Panels (Shared X)**: one panel per series, stacked with no gap and one shared X axis (XRD patterns, chromatograms)
- **Heatmap**: Heatmap, Contour Map
- **Polar**: Polar Line and Polar Scatter (X = angle in degrees), Radar and Filled Radar (X values are the spokes, each series an outline)
- **Ternary**: Ternary Scatter / Line; the first three series are components A (top), B (bottom left), C (bottom right), any total; *Group by* colours the points
- **Energy Diagram**: Energy Levels with straight or curved dashed connectors; X = states (R, TS1, INT…), each series one pathway, values labelled
- **3D**: 3D Surface (with colour scale) and 3D Wireframe (each series one row of the grid like Heatmap, numeric series names such as 10, 20, 30 min become the Y axis; or X, one series and a *Z values* column as long data), 3D Scatter and 3D Line (X, Y and the *Z values* column, or the last series as Z). Drag the chart to turn it; the view is saved with the graph (undoable) and used for copies and exports
- **Method Comparison**: Parity Plot (y = x line, R² and RMSE per series, square axes) and Bland-Altman (mean vs difference, bias and ±1.96 SD limits); X = reference method
- **Statistical**: Histogram, Histogram with Density Curve (KDE), Box and Whisker (Tukey 1.5 IQR, outliers, mean marker, optional data points), Violin (with a slim box inside), Raincloud (half violin, box and jittered points). Each selected series is one group; with *Group by*, the first series is split per group. Bins, points and mean marker are in Format Chart Area

**Secondary (right) Y axis**: in any Line or X Y chart, *Format Data Series › Plot series on › Secondary axis* (as in Excel), e.g. TGA weight % on the left and DTG on the right. The right axis and its title have their own Format pane entries. *Two Y Axes* puts the last series there by default.

Chart elements: axes, axis titles, chart title, data labels, error bars
(standard error, percentage, standard deviation, 95% confidence interval
(t-based, uses each point's replicates), fixed value, custom columns with an
optional separate minus column for asymmetric errors, and X error bars from a
column; both/plus/minus, with or without caps), major/minor gridlines, legend
(right/top/left/bottom/inside), trendlines (linear, exponential, logarithmic,
polynomial, power, moving average; optional equation and R²).

**Curve fitting** (SciPy, *Format Data Series › Trendline*): besides Excel's kinds,
Gaussian, Lorentzian, Sigmoid (4-parameter logistic), exponential decay with offset,
exponential rise to maximum, Michaelis-Menten, and a **custom equation** such as
`y = a*exp(-b*x) + c` (any parameter names; `exp ln log10 sqrt sin cos tan abs`).
Fitted parameters and R² go in the equation box, and
*Show 95% confidence band* shades the band around any trendline.

**Peak Fit (Deconvolution)** (*X Y* family): splits overlapping peaks into Gaussian,
Lorentzian or Voigt components on a straight baseline. Leave *Number of peaks* on
*Find them* to let the app choose the count, or set it. Each component is shaded,
the envelope drawn on top, and a table lists centre, height, FWHM and area.

**Smoothing methods** (*Format Data Series › Line*): Automatic (like Excel), cubic,
Akima, monotone PCHIP (no overshoot) and a smoothing B-spline with an amount.

Planned next: multi-CSV merge, rolling statistics and outlier detection (z-score / IQR).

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
| `graphsuite/chart_spec.py` | `ChartSpec` with `StyleOptions`, `ChartElements`, `AxisOptions` and per-series `SeriesStyle`; chart catalogue, validation, JSON round-trip | no |
| `graphsuite/data_loader.py` | CSV loading, named dataset registry, reload, recent files | no |
| `graphsuite/transforms.py` | Shapes data for plotting (grouping, aggregation, error values, % of total), smoothed lines, trendline fitting | no |
| `graphsuite/plotter.py` | `render(df, spec) -> Figure`, `draw`, `export`, `render_png` (previews), `render_svg` (figure graphs), `hit_test` (click-to-select), publication style | no |
| `graphsuite/project.py` | `.pgs` project files (zip of `project.json` + each dataset as CSV), `GraphDoc` per graph | no |
| `graphsuite/main_window.py` | Window: top bar, sheet tabs, graph sub-tabs, data panel, canvas + toolbar, Add Chart Element menu, project save/open, status bar | yes |
| `graphsuite/figure_canvas.py` | The Figure sheet: page, graph/image/text/shape items on a `QGraphicsScene`, format panel, layout undo, PNG/JPG/SVG export | yes |
| `graphsuite/data_functions.py` | Function columns (`ColumnFunction` recipes: Average, Stdev, SEM, …) recomputed row by row | no |
| `graphsuite/table_finder.py` | Finds the data table inside CSVs with instrument metadata around it (delimiter, header row, data lines) | no |
| `graphsuite/sif_reader.py` | Reads Andor `.sif` spectra and CCD images (adapted from sif_parser, BSD licence) | no |
| `graphsuite/import_dialog.py` | Import window: raw file with the detected table highlighted, table/line pickers, preview | yes |
| `graphsuite/data_view.py` | The Data sheet: editable spreadsheet over the DataFrame (only visible cells are drawn), paste, Add Function dialog, data undo | yes |
| `graphsuite/format_pane.py` | The Format pane | yes |
| `graphsuite/chart_type_dialog.py` | The Change Chart Type dialog | yes |
| `graphsuite/widgets.py` | Collapsible sections, colour picker | yes |
| `graphsuite/settings_menu.py` | Settings menu: language, dark mode switch, AutoRecover, About/system info | yes |
| `graphsuite/i18n.py` | English/Japanese/Chinese UI text, applied to widgets as they appear (data is never translated) | yes |
| `graphsuite/theme.py`, `graphsuite/icons.py` | Light/dark palettes; Fluent UI icons recoloured for the theme | yes |
| `graphsuite/tools.py` | Tools row (crosshair, text, pen) and their mouse handling | yes |
| `graphsuite/textbox.py` | Floating, movable, resizable text box editor | yes |
| `graphsuite/app.py` | Entry point, app icon, error dialog | yes |
| `packaging/` | PyInstaller spec, launcher script, icon generator (`build_exe.bat` drives them) | n/a |

## Tests

```bash
pip install pytest
pytest
```

The window smoke tests run headless (`QT_QPA_PLATFORM=offscreen` is set in
`tests/conftest.py`) and are skipped if PyQt6 is not installed.
