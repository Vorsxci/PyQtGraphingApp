from pathlib import Path

from graphsuite import app

ROOT = Path(__file__).resolve().parent.parent


def test_icon_files_exist():
    assert app.ICON_PATH.is_file()
    assert (app.ICON_PATH.parent / "icon.ico").is_file()


def test_pyinstaller_files_present():
    assert (ROOT / "packaging" / "graphsuite.spec").is_file()
    assert (ROOT / "packaging" / "launcher.py").is_file()
    assert (ROOT / "build_exe.bat").is_file()
