import numpy as np
import pytest

from graphsuite import plotter, sif_reader
from graphsuite.chart_spec import ChartSpec
from graphsuite.data_loader import DatasetRegistry, guess_x_column
from graphsuite.project import load_project

from sif_fixture import write_sif


@pytest.fixture
def fvb(tmp_path):
    data = np.random.default_rng(0).random((1, 1, 32)).astype("f4") * 100
    return write_sif(tmp_path / "fvb.sif", data), data


@pytest.fixture
def image(tmp_path):
    data = np.arange(2 * 6 * 32, dtype="f4").reshape(2, 6, 32)
    return write_sif(tmp_path / "ccd.sif", data), data


def test_reads_spectrum_with_calibration(fvb):
    path, data = fvb
    sif = sif_reader.read_sif(path)
    assert sif.data.shape == (1, 1, 32)
    assert np.array_equal(sif.data, data)
    assert sif.x_axis()[0] == pytest.approx(500.1)  # calibration starts at pixel 1
    df = sif_reader.spectra_table(sif)
    assert list(df.columns) == ["Pixel", "Wavelength (nm)", "Raman shift (cm⁻¹)", "Counts"]
    assert df["Raman shift (cm⁻¹)"].iloc[0] == pytest.approx(1e7 / 532 - 1e7 / 500.1)
    assert guess_x_column(df) == "Raman shift (cm⁻¹)"


def test_older_version_reads_too(tmp_path):
    data = np.ones((1, 1, 16), dtype="f4")
    sif = sif_reader.read_sif(write_sif(tmp_path / "old.sif", data, version=65559))
    assert np.array_equal(sif.data, data)


def test_no_raman_shift_without_excitation(tmp_path):
    p = write_sif(tmp_path / "a.sif", np.ones((1, 1, 8), "f4"), excitation=0.0)
    df = sif_reader.spectra_table(sif_reader.read_sif(p))
    assert "Raman shift (cm⁻¹)" not in df and "Wavelength (nm)" in df


def test_image_gives_spectra_and_ccd_tables(image):
    path, data = image
    reg = DatasetRegistry()
    sets = reg.load_sif(path)
    assert [d.key for d in sets] == ["ccd", "ccd CCD frame 1", "ccd CCD frame 2"]
    spectra = sets[0].df
    assert np.allclose(spectra["Frame 2 (sum of rows)"], data[1].sum(axis=0))
    ccd = sets[2].df
    assert np.allclose(ccd["Row 6"], data[1, 5])
    # reload reads the same part again, and opening the file twice reuses the tables
    ccd.loc[0, "Row 1"] = -1
    assert reg.reload(sets[2].key).df.loc[0, "Row 1"] == data[1, 0, 0]
    assert len(reg.load_sif(path)) == 3 and len(reg) == 3
    assert reg.load(path).key == "ccd"


def test_not_a_sif(tmp_path):
    p = tmp_path / "x.sif"
    p.write_bytes(b"hello")
    with pytest.raises(sif_reader.SifError):
        sif_reader.read_sif(p)


def test_truncated_file_does_not_hang(fvb, tmp_path):
    path, _ = fvb
    cut = tmp_path / "cut.sif"
    cut.write_bytes(path.read_bytes()[:300])
    with pytest.raises(sif_reader.SifError):
        sif_reader.read_sif(cut)


@pytest.mark.parametrize("variant", ["Heatmap", "Contour Map"])
def test_heatmap_renders(image, tmp_path, variant):
    path, _ = image
    df = sif_reader.table(path, "image:0")
    rows = [c for c in df.columns if c.startswith("Row ")]
    spec = ChartSpec(chart_family="Heatmap", variant=variant, x="Raman shift (cm⁻¹)", y=rows)
    fig = plotter.render(df, spec)
    assert len(fig.axes) == 2  # plot + colour scale
    assert fig.axes[0].get_ylabel() == "CCD row"
    spec.elements.color_scale = False
    spec.style.colormap = "inferno"
    assert len(plotter.render(df, spec).axes) == 1
    plotter.export(df, spec, tmp_path / "h.svg")


def test_sif_parts_survive_project_round_trip(image, tmp_path):
    from graphsuite.project import DatasetRecord, Project, save_project

    path, _ = image
    reg = DatasetRegistry()
    recs = [DatasetRecord(d.key, str(d.path), d.df, [], None, d.part) for d in reg.load_sif(path)]
    out = save_project(tmp_path / "p.pgs", Project(recs))
    assert [d.part for d in load_project(out).datasets] == ["spectra", "image:0", "image:1"]


def test_inverted_heatmap_keeps_its_colour_scale(image):
    path, _ = image
    df = sif_reader.table(path, "image:0")
    rows = [c for c in df.columns if c.startswith("Row ")]
    spec = ChartSpec(chart_family="Heatmap", variant="Heatmap", x="Pixel", y=rows)
    spec.style.colormap = "gray"
    plain = plotter.render(df, spec)
    plain.canvas.draw()
    spec.style.inverted = True
    inv = plotter.render(df, spec)
    inv.canvas.draw()
    mesh = [c for c in plain.axes[0].collections if c.get_array() is not None][0]
    mesh_inv = [c for c in inv.axes[0].collections if c.get_array() is not None][0]
    assert np.allclose(mesh.get_facecolor(), mesh_inv.get_facecolor())
    assert inv.axes[0].xaxis.label.get_color() in ("white", "#ffffff", (1.0, 1.0, 1.0, 1.0))


def test_many_columns_stay_fast():
    import time

    from graphsuite.data_loader import error_columns, guess_error_column, is_error_column

    cols = ["Pixel"] + [f"Frame {i}" for i in range(1, 3001)] + ["Frame 7 sd"]
    t = time.perf_counter()
    assert not any(is_error_column(cols, c) for c in cols[:-1])
    assert is_error_column(cols, "Frame 7 sd")
    assert guess_error_column(cols, "Frame 7") == "Frame 7 sd"
    assert error_columns(cols) == {"Frame 7": "Frame 7 sd"}
    assert time.perf_counter() - t < 2.0  # was minutes (cubic) before
