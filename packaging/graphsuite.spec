# PyInstaller spec for Graph Suite.
#
# Build from the repo root with build_exe.bat (Windows) or:
#     pyinstaller --noconfirm packaging/graphsuite.spec
# Output: dist/GraphSuite/GraphSuite.exe (folder build, fast start-up).
# Set GRAPHSUITE_ONEFILE=1 for a single dist/GraphSuite.exe instead
# (one file to move around, but slower to start: it unpacks itself each launch).

import os
from pathlib import Path

ROOT = Path(SPECPATH).parent
ONEFILE = os.environ.get("GRAPHSUITE_ONEFILE") == "1"
ICON = str(ROOT / "graphsuite" / "resources" / "icon.ico")

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT)],
    datas=[(str(ROOT / "graphsuite" / "resources"), "graphsuite/resources")],
    hiddenimports=["matplotlib.backends.backend_qtagg"],
    excludes=[
        # Not used; keeps the build smaller and avoids Qt binding clashes.
        "tkinter", "PyQt5", "PySide2", "PySide6", "IPython", "jupyter",
        "notebook", "pytest", "scipy", "sphinx",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe_options = dict(
    name="GraphSuite",
    icon=ICON,
    console=False,  # windowed: no terminal window
    upx=False,
)

if ONEFILE:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], **exe_options)
else:
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, **exe_options)
    coll = COLLECT(exe, a.binaries, a.datas, name="GraphSuite", upx=False)
