"""Scanning from the GUI: the scan settings each library keeps in the catalog, and running scans.

The same settings are used by ``continuity-ledger scan --catalog PATH`` on any computer that has
the catalog, so a library set up here re-scans on a server with just the catalog.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QProgressBar, QPushButton, QSpinBox, QSplitter,
    QVBoxLayout, QWidget,
)

from continuity_ledger.application.scan_settings import ScanSettings, scan_into_catalog
from continuity_ledger.infrastructure import ffprobe
from continuity_ledger.infrastructure.catalog import Catalog, CatalogError


class ScanSignals(QObject):
    progress = Signal(int, int, str)
    listing = Signal(int, int)
    done = Signal(object)  # list[FolderScan]
    failed = Signal(str)


class ScanTask(QRunnable):
    """Scans folders into a catalog one after another, each with its library's stored settings."""

    def __init__(self, catalog: str, folders: list[str], changes: dict | None = None):
        super().__init__()
        self.catalog, self.folders, self.changes = catalog, folders, changes
        self.stop = threading.Event()
        self.signals = ScanSignals()
        self.current = ""

    def run(self) -> None:
        results = []
        try:
            for folder in self.folders:
                self.current = folder
                done = scan_into_catalog(self.catalog, folder, self.changes,
                                         progress=lambda d, t, n: self.signals.progress.emit(d, t, n),
                                         listing=lambda dirs, files: self.signals.listing.emit(dirs, files),
                                         cancel=self.stop.is_set)
                results.append(done)
                if done.result.cancelled:
                    break
        except Exception as exc:  # shown to the user; the catalog keeps what was recorded
            self.signals.failed.emit(f"{type(exc).__name__}: {exc}")
        else:
            self.signals.done.emit(results)


class ScanProgress(QWidget):
    """Progress bar, current file and a Cancel button for one running scan."""

    finished = Signal(object)  # list[FolderScan] or None

    def __init__(self, parent=None):
        super().__init__(parent)
        self.task: ScanTask | None = None
        self.label = QLabel("")
        self.bar = QProgressBar()
        self.cancel = QPushButton("Cancel scan")
        self.cancel.clicked.connect(self.stop)
        row = QHBoxLayout()
        row.addWidget(self.bar, 1)
        row.addWidget(self.cancel)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.label)
        lay.addLayout(row)
        self.setVisible(False)

    @property
    def running(self) -> bool:
        return self.task is not None

    def start(self, catalog: str, folders: list[str], changes: dict | None = None) -> None:
        self.task = ScanTask(catalog, folders, changes)
        self.task.signals.progress.connect(self._progress)
        self.task.signals.listing.connect(self._listing)
        self.task.signals.done.connect(self._done)
        self.task.signals.failed.connect(self._failed)
        self.bar.setRange(0, 0)
        self.label.setText("Listing folders…")
        self.cancel.setEnabled(True)
        self.setVisible(True)
        QThreadPool.globalInstance().start(self.task)

    def stop(self) -> None:
        if self.task:
            self.task.stop.set()
            self.cancel.setEnabled(False)
            self.label.setText("Stopping after the files already being read…")

    def _listing(self, dirs: int, files: int) -> None:
        self.label.setText(f"Listing {self.task.current if self.task else ''}: {dirs} folders, {files} videos")

    def _progress(self, done: int, total: int, name: str) -> None:
        self.bar.setRange(0, total)
        self.bar.setValue(done)
        where = os.path.basename(self.task.current) if self.task else ""
        self.label.setText(f"{where}: {done} of {total} · {name}")

    def _done(self, results) -> None:
        self.task = None
        added = sum(r.counts["added"] for r in results)
        changed = sum(r.counts["changed"] for r in results)
        missing = sum(r.counts["missing"] for r in results)
        stopped = " Cancelled; files read so far were kept." if any(r.result.cancelled for r in results) else ""
        self.label.setText(f"Scan done: {added} added, {changed} changed, {missing} now missing.{stopped}")
        self.bar.setRange(0, 1)
        self.bar.setValue(1)
        self.cancel.setEnabled(False)
        self.finished.emit(results)

    def _failed(self, message: str) -> None:
        self.task = None
        self.label.setText(f"Scan failed: {message}")
        self.cancel.setEnabled(False)
        self.finished.emit(None)


def _split(text: str) -> list[str]:
    return [x.strip() for x in text.replace(";", ",").split(",") if x.strip()]


