"""CSV loading and the named dataset registry (no Qt here)."""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import pandas as pd

from .excel_reader import is_excel_path, part_for, sheet_lines, sheet_of
from .table_finder import (
    TableRegion,
    _is_number,
    _width,
    extend_region,
    find_tables,
    guess_delimiter,
    is_plain_table,
    read_lines,
    read_region,
    split_lines,
)

MAX_RECENT = 10


def is_sif_path(path: str | Path) -> bool:
    """An Andor .sif file (by extension; the reader checks the content)."""
    return str(path).lower().endswith(".sif")


#: Columns that hold a spectrum's x values (pixel / wavelength / Raman shift),
#: so they are offered as X but not plotted as series by default.
AXIS_COLUMNS = ("Pixel", "Wavelength (nm)", "Raman shift (cm⁻¹)", "Calibrated X")


def load_csv(path: str | Path, region: TableRegion | None = None) -> pd.DataFrame:
    """Read a CSV-like file into a DataFrame. See :func:`load_table`."""
    return load_table(path, region)[0]


def load_table(path: str | Path, region: TableRegion | None = None, sheet: str | None = None
               ) -> tuple[pd.DataFrame, TableRegion | None]:
    """Read a CSV (or TSV / semicolon-separated) file.

    Plain tables are read directly, with the delimiter sniffed so files from
    European-locale Excel (``;``) load without extra settings. Files that carry
    instrument metadata around the table are scanned with
    :mod:`table_finder` and only the table is read; the region used is returned
    (``None`` for a plain file) so a reload can read the same lines.

    Excel workbooks are read the same way, one sheet at a time (``sheet``;
    the first sheet by default), as if that sheet had been saved as a CSV.
    """
    path, lines = _source_lines(path, sheet)
    return _load_lines(path, lines, region)


def _source_lines(path: str | Path, sheet: str | None = None) -> tuple[Path | None, list[str]]:
    """The file's text lines; the path comes back as None for a workbook
    (its lines exist only in memory)."""
    if is_excel_path(path):
        return None, sheet_lines(path, sheet)
    return Path(path), read_lines(path)


def _load_lines(path: Path | None, lines: list[str], region: TableRegion | None
                ) -> tuple[pd.DataFrame, TableRegion | None]:
    if region is not None:
        return _clean(read_region(lines, region)), region
    if _looks_plain(lines):
        return _clean(_read_plain(path, lines)), None
    found = find_tables(lines)
    if not found:
        return _clean(_read_plain(path, lines)), None  # let pandas report what is wrong
    if is_plain_table(lines, found[0]):
        return _clean(_read_plain(path, lines)), None
    return _clean(read_region(lines, found[0])), found[0]


def detect_region(path: str | Path, sheet: str | None = None) -> TableRegion | None:
    """The table found inside a file with extra info, or None for a plain CSV."""
    lines = _source_lines(path, sheet)[1]
    if _looks_plain(lines):
        return None
    found = find_tables(lines)
    if not found or is_plain_table(lines, found[0]):
        return None
    return found[0]


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    df.columns = [str(c).strip().lstrip("\ufeff") for c in df.columns]
    return df


def _read_plain(path: Path | None, lines: list[str]) -> pd.DataFrame:
    sample = "\n".join(lines[:200])
    sep = ","
    if sample:
        try:
            sep = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
        except csv.Error:
            sep = guess_delimiter(lines)
    if path is None:  # a workbook sheet, already text
        return pd.read_csv(io.StringIO("\n".join(lines)), sep=sep)
    return pd.read_csv(path, sep=sep, encoding="utf-8-sig")


