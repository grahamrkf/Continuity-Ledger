"""Scan profiles in the GUI: create, edit and run them. Same file and code as `scan --profile`."""

from __future__ import annotations

import copy
import os
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QProgressBar, QPushButton, QSpinBox, QSplitter,
    QVBoxLayout, QWidget,
)

from continuity_ledger.application.scan_profiles import (
    ScanProfile, ScanProfileError, default_scan_profiles_path, load_scan_profiles, run_profile,
    save_scan_profiles,
)
from continuity_ledger.infrastructure import ffprobe


class ScanSignals(QObject):
    progress = Signal(str, int, int, str)
    listing = Signal(str, int, int)
    done = Signal(object)  # list[FolderScan]
    failed = Signal(str)


class ScanTask(QRunnable):
    def __init__(self, profile: ScanProfile, folders: list[str] | None = None):
        super().__init__()
        self.profile, self.folders = profile, folders
        self.stop = threading.Event()
        self.signals = ScanSignals()

    def run(self) -> None:
        try:
            results = run_profile(self.profile, self.folders,
                                  progress=lambda f, d, t, n: self.signals.progress.emit(f, d, t, n),
                                  listing=lambda f, dirs, files: self.signals.listing.emit(f, dirs, files),
                                  cancel=self.stop.is_set)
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
        self.label.setTextInteractionFlags(Qt.TextSelectableByMouse)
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

    def start(self, profile: ScanProfile, folders: list[str] | None = None) -> None:
        self.task = ScanTask(profile, folders)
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

    def _listing(self, folder: str, dirs: int, files: int) -> None:
        self.label.setText(f"Listing {folder}: {dirs} folders, {files} videos so far")

    def _progress(self, folder: str, done: int, total: int, name: str) -> None:
        self.bar.setRange(0, total)
        self.bar.setValue(done)
        self.label.setText(f"{os.path.basename(folder)}: {done} of {total} · {name}")

    def _done(self, results) -> None:
        self.task = None
        added = sum(r.counts["added"] for r in results)
        changed = sum(r.counts["changed"] for r in results)
        missing = sum(r.counts["missing"] for r in results)
        stopped = " Cancelled; files read so far were kept." if any(r.cancelled for r in results) else ""
        self.label.setText(f"Done: {added} added, {changed} changed, {missing} now missing.{stopped}")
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
    """List of scan profiles with a form for the selected one, Save and Scan now."""

    scanned = Signal(str)  # catalog path that was updated

    def __init__(self, parent=None, catalog: str | None = None, path: Path | None = None):
        super().__init__(parent)
        self.setWindowTitle("Scan profiles")
        self.resize(900, 560)
        self.path = path or default_scan_profiles_path()
        self.default_catalog = catalog or ""
        try:
            self.profiles = load_scan_profiles(self.path if self.path.exists() else None)
        except ScanProfileError as exc:
            QMessageBox.warning(self, "Scan profiles", f"{exc}\n\nStarting with an empty list.")
            self.profiles = {}
        self.current: str | None = None

        self.list = QListWidget()
        self.list.currentItemChanged.connect(self._select)
        new = QPushButton("New")
        new.clicked.connect(self._new)
        dup = QPushButton("Duplicate")
        dup.clicked.connect(self._duplicate)
        delete = QPushButton("Delete")
        delete.clicked.connect(self._delete)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.addWidget(self.list)
        buttons = QHBoxLayout()
        for b in (new, dup, delete):
            buttons.addWidget(b)
        lv.addLayout(buttons)

        form = QWidget()
        f = QFormLayout(form)
        self.name = QLineEdit()
        self.folders = QListWidget()
        self.folders.setMaximumHeight(110)
        add = QPushButton("Add folder…")
        add.clicked.connect(self._add_folder)
        remove = QPushButton("Remove")
        remove.clicked.connect(lambda: [self.folders.takeItem(self.folders.row(i))
                                        for i in self.folders.selectedItems()])
        fb = QHBoxLayout()
        fb.addWidget(add)
        fb.addWidget(remove)
        fb.addStretch(1)
        folder_box = QVBoxLayout()
        folder_box.addWidget(self.folders)
        folder_box.addLayout(fb)
        self.catalog = QLineEdit()
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse_catalog)
        cat_row = QHBoxLayout()
        cat_row.addWidget(self.catalog, 1)
        cat_row.addWidget(browse)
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
        f.addRow("Name", self.name)
        f.addRow("Folders", folder_box)
        f.addRow("Catalog", cat_row)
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
        split.setSizes([240, 660])
        self.progress = ScanProgress()
        self.progress.finished.connect(self._scan_finished)
        bb = QDialogButtonBox()
        self.save_btn = bb.addButton("Save", QDialogButtonBox.ApplyRole)
        self.save_btn.clicked.connect(self.save)
        self.scan_btn = bb.addButton("Scan now", QDialogButtonBox.AcceptRole)
        self.scan_btn.clicked.connect(self.scan_now)
        close = bb.addButton(QDialogButtonBox.Close)
        close.clicked.connect(self.close)
        lay = QVBoxLayout(self)
        lay.addWidget(split, 1)
        lay.addWidget(QLabel(f"Saved in {self.path} · also used by: continuity-ledger scan --profile NAME"))
        lay.addWidget(self.progress)
        lay.addWidget(bb)
        self._fill_list()
        if not self.profiles:
            self._new()

    # ----- list -------------------------------------------------------------------

    def _fill_list(self, select: str | None = None) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        for name in self.profiles:
            self.list.addItem(QListWidgetItem(name))
        self.list.blockSignals(False)
        names = list(self.profiles)
        if names:
            self.list.setCurrentRow(names.index(select) if select in names else 0)

    def _select(self, item, previous) -> None:
        if previous is not None and self.current in self.profiles:
            self._store()
        self.current = item.text() if item else None
        if self.current in self.profiles:
            self._show(self.profiles[self.current])

    def _unique(self, base: str) -> str:
        name, n = base, 2
        while name in self.profiles:
            name, n = f"{base} {n}", n + 1
        return name

    def _new(self) -> None:
        if self.current in self.profiles:
            self._store()
        name = self._unique("new profile")
        self.profiles[name] = ScanProfile(name, [], self.default_catalog)
        self._fill_list(name)

    def _duplicate(self) -> None:
        if self.current not in self.profiles:
            return
        self._store()
        clone = copy.deepcopy(self.profiles[self.current])
        clone.name = self._unique(f"{clone.name} copy")
        self.profiles[clone.name] = clone
        self._fill_list(clone.name)

    def _delete(self) -> None:
        if self.current in self.profiles:
            del self.profiles[self.current]
            self.current = None
            self._fill_list()

    # ----- form -------------------------------------------------------------------

    def _show(self, p: ScanProfile) -> None:
        self.name.setText(p.name)
        self.folders.clear()
        for folder in p.folders:
            self._folder_item(folder)
        self.catalog.setText(p.catalog)
        self.exclude.setText(", ".join(p.exclude_dirs))
        self.extensions.setText(", ".join(p.extensions))
        self.extras.setChecked(p.include_extras)
        self.subs.setChecked(p.external_subs)
        self.min_size.setValue(p.min_size_mb)
        self.workers.setValue(p.workers)
        self.cache.setChecked(p.use_cache)
        self._update_note()

    def _folder_item(self, folder: str) -> None:
        item = QListWidgetItem(folder)
        reachable = os.path.isdir(os.path.expanduser(folder))
        item.setToolTip("reachable" if reachable else "not reachable on this computer")
        if not reachable:
            item.setText(f"{folder}   (not reachable here)")
            item.setData(Qt.UserRole, folder)
        self.folders.addItem(item)

    def _folders(self) -> list[str]:
        return [self.folders.item(i).data(Qt.UserRole) or self.folders.item(i).text()
                for i in range(self.folders.count())]

    def _store(self) -> None:
        old = self.current
        p = self.profiles.get(old)
        if p is None:
            return
        p.folders = self._folders()
        p.catalog = self.catalog.text().strip()
        p.exclude_dirs = _split(self.exclude.text())
        p.extensions = [e.lstrip(".") for e in _split(self.extensions.text())] or p.extensions
        p.include_extras = self.extras.isChecked()
        p.external_subs = self.subs.isChecked()
        p.min_size_mb = float(self.min_size.value())
        p.workers = int(self.workers.value())
        p.use_cache = self.cache.isChecked()
        new = self.name.text().strip() or old
        if new != old:
            new = self._unique(new) if new in self.profiles else new
            p.name = new
            self.profiles = {(new if k == old else k): v for k, v in self.profiles.items()}
            self.current = new
            item = self.list.currentItem()
            if item:
                item.setText(new)

    def _update_note(self) -> None:
        missing = [f for f in self._folders() if not os.path.isdir(os.path.expanduser(f))]
        notes = []
        if not ffprobe.ffprobe_path():
            notes.append("ffprobe was not found on this computer; install FFmpeg to scan.")
        if missing:
            notes.append(f"{len(missing)} folder(s) are not reachable here; scan them on a computer that "
                         "has the media, for example with the CLI.")
        self.note.setText(" ".join(notes))
        self.scan_btn.setEnabled(not notes and bool(self._folders()) and not self.progress.running)

    def _add_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Folder to scan", "/media" if os.path.isdir("/media") else "")
        if folder:
            self._folder_item(folder)
            self._update_note()

    def _browse_catalog(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Catalog to update", self.catalog.text() or str(Path.home()),
                                              "Catalogs (*.sqlite);;All files (*)",
                                              options=QFileDialog.DontConfirmOverwrite)
        if path:
            self.catalog.setText(path)

    # ----- actions ----------------------------------------------------------------

    def save(self) -> bool:
        self._store()
        try:
            save_scan_profiles(self.profiles, self.path)
        except (ScanProfileError, OSError) as exc:
            QMessageBox.warning(self, "Scan profiles", f"Could not save.\n\n{exc}")
            return False
        self._fill_list(self.current)
        return True

    def scan_now(self) -> None:
        if not self.save() or self.current not in self.profiles:
            return
        profile = self.profiles[self.current]
        if not profile.catalog:
            QMessageBox.information(self, "Scan", "Choose the catalog this profile updates.")
            return
        self.scan_btn.setEnabled(False)
        self.progress.start(profile)

    def _scan_finished(self, results) -> None:
        self._update_note()
        if results is not None and self.current in self.profiles:
            self.scanned.emit(os.path.expanduser(self.profiles[self.current].catalog))

    def closeEvent(self, event) -> None:
        if self.progress.running:
            if QMessageBox.question(self, "Scan", "A scan is running. Cancel it?") != QMessageBox.Yes:
                event.ignore()
                return
            self.progress.stop()
            QThreadPool.globalInstance().waitForDone(30000)
        super().closeEvent(event)
