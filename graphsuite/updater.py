"""Check GitHub Releases for a newer PubliGraph Studio and install it.

Every version merged into ``main`` is built on GitHub and published as a
Release with a Windows installer (``PubliGraphStudio-Setup-X.Y.Z.exe``). The app
asks GitHub's public Releases API which version is newest; if it is newer than
this one, it offers to download the installer and run it. The installer
replaces the program files only; settings, recent files and AutoRecover live
elsewhere and are kept.

The first half of this module has no Qt in it (version maths, picking the
installer from a release), so it is easy to test. Network calls run on a
worker thread and report back through Qt signals.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import tempfile
import threading
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import __version__

REPO = "Vorsxci/PyQtGraphingApp"
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"
# "PubliGraphSuite-Setup" is the name before the rename to PubliGraph Studio (0.27.0).
INSTALLER_RE = re.compile(r"^PubliGraph(Studio|Suite)-Setup-.*\.exe$", re.I)
SETTING_KEY = "check_updates"
SKIP_KEY = "skip_update_version"
TIMEOUT = 15

# Arguments for the Inno Setup installer when updating: progress window only,
# no questions, close the running app if needed, start it again when done.
INSTALLER_ARGS = ["/SILENT", "/SP-", "/SUPPRESSMSGBOXES", "/NORESTART",
                  "/CLOSEAPPLICATIONS", "/LAUNCH=1"]


# -- pure helpers -------------------------------------------------------------

def parse_version(text: str) -> tuple[int, ...]:
    """``"v0.25.1"`` -> ``(0, 25, 1)``. Anything after the numbers is ignored."""
    m = re.match(r"\s*v?(\d+(?:\.\d+)*)", text or "")
    if not m:
        return ()
    parts = [int(p) for p in m.group(1).split(".")]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def is_newer(candidate: str, current: str = __version__) -> bool:
    a, b = parse_version(candidate), parse_version(current)
    return bool(a) and a > b


@dataclass
class Release:
    version: str
    notes: str
    page_url: str
    installer_url: str | None = None
    installer_name: str | None = None
    installer_size: int = 0
    sha256: str | None = None


def release_from_json(data: dict) -> Release:
    """Turn a GitHub ``releases/latest`` answer into a :class:`Release`."""
    tag = str(data.get("tag_name") or "")
    rel = Release(version=tag.lstrip("vV"), notes=str(data.get("body") or "").strip(),
                  page_url=str(data.get("html_url") or RELEASES_PAGE))
    assets = [a for a in data.get("assets") or [] if INSTALLER_RE.match(str(a.get("name") or ""))]
    assets.sort(key=lambda a: "suite" in str(a.get("name")).lower())  # the new name first
    if assets:
        asset = assets[0]
        rel.installer_url = asset.get("browser_download_url")
        rel.installer_name = str(asset.get("name"))
        rel.installer_size = int(asset.get("size") or 0)
        digest = str(asset.get("digest") or "")
        if digest.lower().startswith("sha256:"):
            rel.sha256 = digest.split(":", 1)[1].lower()
    return rel


def can_self_install() -> bool:
    """Only the installed Windows exe can update itself; running from source
    (or the portable folder build) just points at the download page."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return False
    return (Path(sys.executable).parent / "unins000.exe").exists()


def _request(url: str, accept: str = "application/vnd.github+json") -> urllib.request.Request:
    return urllib.request.Request(url, headers={
        "Accept": accept,
        "User-Agent": f"PubliGraphStudio/{__version__}",
    })


def fetch_latest(url: str = LATEST_URL, timeout: float = TIMEOUT) -> Release:
    with urllib.request.urlopen(_request(url), timeout=timeout) as resp:
        return release_from_json(json.load(resp))