def _looks_plain(lines: list[str]) -> bool:
    """Header on line 1 and every other non-blank line has the same number of
    fields: an ordinary CSV, read as-is (text-heavy tables included)."""
    body = [ln for ln in lines if ln.strip()]
    if len(body) < 2:
        return True
    sep = guess_delimiter(lines)
    rows = split_lines(body, sep)
    n = len(rows[0])
    if n < 2 or any(len(r) != n for r in rows):
        return False
    first = rows[0]
    # a header-ish first line: all names filled, not all numbers
    if not all(first) or all(_is_number(c) for c in first):
        return False
    # instrument metadata padded with commas: short rows full of blanks
    if not all(_width(r) >= max(1, n // 2) for r in rows[1:]):
        return False
    # "Key,value" metadata has the same width as a 2-column table: a table
    # that starts further down the file gives it away
    found = find_tables(lines, sep)
    return not found or found[0].header_row in (0, None) and found[0].first_row <= 1


def numeric_columns(df: pd.DataFrame) -> list[str]:
    return [str(c) for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]


_ERROR_SUFFIXES = ("stdev", "std dev", "std", "sd", "sem", "se", "err", "error", "ci")
_X_NAMES = ("time", "x", "t", "date", "hour", "hours", "min", "minutes", "day", "days",
            "dose", "conc", "concentration", "temperature", "temp", "wavelength")


def _norm(name: str) -> str:
    return "".join(ch for ch in name.lower() if ch.isalnum())


def guess_error_column(columns: list[str], y: str) -> str | None:
    """Find an error column for series ``y``, e.g. ``"S1 stdev"`` or ``"S1_sd"``."""
    return error_columns(columns).get(y)


def is_error_column(columns: list[str], col: str) -> bool:
    """True if ``col`` looks like the error column of another column."""
    return col in error_columns(columns).values()


def error_columns(columns: list[str]) -> dict[str, str]:
    """Every series -> its error column, worked out once for all columns.

    Tables can have hundreds or thousands of columns (a CCD image has one per
    camera row, a kinetic series one per frame), so this must stay linear:
    asking column by column used to take minutes and froze the app.
    """
    return dict(_error_columns(tuple(str(c) for c in columns)))


@lru_cache(maxsize=32)
def _error_columns(columns: tuple[str, ...]) -> tuple[tuple[str, str], ...]:
    by_norm = {_norm(c): c for c in columns}
    keys = [_norm(s) for s in _ERROR_SUFFIXES]
    out = []
    for y in columns:
        base = _norm(y)
        for key in keys:
            hit = by_norm.get(base + key) or by_norm.get(key + base)
            if hit is not None and hit != y:
                out.append((y, hit))
                break
    return tuple(out)


def guess_x_column(df: pd.DataFrame) -> str | None:
    """Pick a likely X column: a time/dose-like name, else the first column."""
    cols = [str(c) for c in df.columns]
    if not cols:
        return None
    for c in cols:  # Raman data: plot against Raman shift
        if _norm(c).startswith("ramanshift"):
            return c
    for c in cols:
        n = _norm(c)
        if n in _X_NAMES or any(n.startswith(name) and len(name) > 2 for name in _X_NAMES):
            return c
    return cols[0]


def summarize(df: pd.DataFrame) -> str:
    """One-line dataset summary for the status bar."""
    n_num = len(numeric_columns(df))
    n_missing = int(df.isna().sum().sum())
    text = f"{len(df):,} rows × {df.shape[1]} cols ({n_num} numeric)"
    if n_missing:
        text += f", {n_missing:,} missing values"
    return text


@dataclass
class Dataset:
    key: str
    path: Path | None  # None for data that only lives in a project file
    df: pd.DataFrame
    functions: list = field(default_factory=list)  # data_functions.ColumnFunction recipes
    region: TableRegion | None = None  # where the table sits in a file with extra info
    part: str | None = None  # which table of a multi-table file (.sif: "spectra", "image:0";
    #                          workbooks: "sheet:<name>")


@dataclass
class DatasetRegistry:
    """Datasets loaded in this session, addressed by a short unique key."""

    datasets: dict[str, Dataset] = field(default_factory=dict)
    recent_files: list[str] = field(default_factory=list)
    recent_store: Path | None = None  # optional JSON file to persist recents

    def __post_init__(self) -> None:
        if self.recent_store and self.recent_store.exists():
            try:
                self.recent_files = list(json.loads(self.recent_store.read_text()))[:MAX_RECENT]
            except (OSError, ValueError):
                self.recent_files = []

    # -- loading -----------------------------------------------------------

    def load(self, path: str | Path, region: TableRegion | None = None,
             sheet: str | None = None) -> Dataset:
        """Load ``path``; reloading a path already open replaces its data.

        ``region`` picks the table inside a file with instrument metadata; by
        default it is found automatically. ``sheet`` picks the sheet of an
        Excel workbook (default: the first sheet with data). The file itself
        is only ever read.
        """
        path = Path(path).resolve()
        if is_sif_path(path):
            return self.load_sif(path)[0]
        part = None
        stem = path.stem
        if is_excel_path(path):
            from . import excel_reader

            book = excel_reader.read_workbook(path)
            if not book:
                raise ValueError(f"{path.name} has no sheets.")
            if sheet is None:
                sheet = (excel_reader.data_sheets(book) or list(book))[0]
            elif sheet not in book:
                raise KeyError(f"{path.name} has no sheet named {sheet!r}.")
            part = part_for(sheet)
            if len(book) > 1:
                stem = f"{path.stem} [{sheet}]"
            df, region = _load_lines(None, book[sheet], region)
        else:
            df, region = load_table(path, region)
        for ds in self.datasets.values():
            if ds.path == path and ds.part == part:
                ds.df, ds.region = df, region
                self._remember(path)
                return ds
        key = self._unique_key(stem)
        ds = Dataset(key=key, path=path, df=df, region=region, part=part)
        self.datasets[key] = ds
        self._remember(path)
        return ds

    def load_sif(self, path: str | Path) -> list[Dataset]:
        """Load an Andor .sif file as its spectra table plus, for camera images,
        one table per CCD image (see :mod:`sif_reader`). Reopening a file
        replaces the tables it gave before."""
        from . import sif_reader

        path = Path(path).resolve()
        parts = sif_reader.tables(path)
        out = []
        n_images = sum(1 for part, _ in parts if part.startswith("image:"))
        for part, df in parts:
            ds = next((d for d in self.datasets.values() if d.path == path and d.part == part), None)
            if ds is not None:
                ds.df = df
            else:
                if part == "spectra":
                    stem = path.stem
                elif n_images == 1:
                    stem = f"{path.stem} CCD"
                else:
                    stem = f"{path.stem} CCD frame {int(part.split(':')[1]) + 1}"
                ds = Dataset(key=self._unique_key(stem), path=path, df=df, part=part)
                self.datasets[ds.key] = ds
            out.append(ds)
        self._remember(path)
        return out

    def reload(self, key: str) -> Dataset:
        ds = self.datasets[key]
        if ds.path is None or not ds.path.exists():
            raise FileNotFoundError(f"The original file for {key!r} is not available.")
        sheet = sheet_of(ds.part)
        if sheet is not None or is_excel_path(ds.path):
            lines = sheet_lines(ds.path, sheet)
            region = ds.region
            if region is not None:
                region = extend_region(lines, region.header_row, region.first_row, region.sep)
            ds.df, ds.region = _load_lines(None, lines, region)
            if ds.functions:
                from .data_functions import apply_functions
                apply_functions(ds.df, ds.functions)
            return ds
        if ds.part is not None or is_sif_path(ds.path):
            from . import sif_reader

            ds.df = sif_reader.table(ds.path, ds.part or "spectra")
            if ds.functions:
                from .data_functions import apply_functions
                apply_functions(ds.df, ds.functions)
            return ds
        region = ds.region
        if region is not None:
            # same place in the file, but follow the table if rows were added
            region = extend_region(read_lines(ds.path), region.header_row, region.first_row,
                                   region.sep)
        ds.df, ds.region = load_table(ds.path, region)
        if ds.functions:
            from .data_functions import apply_functions
            apply_functions(ds.df, ds.functions)
        return ds

    def add(self, key: str, df: pd.DataFrame, path: str | Path | None = None,
            functions: list | None = None, region: TableRegion | None = None,
            part: str | None = None) -> Dataset:
        """Register an in-memory table (e.g. from a project file) under ``key``."""
        ds = Dataset(key=key, path=Path(path) if path else None, df=df,
                     functions=list(functions or []), region=region, part=part)
        self.datasets[key] = ds
        return ds

    def clear(self) -> None:
        self.datasets.clear()

    def rename(self, old: str, new: str) -> Dataset:
        """Give table ``old`` the name ``new`` (only inside the app: the file
        it came from keeps its name). Keeps the tables' order."""
        if new in self.datasets and new != old:
            raise KeyError(f'There is already a table called "{new}".')
        ds = self.datasets[old]
        ds.key = new
        self.datasets = {(new if k == old else k): d for k, d in self.datasets.items()}
        return ds

    def remove(self, key: str) -> None:
        self.datasets.pop(key, None)

    # -- access ------------------------------------------------------------

    def get(self, key: str) -> pd.DataFrame:
        return self.datasets[key].df

    def keys(self) -> list[str]:
        return list(self.datasets)

    def __contains__(self, key: object) -> bool:
        return key in self.datasets

    def __len__(self) -> int:
        return len(self.datasets)

    # -- helpers -----------------------------------------------------------

    def _unique_key(self, stem: str) -> str:
        key, n = stem, 2
        while key in self.datasets:
            key = f"{stem} ({n})"
            n += 1
        return key

    def _remember(self, path: Path) -> None:
        p = str(path)
        if p in self.recent_files:
            self.recent_files.remove(p)
        self.recent_files.insert(0, p)
        del self.recent_files[MAX_RECENT:]
        if self.recent_store:
            try:
                self.recent_store.parent.mkdir(parents=True, exist_ok=True)
                self.recent_store.write_text(json.dumps(self.recent_files, indent=2))
            except OSError:
                pass
