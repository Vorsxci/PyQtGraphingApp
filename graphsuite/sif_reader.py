"""Read Andor Technology ``.sif`` files (Andor Solis spectra and CCD images).

No Qt here. The header parser is adapted from the ``sif_parser`` package by
Keisuke Fujii (https://github.com/fujiisoup/sif_parser, BSD 3-Clause licence,
see ``packaging/licenses/sif_parser-LICENSE.txt``), itself based on Marcel
Leutenegger's MATLAB reader. It is copied in rather than installed because
that package ships only as a source archive that fails to build on some
Python set-ups, and a single module keeps the Windows exe simple.

Changes from the original: reading stops with a clear error at the end of a
truncated file instead of looping forever, and the result is returned as a
:class:`SifFile` with the pixel calibration and Raman shift worked out.

What a ``.sif`` holds: ``frames`` images of ``height`` x ``width`` 32-bit
float counts. A spectrum taken in Full Vertical Binning (FVB) is one row
(``height == 1``); an Image or multi-track acquisition keeps several CCD rows
(the "camera picture" the peaks are read from); a kinetic series has several
frames. The calibration polynomial maps pixel number to the spectrograph's
x unit, normally wavelength in nm.

Files are only ever read.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

MAGIC = b"Andor Technology Multi-Channel File\n"

#: Column names used for the tables built from a .sif file.
PIXEL = "Pixel"
WAVELENGTH = "Wavelength (nm)"
CALIBRATED = "Calibrated X"
RAMAN_SHIFT = "Raman shift (cm⁻¹)"

#: Keep at most this many CCD images as separate tables (a long kinetic series
#: of images would otherwise flood the dataset list).
MAX_IMAGE_TABLES = 10


class SifError(ValueError):
    """The file is not a .sif file, or one this reader does not understand."""


@dataclass
class SifFile:
    data: np.ndarray  # frames x height x width, float32 counts
    info: dict = field(default_factory=dict)
    calibration: np.ndarray | None = None  # x value of each pixel, or frames x width

    @property
    def frames(self) -> int:
        return int(self.data.shape[0])

    @property
    def height(self) -> int:
        return int(self.data.shape[1])

    @property
    def width(self) -> int:
        return int(self.data.shape[2])

    @property
    def excitation_nm(self) -> float | None:
        """Raman excitation (laser) wavelength in nm, if the file gives a usable one."""
        v = self.info.get("RamanExWavelength")
        try:
            v = float(v)
        except (TypeError, ValueError):
            return None
        return v if np.isfinite(v) and 150.0 <= v <= 3000.0 else None

    def x_axis(self, frame: int = 0) -> np.ndarray | None:
        cal = self.calibration
        if cal is None:
            return None
        cal = np.asarray(cal, dtype=float)
        return cal[min(frame, len(cal) - 1)] if cal.ndim == 2 else cal

    def x_is_wavelength(self) -> bool:
        """True when the calibration looks like wavelengths in nm."""
        x = self.x_axis()
        if x is None or not np.all(np.isfinite(x)):
            return False
        lo, hi = float(np.min(x)), float(np.max(x))
        return 150.0 <= lo and hi <= 3000.0 and hi > lo

    def x_columns(self, frame: int = 0) -> dict[str, np.ndarray]:
        """Pixel, plus calibrated wavelength and Raman shift where known."""
        cols: dict[str, np.ndarray] = {PIXEL: np.arange(1, self.width + 1)}
        x = self.x_axis(frame)
        if x is None or len(x) != self.width or np.allclose(x, cols[PIXEL]):
            return cols
        if self.x_is_wavelength():
            cols[WAVELENGTH] = x
            ex = self.excitation_nm
            if ex is not None:
                cols[RAMAN_SHIFT] = raman_shift(x, ex)
        else:
            cols[CALIBRATED] = x
        return cols


def raman_shift(wavelength_nm: np.ndarray, excitation_nm: float) -> np.ndarray:
    """Raman shift in cm⁻¹ of light at ``wavelength_nm`` for a laser at ``excitation_nm``."""
    return 1e7 / float(excitation_nm) - 1e7 / np.asarray(wavelength_nm, dtype=float)


def is_sif(path: str | Path) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(len(MAGIC)) == MAGIC
    except OSError:
        return False


# ---------------------------------------------------------------------------
# Tables for the Data sheet
# ---------------------------------------------------------------------------


def spectra_table(sif: SifFile) -> pd.DataFrame:
    """One row per pixel: x columns, then the counts of each frame.

    An image (several CCD rows) is summed over its rows, the way Andor Solis
    shows a full-vertical-binned spectrum of it.
    """
    df = pd.DataFrame(sif.x_columns())
    spectra = sif.data.sum(axis=1) if sif.height > 1 else sif.data[:, 0, :]
    suffix = " (sum of rows)" if sif.height > 1 else ""
    if sif.frames == 1:
        names = ["Counts" + suffix]
    else:
        names = [f"Frame {i + 1}{suffix}" for i in range(sif.frames)]
    # all columns at once: adding a thousand frames one by one is slow in pandas
    counts = pd.DataFrame(spectra.T.astype(float), columns=names)
    df = pd.concat([df, counts], axis=1)
    if sif.info.get("Warning"):
        df.attrs["warning"] = f"Warning: {sif.info['Warning']}"
    return df


def image_table(sif: SifFile, frame: int = 0) -> pd.DataFrame:
    """The raw CCD picture of one frame, one row per pixel along the spectrum
    and one column per CCD row ("Row 1" is the bottom row), so it can be drawn
    as a heatmap against pixel, wavelength or Raman shift."""
    df = pd.DataFrame(sif.x_columns(frame))
    img = sif.data[frame]
    rows = {f"Row {r + 1}": img[r].astype(float) for r in range(sif.height)}
    return pd.concat([df, pd.DataFrame(rows)], axis=1)


def tables(path: str | Path) -> list[tuple[str, pd.DataFrame]]:
    """The tables a .sif file becomes: ``("spectra", df)`` first, then
    ``("image:N", df)`` for the CCD picture of frame N when the file kept more
    than one CCD row."""
    sif = read_sif(path)
    out = [("spectra", spectra_table(sif))]
    if sif.height > 1:
        for i in range(min(sif.frames, MAX_IMAGE_TABLES)):
            out.append((f"image:{i}", image_table(sif, i)))
    return out


def table(path: str | Path, part: str) -> pd.DataFrame:
    """Read one part (as named by :func:`tables`) again, for Reload."""
    sif = read_sif(path)
    if part.startswith("image:"):
        frame = int(part.split(":", 1)[1])
        if sif.height < 2 or frame >= sif.frames:
            raise SifError("The file no longer holds that CCD image.")
        return image_table(sif, frame)
    return spectra_table(sif)


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


def read_sif(path: str | Path) -> SifFile:
    """Read the whole file: header, calibration and every frame."""
    with open(path, "rb") as fp:
        try:
            size, no_images, offset, info = _read_header(fp)
        except SifError:
            raise
        except (ValueError, IndexError, UnicodeDecodeError) as exc:
            raise SifError(f"Could not read the .sif header ({exc}). "
                           "This version of the format may not be supported yet.") from exc
        width, height = size
        fp.seek(offset)
        count = width * height * no_images
        raw = np.fromfile(fp, dtype="<f4", count=count)
    if raw.size < width * height:
        raise SifError("The file ends before its first frame: it may be cut short.")
    got = raw.size // (width * height)
    data = raw[: got * width * height].reshape(got, height, width)
    if got < no_images:
        info["Warning"] = f"only {got} of {no_images} frames found; the file may be cut short"
    return SifFile(data=data, info=dict(info), calibration=_calibration(info, width, got))


def _calibration(info: dict, width: int, frames: int) -> np.ndarray | None:
    if "Calibration_data_for_frame_1" in info:
        cal = np.empty((frames, width))
        for f in range(frames):
            coefs = info.get(f"Calibration_data_for_frame_{f + 1}")
            if coefs is None:
                return None
            cal[f] = np.poly1d(np.flipud(coefs))(np.arange(1, width + 1))
        return cal
    coefs = info.get("Calibration_data")
    if not coefs or not any(coefs):
        return None
    return np.poly1d(np.flipud(coefs))(np.arange(1, width + 1))


def _to_string(c) -> str:
    return c if not isinstance(c, bytes) else c.decode("utf-8", errors="replace")


def _read_string(fp, length=None) -> bytes:
    if length is None:
        length = int(_to_string(fp.readline()))
    return fp.read(length)


def _read_until(fp, terminator: str = " ") -> str:
    """Read a space-delimited word."""
    word = ""
    while True:
        c = _to_string(fp.read(1))
        if c == "":
            raise SifError("The .sif header ended early: the file may be cut short.")
        if c == terminator or c == "\n":
            if len(word) > 0:
                break
        word += c
    return word


def _skip_spaces(fp):
    while True:
        offset = fp.tell()
        c = _to_string(fp.read(1))
        if c == "":
            raise SifError("The .sif file ended before its data.")
        if c not in (" ", "\n"):
            fp.seek(offset)
            return fp


def _read_int(fp) -> int:
    return int(_read_until(fp, " "))


def _read_float(fp) -> float:
    return float(_read_until(fp, " "))


def _read_header(fp):
    """Parse the header. Returns ((width, height), frames, data offset, info)."""
    info: dict = OrderedDict()
    if fp.read(36) != MAGIC:
        raise SifError("This is not an Andor .sif file.")
    fp.readline()  # 65538 number_of_images?

    info["SifVersion"] = int(_read_until(fp, " "))
    _read_until(fp, " ")
    _read_until(fp, " ")
    _read_until(fp, " ")
    info["ExperimentTime"] = _read_int(fp)
    info["DetectorTemperature"] = _read_float(fp)
    _read_string(fp, 10)  # blanks
    _read_until(fp, " ")
    info["ExposureTime"] = _read_float(fp)
    info["CycleTime"] = _read_float(fp)
    info["AccumulatedCycleTime"] = _read_float(fp)
    info["AccumulatedCycles"] = _read_int(fp)
    fp.read(1)  # NULL
    fp.read(1)  # space
    info["StackCycleTime"] = _read_float(fp)
    info["PixelReadoutTime"] = _read_float(fp)
    _read_until(fp, " ")
    _read_until(fp, " ")
    info["GainDAC"] = _read_float(fp)
    _read_until(fp, " ")
    _read_until(fp, " ")
    info["GateWidth"] = _read_float(fp)
    for _ in range(16):
        _read_until(fp, " ")
    info["GratingBlaze"] = _read_float(fp)
    _read_until(fp, "\n")

    info["DetectorType"] = _to_string(fp.readline()).strip()
    info["DetectorDimensions"] = (_read_int(fp), _read_int(fp))
    info["OriginalFilename"] = _to_string(_read_string(fp))
    fp.read(2)  # space newline
    _read_until(fp, " ")  # 65538
    user_text = _read_string(fp)
    fp.read(1)  # newline
    _read_int(fp)  # 65538
    fp.read(8)  # spaces and binary
    info["ShutterTime"] = (_read_float(fp), _read_float(fp))

    version = info["SifVersion"]
    if 65548 <= version <= 65557:
        for _ in range(2):
            fp.readline()
    elif version == 65558:
        for _ in range(5):
            fp.readline()
    elif version in (65559, 65564):
        for _ in range(8):
            fp.readline()
        info["spectrograph"] = _to_string(fp.readline().split()[1])
    elif version == 65565:
        for _ in range(15):
            fp.readline()
    elif version > 65565:
        for _ in range(8):
            fp.readline()
        info["spectrograph"] = _to_string(fp.readline().split()[1])
        fp.readline()  # intensifier: gate, gain
        for _ in range(3):
            _read_float(fp)
        info["GateGain"] = _read_float(fp)
        _read_float(fp)
        _read_float(fp)
        info["GateDelay"] = _read_float(fp) * 1e-12
        info["GateWidth"] = _read_float(fp) * 1e-12
        for _ in range(8):
            fp.readline()
    info.setdefault("spectrograph", "")

    info["SifCalbVersion"] = int(_read_until(fp, " "))
    if info["SifCalbVersion"] == 65540:
        fp.readline()
    if "Mechelle" in info["spectrograph"]:
        info["PixelCalibration"] = [float(v) for v in fp.readline().strip().split()]
        calibration_line = b""
    else:
        calibration_line = fp.readline()
    calibration_old = fp.readline()
    fp.readline()
    raman = fp.readline()
    try:
        info["RamanExWavelength"] = float(raman)
    except ValueError:
        info["RamanExWavelength"] = float("nan")
    fp.readline()
    fp.readline()
    fp.readline()
    info["FrameAxis"] = _to_string(_read_string(fp))
    info["DataType"] = _to_string(_read_string(fp))
    info["ImageAxis"] = _to_string(_read_string(fp))
    _read_until(fp, " ")
    for _ in range(4):
        _read_until(fp, " ")  # image area
    no_images = int(_read_until(fp, " "))
    no_subimages = int(_read_until(fp, " "))
    info["NumberOfFrames"] = no_images
    info["NumberOfSubImages"] = no_subimages
    info["TotalLength"] = int(_read_until(fp, " "))
    info["ImageLength"] = int(_read_until(fp, " "))
    if no_images < 1 or no_subimages < 1:
        raise SifError("The .sif file says it holds no images.")

    width = height = xbin = ybin = 0
    for _ in range(no_subimages):
        _read_until(fp, " ")  # 65538
        x0, y1, x1, y0, ybin, xbin = map(int, fp.readline().strip().split()[:6])
        width = (1 + x1 - x0) // xbin
        height = (1 + y1 - y0) // ybin
    size = (int(width), int(height) * no_subimages)
    info["xbin"], info["ybin"] = xbin, ybin
    if size[0] < 1 or size[1] < 1:
        raise SifError("The .sif file gives an empty image size.")

    fp = _skip_spaces(fp)
    for f in range(no_images):
        info[f"timestamp_of_{f}"] = int(fp.readline())
    offset = fp.tell()
    try:  # an extra 0 (or a 1 plus one line per frame in 65567) may follow
        flag = int(fp.readline())
        if flag == 0:
            offset = fp.tell()
        elif flag == 1 and version == 65567:
            for _ in range(no_images):
                fp.readline()
            offset = fp.tell()
    except ValueError:
        pass
    fp.seek(offset)
    info["size"] = size

    # Calibration: per-frame lines in the user text, or one polynomial.
    if user_text[:20].find(b"Calibration data for") >= 0:
        texts = user_text.split(b"\n")
        for i in range(no_images):
            key = f"Calibration_data_for_frame_{i + 1}"
            try:
                coefs = texts[i][len(key) + 2:].strip().split(b",")
                info[key] = [float(c) for c in coefs]
            except (IndexError, ValueError):
                break
    else:
        for line in (calibration_line, calibration_old):
            try:
                coefs = [float(c) for c in line.strip().split()]
            except ValueError:
                continue
            if coefs:
                info["Calibration_data"] = coefs
                break
    return size, no_images, offset, info