def download(url: str, dest: Path, size: int = 0, sha256: str | None = None,
             progress=None, cancelled=lambda: False) -> Path:
    """Download ``url`` to ``dest``; ``progress(done, total)`` is called as it goes.
    Raises if cancelled, if the size is wrong, or if the checksum does not match."""
    h = hashlib.sha256()
    done = 0
    with urllib.request.urlopen(_request(url, "application/octet-stream"), timeout=TIMEOUT) as resp, open(dest, "wb") as f:
        total = int(resp.headers.get("Content-Length") or size or 0)
        while chunk := resp.read(256 * 1024):
            if cancelled():
                raise InterruptedError("Download cancelled")
            f.write(chunk)
            h.update(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    if size and done != size:
        raise OSError(f"Download incomplete ({done} of {size} bytes)")
    if sha256 and h.hexdigest() != sha256:
        raise OSError("Downloaded installer failed its checksum; please try again")
    return dest


def launch_installer(path: Path) -> None:
    """Start the installer detached, so it keeps running after the app quits."""
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([str(path), *INSTALLER_ARGS], close_fds=True, creationflags=flags)


# -- Qt side ------------------------------------------------------------------

from PyQt6.QtCore import QObject, Qt, QUrl, pyqtSignal  # noqa: E402
from PyQt6.QtGui import QDesktopServices  # noqa: E402
from PyQt6.QtWidgets import QApplication, QMessageBox, QProgressDialog  # noqa: E402


class _Bridge(QObject):
    """Carries results from worker threads back to the GUI thread."""

    checked = pyqtSignal(object, object)   # Release | None, error str | None
    progress = pyqtSignal(int, int)
    downloaded = pyqtSignal(object, object)  # Path | None, error str | None


class UpdateManager(QObject):
    """Owns the update check for a MainWindow."""

    def __init__(self, window) -> None:
        super().__init__(window)
        self.window = window
        self.settings = window.settings
        self._bridge = _Bridge(self)
        self._bridge.checked.connect(self._on_checked)
        self._bridge.progress.connect(self._on_progress)
        self._bridge.downloaded.connect(self._on_downloaded)
        self._manual = False
        self._busy = False
        self._cancel = False
        self._dialog: QProgressDialog | None = None
        self.fetch = fetch_latest  # swapped out in tests

    # settings
    def startup_enabled(self) -> bool:
        return self.settings.value(SETTING_KEY, True) not in (False, "false", "0", 0)

    def set_startup_enabled(self, on: bool) -> None:
        self.settings.setValue(SETTING_KEY, bool(on))

    # checking
    def check_on_startup(self) -> None:
        """Quiet check: says nothing unless there is a new version. Only the
        installed exe checks by itself, so tests and source runs stay offline."""
        if getattr(sys, "frozen", False) and self.startup_enabled():
            self.check(manual=False)

    def check(self, manual: bool = True) -> None:
        if self._busy:
            return
        self._busy = True
        self._manual = manual
        if manual:
            QApplication.setOverrideCursor(Qt.CursorShape.BusyCursor)

        def work():
            try:
                self._bridge.checked.emit(self.fetch(), None)
            except Exception as exc:  # network down, rate limit, etc.
                self._bridge.checked.emit(None, str(exc) or exc.__class__.__name__)

        threading.Thread(target=work, daemon=True).start()

    def _on_checked(self, rel: Release | None, error: str | None) -> None:
        self._busy = False
        if self._manual:
            QApplication.restoreOverrideCursor()
        if rel is None:
            if self._manual:
                QMessageBox.warning(self.window, "Check for Updates",
                                    f"Could not reach GitHub to check for updates.\n\n{error}")
            return
        if not is_newer(rel.version):
            if self._manual:
                QMessageBox.information(self.window, "Check for Updates",
                                        f"You have the latest version ({__version__}).")
            return
        if not self._manual and self.settings.value(SKIP_KEY, "") == rel.version:
            return
        self.offer(rel)

    def offer(self, rel: Release) -> None:
        box = QMessageBox(self.window)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle("Update available")
        box.setText(f"PubliGraph Studio {rel.version} is available. You have {__version__}.")
        if rel.notes:
            box.setDetailedText(rel.notes)
        installable = can_self_install() and rel.installer_url
        if installable:
            box.setInformativeText("Install it now? The app will close, update, and open again. "
                                   "You will be asked to save unsaved work first.")
            go = box.addButton("Install Now", QMessageBox.ButtonRole.AcceptRole)
        else:
            box.setInformativeText("Download the installer from GitHub?")
            go = box.addButton("Open Download Page", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Later", QMessageBox.ButtonRole.RejectRole)
        skip = box.addButton("Skip This Version", QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(go)
        box.exec()
        clicked = box.clickedButton()
        if clicked is skip:
            self.settings.setValue(SKIP_KEY, rel.version)
        elif clicked is go:
            if installable:
                self.start_download(rel)
            else:
                QDesktopServices.openUrl(QUrl(rel.page_url))

    # downloading and installing
    def start_download(self, rel: Release) -> None:
        dest = Path(tempfile.mkdtemp(prefix="publigraph-update-")) / rel.installer_name
        self._cancel = False
        dlg = QProgressDialog(f"Downloading PubliGraph Studio {rel.version}…", "Cancel", 0, 100, self.window)
        dlg.setWindowTitle("Updating PubliGraph Studio")
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.canceled.connect(self._set_cancel)
        dlg.show()
        self._dialog = dlg

        def work():
            try:
                path = download(rel.installer_url, dest, rel.installer_size, rel.sha256,
                                progress=self._bridge.progress.emit, cancelled=lambda: self._cancel)
                self._bridge.downloaded.emit(path, None)
            except Exception as exc:
                self._bridge.downloaded.emit(None, str(exc) or exc.__class__.__name__)

        threading.Thread(target=work, daemon=True).start()

    def _set_cancel(self) -> None:
        self._cancel = True

    def _on_progress(self, done: int, total: int) -> None:
        if self._dialog is not None and total:
            self._dialog.setValue(min(99, int(done * 100 / total)))

    def _on_downloaded(self, path: Path | None, error: str | None) -> None:
        if self._dialog is not None:
            self._dialog.close()
            self._dialog = None
        if path is None:
            if not self._cancel:
                QMessageBox.warning(self.window, "Update failed", f"The update could not be downloaded.\n\n{error}")
            return
        # Closing asks about unsaved work; if the user cancels, keep running.
        if not self.window.close():
            return
        launch_installer(path)
        QApplication.quit()
