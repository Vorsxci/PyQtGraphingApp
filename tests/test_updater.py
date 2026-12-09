"""Update check: version maths, picking the installer, and the menu wiring."""

import hashlib
import http.server
import threading
from pathlib import Path

import pytest

pytest.importorskip("PyQt6.QtWidgets")

from graphsuite import __version__, updater  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def test_parse_version():
    assert updater.parse_version("v0.25.1") == (0, 25, 1)
    assert updater.parse_version("1.0") == (1, 0, 0)
    assert updater.parse_version("0.24.0-beta") == (0, 24, 0)
    assert updater.parse_version("nonsense") == ()


def test_is_newer():
    assert updater.is_newer("0.25.0", "0.24.9")
    assert updater.is_newer("v1.0.0", "0.99.0")
    assert updater.is_newer("0.10.0", "0.9.0")  # numeric, not alphabetical
    assert not updater.is_newer("0.24.0", "0.24.0")
    assert not updater.is_newer("0.23.5", "0.24.0")
    assert not updater.is_newer("", "0.24.0")


def test_release_from_json_picks_installer():
    data = {
        "tag_name": "v9.1.0",
        "body": "What's new",
        "html_url": "https://github.com/x/y/releases/tag/v9.1.0",
        "assets": [
            {"name": "PubliGraphStudio-9.1.0-portable.zip", "browser_download_url": "zip", "size": 5},
            {"name": "PubliGraphSuite-Setup-9.1.0.exe", "browser_download_url": "https://e/old.exe",
             "size": 1234, "digest": "sha256:0000"},
            {"name": "PubliGraphStudio-Setup-9.1.0.exe", "browser_download_url": "https://e/setup.exe",
             "size": 1234, "digest": "sha256:ABCDEF"},
        ],
    }
    rel = updater.release_from_json(data)
    assert rel.version == "9.1.0"
    assert rel.notes == "What's new"
    assert rel.installer_url == "https://e/setup.exe"
    assert rel.installer_size == 1234
    assert rel.sha256 == "abcdef"


def test_release_without_installer():
    rel = updater.release_from_json({"tag_name": "v9.0.0", "assets": []})
    assert rel.installer_url is None
    assert rel.page_url == updater.RELEASES_PAGE


def test_source_runs_never_self_install():
    assert not updater.can_self_install()  # tests run from source


def test_download_checks_size_and_hash(tmp_path):
    payload = b"installer bytes" * 1000

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *a):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/setup.exe"
    try:
        seen = []
        good = hashlib.sha256(payload).hexdigest()
        out = updater.download(url, tmp_path / "a.exe", len(payload), good,
                               progress=lambda d, t: seen.append((d, t)))
        assert out.read_bytes() == payload
        assert seen[-1] == (len(payload), len(payload))
        with pytest.raises(OSError):
            updater.download(url, tmp_path / "b.exe", len(payload), "0" * 64)
        with pytest.raises(OSError):
            updater.download(url, tmp_path / "c.exe", len(payload) + 1)
        with pytest.raises(InterruptedError):
            updater.download(url, tmp_path / "d.exe", cancelled=lambda: True)
    finally:
        server.shutdown()


@pytest.fixture(scope="module")
def qapp():
    from PyQt6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(qapp, tmp_path):
    from PyQt6.QtCore import QSettings

    QSettings.setPath(QSettings.Format.NativeFormat, QSettings.Scope.UserScope, str(tmp_path))
    from graphsuite.main_window import MainWindow

    w = MainWindow()
    yield w
    w.close()


def test_settings_menu_has_update_actions(window):
    texts = [a.text() for a in window.settings_menu.actions()]
    assert "Check for Updates…" in texts
    assert window.act_auto_updates.isChecked()
    window.act_auto_updates.setChecked(False)
    assert not window.updates.startup_enabled()
    window.act_auto_updates.setChecked(True)
    assert window.updates.startup_enabled()


def test_startup_check_stays_offline_from_source(window):
    called = []
    window.updates.fetch = lambda: called.append(1)
    window.updates.check_on_startup()
    assert not called


def _wait(qapp_cond, timeout=5.0):
    import time

    from PyQt6.QtWidgets import QApplication

    end = time.time() + timeout
    while time.time() < end and not qapp_cond():
        QApplication.processEvents()
        time.sleep(0.01)


def test_quiet_check_offers_only_newer_unskipped(window, monkeypatch):
    offered = []
    monkeypatch.setattr(window.updates, "offer", lambda rel: offered.append(rel.version))
    newer = updater.Release(version="999.0.0", notes="", page_url="")

    window.updates.fetch = lambda: newer
    window.updates.check(manual=False)
    _wait(lambda: offered)
    assert offered == ["999.0.0"]

    window.settings.setValue(updater.SKIP_KEY, "999.0.0")
    offered.clear()
    window.updates.check(manual=False)
    _wait(lambda: not window.updates._busy)
    assert offered == []

    window.updates.fetch = lambda: updater.Release(version=__version__, notes="", page_url="")
    window.updates.check(manual=False)
    _wait(lambda: not window.updates._busy)
    assert offered == []


def test_quiet_check_ignores_network_errors(window, monkeypatch):
    offered = []
    monkeypatch.setattr(window.updates, "offer", lambda rel: offered.append(rel))

    def boom():
        raise OSError("offline")

    window.updates.fetch = boom
    window.updates.check(manual=False)  # must not pop up a dialog
    _wait(lambda: not window.updates._busy)
    assert offered == []


def test_installer_script_matches_app():
    iss = (ROOT / "packaging" / "installer" / "publigraph.iss").read_text(encoding="utf-8")
    assert "PrivilegesRequired=lowest" in iss
    assert "OutputBaseFilename=PubliGraphStudio-Setup-{#AppVersion}" in iss
    assert updater.INSTALLER_RE.match("PubliGraphStudio-Setup-1.2.3.exe")
    from graphsuite.app import APP_USER_MODEL_ID
    assert APP_USER_MODEL_ID in iss
    assert "{param:LAUNCH|0}" in iss and "/LAUNCH=1" in updater.INSTALLER_ARGS


def test_rename_keeps_old_versions_updating():
    """0.25/0.26 (PubliGraph Suite) only look for PubliGraphSuite-Setup-*.exe."""
    import re
    old_re = re.compile(r"^PubliGraphSuite-Setup-.*\.exe$", re.I)
    wf = (ROOT / ".github" / "workflows" / "windows-exe.yml").read_text(encoding="utf-8")
    assert old_re.match("PubliGraphSuite-Setup-1.2.3.exe")
    assert '"installer/PubliGraphSuite-Setup-$VERSION.exe"' in wf
    assert updater.INSTALLER_RE.match("PubliGraphSuite-Setup-1.2.3.exe")  # either name works
    rel = updater.release_from_json({"tag_name": "v1", "assets": [
        {"name": "PubliGraphSuite-Setup-1.exe", "browser_download_url": "old"}]})
    assert rel.installer_url == "old"
    iss = (ROOT / "packaging" / "installer" / "publigraph.iss").read_text(encoding="utf-8")
    assert "AppId={{F5FEC078-3685-438E-A14A-5168D231F97F}" in iss  # same app for Windows
    assert 'Name: "{autopf}\\PubliGraph Suite"' in iss  # old folder removed


def test_autorecover_folder_survives_rename():
    from graphsuite.main_window import MainWindow
    assert MainWindow.recovery_path().parent.parent.name in ("PubliGraph Suite", ".publigraph")