class ScanDialog(QDialog):
    """The catalog's libraries with their stored scan settings; Save, Scan now, Add library."""

    scanned = Signal(str)  # catalog path that was updated

    def __init__(self, catalog: str | Path, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Libraries and scan settings")
        self.resize(900, 560)
        self.catalog = str(catalog)
        self.libraries: list[dict] = []  # {"id", "root", "name", "settings": ScanSettings, "new": bool}
        self._read_catalog()

        self.list = QListWidget()
        self.list.currentRowChanged.connect(self._select)
        add = QPushButton("Add library…")
        add.clicked.connect(self._add_library)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.addWidget(QLabel("Libraries in this catalog"))
        lv.addWidget(self.list)
        lv.addWidget(add)

        form = QWidget()
        f = QFormLayout(form)
        self.root = QLabel()
        self.root.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.exclude = QLineEdit()
        self.exclude.setPlaceholderText("folder names, comma separated (for example @eaDir, .Trash)")
        self.extensions = QLineEdit()
        self.extras = QCheckBox("Also scan extras folders (Featurettes, Trailers, …)")
        self.subs = QCheckBox("Include subtitle files next to the videos (Episode.en.srt)")
        self.min_size = QDoubleSpinBox()
        self.min_size.setRange(0, 100000)
        self.min_size.setSuffix(" MB")
        self.workers = QSpinBox()
        self.workers.setRange(1, 32)
        self.cache = QCheckBox("Use the probe cache (unchanged files are not read again)")
        f.addRow("Folder", self.root)
        f.addRow("Skip folders", self.exclude)
        f.addRow("File types", self.extensions)
        f.addRow("Minimum size", self.min_size)
        f.addRow("Parallel reads", self.workers)
        f.addRow("", self.extras)
        f.addRow("", self.subs)
        f.addRow("", self.cache)
        self.note = QLabel()
        self.note.setWordWrap(True)
        f.addRow("", self.note)

        split = QSplitter()
        split.addWidget(left)
        split.addWidget(form)
        split.setSizes([300, 600])
        self.progress = ScanProgress()
        self.progress.finished.connect(self._scan_finished)
        bb = QDialogButtonBox()
        self.save_btn = bb.addButton("Save settings", QDialogButtonBox.ApplyRole)
        self.save_btn.clicked.connect(self.save)
        self.scan_btn = bb.addButton("Scan this library", QDialogButtonBox.AcceptRole)
        self.scan_btn.clicked.connect(lambda: self.scan_now(all_libraries=False))
        self.scan_all = bb.addButton("Scan all", QDialogButtonBox.AcceptRole)
        self.scan_all.clicked.connect(lambda: self.scan_now(all_libraries=True))
        close = bb.addButton(QDialogButtonBox.Close)
        close.clicked.connect(self.close)
        lay = QVBoxLayout(self)
        lay.addWidget(split, 1)
        hint = QLabel(f"Settings are stored in the catalog ({self.catalog}). On a computer with the media, "
                      f"re-scan with just: continuity-ledger scan --catalog {Path(self.catalog).name} "
                      "[--library NAME]")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        lay.addWidget(self.progress)
        lay.addWidget(bb)
        self.current = -1
        self._fill_list()

    # ----- catalog ------------------------------------------------------------------

    def _read_catalog(self) -> None:
        self.libraries = []
        try:
            catalog = Catalog(self.catalog, readonly=True)
        except CatalogError:
            return  # a new catalog: libraries are added below
        try:
            for row in catalog.libraries():
                self.libraries.append({"id": row["id"], "root": row["root"], "name": row["name"],
                                       "settings": ScanSettings.from_dict(catalog.scan_settings(row["id"])),
                                       "new": False})
        finally:
            catalog.close()

    def _fill_list(self, select: int = 0) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        for lib in self.libraries:
            reachable = os.path.isdir(lib["root"])
            text = f"{lib['name']}" + ("" if reachable else "   (not reachable here)") + \
                ("   (new, not scanned yet)" if lib["new"] else "")
            item = QListWidgetItem(text)
            item.setToolTip(lib["root"])
            self.list.addItem(item)
        self.list.blockSignals(False)
        self.current = -1
        if self.libraries:
            self.list.setCurrentRow(min(select, len(self.libraries) - 1))
        else:
            self._update_buttons()

    def _select(self, row: int) -> None:
        if 0 <= self.current < len(self.libraries):
            self._store()
        self.current = row
        if 0 <= row < len(self.libraries):
            self._show(self.libraries[row])
        self._update_buttons()

    def _show(self, lib: dict) -> None:
        s: ScanSettings = lib["settings"]
        self.root.setText(lib["root"])
        self.exclude.setText(", ".join(s.exclude_dirs))
        self.extensions.setText(", ".join(s.extensions))
        self.extras.setChecked(s.include_extras)
        self.subs.setChecked(s.external_subs)
        self.min_size.setValue(s.min_size_mb)
        self.workers.setValue(s.workers)
        self.cache.setChecked(s.use_cache)

    def _form_settings(self) -> ScanSettings:
        return ScanSettings(
            exclude_dirs=_split(self.exclude.text()),
            extensions=[e.lstrip(".") for e in _split(self.extensions.text())] or ScanSettings().extensions,
            include_extras=self.extras.isChecked(), external_subs=self.subs.isChecked(),
            min_size_mb=float(self.min_size.value()), workers=int(self.workers.value()),
            use_cache=self.cache.isChecked())

    def _store(self) -> None:
        if 0 <= self.current < len(self.libraries):
            self.libraries[self.current]["settings"] = self._form_settings()

    def _update_buttons(self) -> None:
        notes = []
        lib = self.libraries[self.current] if 0 <= self.current < len(self.libraries) else None
        if not ffprobe.ffprobe_path():
            notes.append("ffprobe was not found on this computer; install FFmpeg to scan here.")
        if lib and not os.path.isdir(lib["root"]):
            notes.append("This folder is not reachable on this computer, so scan it where the media is, for "
                         "example on the server with the CLI. Settings saved here go into the catalog file "
                         "you opened, and a scan with that file uses them. Don't save while a scan is "
                         "writing to the same file.")
        self.note.setText(" ".join(notes))
        idle = not self.progress.running
        has_ffprobe = bool(ffprobe.ffprobe_path())
        self.scan_btn.setEnabled(idle and has_ffprobe and lib is not None and os.path.isdir(lib["root"]))
        self.scan_all.setEnabled(idle and has_ffprobe and any(os.path.isdir(x["root"]) for x in self.libraries))
        self.save_btn.setEnabled(idle and lib is not None and not lib["new"])

    def _add_library(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Library folder to add",
                                                  "/media" if os.path.isdir("/media") else "")
        if not folder:
            return
        self._store()
        self.libraries.append({"id": None, "root": folder, "name": os.path.basename(folder) or folder,
                               "settings": ScanSettings(), "new": True})
        self._fill_list(len(self.libraries) - 1)

    # ----- actions ----------------------------------------------------------------

    def save(self) -> bool:
        """Write the settings of existing libraries to the catalog (new ones are stored by their first scan)."""
        self._store()
        try:
            catalog = Catalog(self.catalog, create=False)
        except CatalogError as exc:
            QMessageBox.warning(self, "Scan settings", f"Could not open the catalog for writing.\n\n{exc}")
            return False
        try:
            for lib in self.libraries:
                if not lib["new"]:
                    catalog.set_scan_settings(lib["id"], lib["settings"].to_dict())
        finally:
            catalog.close()
        return True

    def scan_now(self, all_libraries: bool) -> None:
        self._store()
        if any(not lib["new"] for lib in self.libraries) and not self.save():
            return
        targets = [lib for lib in self.libraries if os.path.isdir(lib["root"])] if all_libraries \
            else [self.libraries[self.current]]
        if not targets:
            return
        # A new library is scanned with the form's settings, which the scan then stores.
        changes = targets[0]["settings"].to_dict() if len(targets) == 1 and targets[0]["new"] else None
        self.progress.start(self.catalog, [lib["root"] for lib in targets], changes)
        self._update_buttons()

    def _scan_finished(self, results) -> None:
        if results is not None:
            current = self.current
            self._read_catalog()
            self._fill_list(max(current, 0))
            self.scanned.emit(self.catalog)
        self._update_buttons()

    def closeEvent(self, event) -> None:
        if self.progress.running:
            if QMessageBox.question(self, "Scan", "A scan is running. Cancel it?") != QMessageBox.Yes:
                event.ignore()
                return
            self.progress.stop()
            QThreadPool.globalInstance().waitForDone(30000)
        else:
            self._store()
        super().closeEvent(event)
