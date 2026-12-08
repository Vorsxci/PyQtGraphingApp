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


def test_version_matches_pyproject():
    import re

    from graphsuite import __version__

    text = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text()
    assert re.search(r'^version = "([^"]+)"', text, re.M).group(1) == __version__


def test_every_icon_used_exists():
    import re

    root = Path(__file__).resolve().parents[1] / "graphsuite"
    have = {p.stem for p in (root / "resources" / "icons").glob("*.svg")}
    used = set()
    for f in root.glob("*.py"):
        used |= set(re.findall(r'set_icon\([^,]+,\s*"([a-z_]+)"\)', f.read_text(encoding="utf-8")))
        used |= set(re.findall(r'\(self\.act_\w+, "([a-z_]+)"\)', f.read_text(encoding="utf-8")))
    from graphsuite.tools import TOOL_ICONS
    used |= set(TOOL_ICONS.values())
    assert used and used <= have, used - have
