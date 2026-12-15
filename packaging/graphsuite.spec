# PyInstaller spec for PubliGraph Studio.
#
# Build from the repo root with build_exe.bat (Windows) or:
#     pyinstaller --noconfirm packaging/graphsuite.spec
# Output: dist/PubliGraphStudio/PubliGraphStudio.exe (folder build, fast start-up).
# Set GRAPHSUITE_ONEFILE=1 for a single dist/PubliGraphStudio.exe instead
# (one file to move around, but slower to start: it unpacks itself each launch).

import os
from pathlib import Path

ROOT = Path(SPECPATH).parent
ONEFILE = os.environ.get("GRAPHSUITE_ONEFILE") == "1"
ICON = str(ROOT / "graphsuite" / "resources" / "icon.ico")

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "graphsuite" / "resources"), "graphsuite/resources"),
           (str(ROOT / "packaging" / "licenses"), "licenses")],
    # matplotlib loads the writer for each file type only when saving, so
    # PyInstaller can't see them: list every format the app exports.
    hiddenimports=[
        "matplotlib.backends.backend_qtagg",
        "matplotlib.backends.backend_agg",
        "matplotlib.backends.backend_svg",
        "matplotlib.backends.backend_pdf",
        "PIL.JpegImagePlugin",
        "PIL.PngImagePlugin",
        "graphsuite.sif_reader",  # imported only when a .sif file is opened
        # Excel workbooks: pandas imports its readers by name at run time
        "openpyxl", "openpyxl.cell._writer", "xlrd",
        "mpl_toolkits.mplot3d",  # 3D charts: matplotlib loads it only on demand
        # SciPy fitting, peaks and splines are imported inside functions
        "scipy.optimize", "scipy.signal", "scipy.interpolate", "scipy.stats", "scipy.special",
    ],
    excludes=[
        # Not used; keeps the build smaller and avoids Qt binding clashes.
        "tkinter", "PyQt5", "PySide2", "PySide6", "IPython", "jupyter",
        "notebook", "pytest", "sphinx",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe_options = dict(
    name="PubliGraphStudio",
    icon=ICON,
    console=False,  # windowed: no terminal window
    upx=False,
)

if ONEFILE:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], **exe_options)
else:
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, **exe_options)
    coll = COLLECT(exe, a.binaries, a.datas, name="PubliGraphStudio", upx=False)
