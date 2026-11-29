"""Continuity Ledger desktop GUI: a read-only viewer over a library catalog.

Run with ``continuity-ledger-gui [CATALOG]`` or ``python -m continuity_ledger.gui``.
"""

from __future__ import annotations

import argparse
import html
import os
import sys
import tempfile
import tomllib
from pathlib import Path

from PySide6.QtCore import QItemSelection, QItemSelectionModel, QObject, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtGui import QAction, QActionGroup, QBrush, QColor, QKeySequence, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QMenu, QStyleFactory, QCheckBox, QComboBox, QFileDialog, QHeaderView, QLabel, QLineEdit,
    QMainWindow, QMessageBox, QSplitter, QTextBrowser, QToolBar, QTreeView, QTreeWidget, QTreeWidgetItem,
    QWidget,
)

from continuity_ledger import __version__
from continuity_ledger.application.issues import PRIORITIES, Issue
from continuity_ledger.application.library_view import (
    RANK, FileRow, GroupView, LibraryInfo, LibraryTree, LibraryView, default_rules,
)
from continuity_ledger.application.rules import PRESETS, RulesError, RuleSet, default_rules_path
from continuity_ledger.gui.models import FileTreeModel, Node, counts_text, set_theme, theme
from continuity_ledger.infrastructure.catalog import CatalogError
from continuity_ledger.reports.tables import KIND_TEXT, display_show, episode_range, short_names, track_text

APP_NAME = "Continuity Ledger"
SETTINGS = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "continuity-ledger" / "gui.toml"
FILTERS = [("All files", None), ("Files with issues", "low"), ("Medium and above", "medium"),
           ("High and above", "high")]


# ----- settings (a small TOML file, readable and portable) ---------------------------

def load_settings() -> dict:
    try:
        return tomllib.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def save_settings(settings: dict) -> None:
    lines = ["# Continuity Ledger GUI settings"]
    for key, value in settings.items():
        if isinstance(value, list):
            items = ", ".join('"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"' for v in value)
            lines.append(f"{key} = [{items}]")
        elif isinstance(value, bool):
            lines.append(f"{key} = {'true' if value else 'false'}")
        else:
            lines.append(f'{key} = "' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"')
    try:
        SETTINGS.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError:
        pass


# ----- background audits ----------------------------------------------------------------

class AuditSignals(QObject):
    ready = Signal(int, int, object)  # generation, library index, LibraryTree
    failed = Signal(int, int, str)
    finished = Signal(int)


class AuditTask(QRunnable):
    """Audits every library of the catalog in turn, reporting each as soon as it is done."""

    def __init__(self, view: LibraryView, libraries: list[LibraryInfo], rules: RuleSet, generation: int):
        super().__init__()
        self.view, self.libraries, self.rules, self.generation = view, libraries, rules, generation
        self.signals = AuditSignals()

    def run(self) -> None:
        for i, info in enumerate(self.libraries):
            try:
                tree = self.view.audit_library(info, self.rules)
            except Exception as exc:  # one bad library must not stop the others
                self.signals.failed.emit(self.generation, i, f"{type(exc).__name__}: {exc}")
            else:
                self.signals.ready.emit(self.generation, i, tree)
        self.signals.finished.emit(self.generation)


# ----- main window ----------------------------------------------------------------------

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = load_settings()
        self.view: LibraryView | None = None
        self.libraries: list[LibraryInfo] = []
        self.trees: dict[int, LibraryTree] = {}
        self.generation = 0
        self.rules_path: str | None = self.settings.get("rules_file") or None
        self.preset: str | None = None
        self.rules: RuleSet = self._load_rules()
        self.pool = QThreadPool.globalInstance()
        self.scope: tuple = ()  # (library index,) / (library, show) / (library, show, group)
        self.setWindowTitle(APP_NAME)
        self.resize(1500, 900)
        self._build()
        self._update_recent_menu()

    # ----- layout ----------------------------------------------------------------------

    def _build(self) -> None:
        self.nav = QTreeWidget()
        self.nav.setHeaderLabels(["Library", "Issues"])
        self.nav.setColumnWidth(0, 230)
        self.nav.itemSelectionChanged.connect(self._nav_changed)
        self.nav.setAccessibleName("Libraries, shows and seasons")

        self.model = FileTreeModel(self)
        self.files = QTreeView()
        self.files.setModel(self.model)
        self.files.setUniformRowHeights(True)
        self.files.setAlternatingRowColors(False)
        self.files.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.files.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.files.setTextElideMode(Qt.ElideRight)
        self.files.setWordWrap(False)
        self.files.setAccessibleName("Files")
        self.files.header().setStretchLastSection(False)
        self.files.selectionModel().selectionChanged.connect(self._file_selected)

        self.issues = QTreeWidget()
        self.issues.setHeaderLabels(["Issue", "Files", "Expected", "Found", "Rule"])
        self.issues.setColumnWidth(0, 330)
        self.issues.setColumnWidth(1, 110)
        self.issues.setColumnWidth(2, 140)
        self.issues.setColumnWidth(3, 140)
        self.issues.itemSelectionChanged.connect(self._issue_selected)
        self.issues.setAccessibleName("Issues by priority")

        self.details = QTextBrowser()
        self.details.setOpenLinks(False)
        self.details.setAccessibleName("Details")

        bottom = QSplitter(Qt.Horizontal)
        bottom.addWidget(self.issues)
        bottom.addWidget(self.details)
        bottom.setSizes([800, 500])
        centre = QSplitter(Qt.Vertical)
        centre.addWidget(self.files)
        centre.addWidget(bottom)
        centre.setSizes([600, 300])
        main = QSplitter(Qt.Horizontal)
        main.addWidget(self.nav)
        main.addWidget(centre)
        main.setSizes([300, 1200])
        self.setCentralWidget(main)

        bar = QToolBar("Filters")
        bar.setMovable(False)
        self.addToolBar(bar)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search shows and files…")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(320)
        self.search.textChanged.connect(self._refresh_files)
        bar.addWidget(self.search)
        self.level_filter = QComboBox()
        for label, _ in FILTERS:
            self.level_filter.addItem(label)
        self.level_filter.currentIndexChanged.connect(self._refresh_files)
        bar.addWidget(self.level_filter)
        self.show_all = QCheckBox("Show all values")
        self.show_all.setToolTip("Fill every cell, instead of leaving values the header already shows blank")
        self.show_all.toggled.connect(self.model.set_show_all)
        bar.addWidget(self.show_all)
        bar.addSeparator()
        bar.addWidget(QLabel(" Rules: "))
        self.preset_box = QComboBox()
        self.preset_box.addItem("from rules file" if self.rules.source else f"{self.rules.preset} (default)")
        for p in PRESETS:
            self.preset_box.addItem(p)
        self.preset_box.setToolTip("strict reports every difference; standard leaves out the usual noise")
        self.preset_box.currentIndexChanged.connect(self._preset_changed)
        bar.addWidget(self.preset_box)

        self.mode_label = QLabel()
        self.statusBar().addPermanentWidget(self.mode_label)
        from continuity_ledger.gui.scan_dialog import ScanProgress
        self.scan_progress = ScanProgress()
        self.scan_progress.setMaximumWidth(520)
        self.scan_progress.finished.connect(self._rescan_finished)
        self.statusBar().addWidget(self.scan_progress, 1)
        self.nav.setContextMenuPolicy(Qt.CustomContextMenu)
        self.nav.customContextMenuRequested.connect(self._nav_menu)
        self.issues.setContextMenuPolicy(Qt.CustomContextMenu)
        self.issues.customContextMenuRequested.connect(self._issue_menu)
        self._menus()

    def _menus(self) -> None:
        file_menu = self.menuBar().addMenu("&File")
        act = QAction("&Open catalog…", self, shortcut=QKeySequence.Open, triggered=self.choose_catalog)
        file_menu.addAction(act)
        file_menu.addAction(QAction("Open &demo catalog", self, triggered=self.open_demo))
        self.recent_menu = file_menu.addMenu("Open &recent")
        file_menu.addSeparator()
        file_menu.addAction(QAction("&Quit", self, shortcut=QKeySequence.Quit, triggered=self.close))
        view_menu = self.menuBar().addMenu("&View")
        view_menu.addAction(QAction("Expand all", self, triggered=self.files.expandAll))
        view_menu.addAction(QAction("Collapse to seasons", self, triggered=lambda: self.files.expandToDepth(0)))
        view_menu.addSeparator()
        theme_menu = view_menu.addMenu("&Theme")
        group = QActionGroup(self)
        for name, label in (("system", "Follow the system"), ("light", "Light"), ("dark", "Dark")):
            act = QAction(label, self, checkable=True, triggered=lambda _=False, n=name: self.set_theme(n))
            act.setChecked(self.settings.get("theme", "system") == name)
            group.addAction(act)
            theme_menu.addAction(act)
        scan_menu = self.menuBar().addMenu("&Scan")
        scan_menu.addAction(QAction("Scan &profiles…", self, triggered=self.scan_profiles))
        rules_menu = self.menuBar().addMenu("&Rules")
        rules_menu.addAction(QAction("&Edit rules…", self, shortcut=QKeySequence("Ctrl+R"),
                                     triggered=lambda: self.edit_rules()))
        rules_menu.addSeparator()
        rules_menu.addAction(QAction("Use rules &file…", self, triggered=self.choose_rules))
        rules_menu.addAction(QAction("&Reload rules", self, shortcut=QKeySequence("F5"), triggered=self.reload_rules))
        rules_menu.addAction(QAction("Use &no rules file", self, triggered=self.clear_rules))
        help_menu = self.menuBar().addMenu("&Help")
        help_menu.addAction(QAction("&About", self, triggered=self.about))

    # ----- catalogs --------------------------------------------------------------------

    def choose_catalog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open catalog", str(Path.home()),
                                              "Catalogs (*.sqlite *.db *.sqlite3);;All files (*)")
        if path:
            self.open_catalog(path)

    def open_demo(self) -> None:
        from continuity_ledger.demo import write_demo_catalog
        path = write_demo_catalog(Path(tempfile.gettempdir()) / "continuity-ledger-demo.sqlite")
        self.open_catalog(str(path), remember=False)

    def open_catalog(self, path: str, remember: bool = True) -> bool:
        try:
            view = LibraryView(path)
            libraries = view.libraries()
        except (CatalogError, OSError) as exc:
            QMessageBox.warning(self, APP_NAME, f"Could not open the catalog.\n\n{exc}")
            return False
        if self.view is not None:
            self.view.close()
        self.view, self.libraries, self.trees = view, libraries, {}
        self.setWindowTitle(f"{Path(path).name} — {APP_NAME}")
        if remember:
            recent = [p for p in self.settings.get("recent", []) if p != path]
            self.settings["recent"] = [path, *recent][:8]
            save_settings(self.settings)
            self._update_recent_menu()
        self._fill_nav()
        self._start_audit()
        return True

    def _update_recent_menu(self) -> None:
        self.recent_menu.clear()
        recent = self.settings.get("recent", [])
        for path in recent:
            self.recent_menu.addAction(QAction(path, self, triggered=lambda _=False, p=path: self.open_catalog(p)))
        self.recent_menu.setEnabled(bool(recent))

    # ----- rules -----------------------------------------------------------------------

    def _load_rules(self) -> RuleSet:
        try:
            return default_rules(self.preset, self.rules_path)
        except RulesError as exc:
            QMessageBox.warning(None, APP_NAME, f"The rules file has a problem; using the default preset.\n\n{exc}")
            return default_rules(self.preset, os.devnull + ".none")

    def choose_rules(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Audit rules file", str(SETTINGS.parent),
                                              "TOML (*.toml);;All files (*)")
        if path:
            self.rules_path = path
            self.settings["rules_file"] = path
            save_settings(self.settings)
            self.reload_rules()

    def clear_rules(self) -> None:
        self.rules_path = os.devnull + ".none"
        self.settings.pop("rules_file", None)
        save_settings(self.settings)
        self.reload_rules()

    def reload_rules(self) -> None:
        self.rules = self._load_rules()
        self._start_audit()

    def _scope_names(self):
        """Library roots and (show folder, library root) pairs from the audited catalog."""
        roots = [i.root for i in self.libraries]
        shows = [(s.name, t.info.root) for t in self.trees.values() for s in t.shows
                 if s.groups and s.groups[0].audit.group.how == "season"]
        return roots, shows

    def edit_rules(self, scope: str | None = None) -> None:
        from continuity_ledger.gui.rules_dialog import RulesDialog
        if scope is None and len(self.scope) >= 2 and self.scope[0] in self.trees and isinstance(self.scope[1], int):
            show = self.trees[self.scope[0]].shows[self.scope[1]]
            scope = f"show:{show.name}"
        roots, shows = self._scope_names()
        path = Path(self.rules.source) if self.rules.source else default_rules_path()
        dialog = RulesDialog(self.rules, roots, shows, self, path=path, scope=scope)
        dialog.applied.connect(self._rules_applied)
        dialog.exec()

    def _rules_applied(self, rules: RuleSet) -> None:
        if rules.source and rules.source != self.rules_path:
            self.rules_path = rules.source
            self.settings["rules_file"] = rules.source
            save_settings(self.settings)
        self.rules = rules
        self.preset = None
        self.preset_box.blockSignals(True)
        self.preset_box.setItemText(0, "from rules file" if rules.source else f"{rules.preset}")
        self.preset_box.setCurrentIndex(0)
        self.preset_box.blockSignals(False)
        self._start_audit()

    def _issue_menu(self, pos) -> None:
        item = self.issues.itemAt(pos)
        issue = item.data(0, Qt.UserRole) if item else None
        if not isinstance(issue, Issue) or not issue.rule or issue.rule not in _checks():
            return
        tree = self.trees.get(self.scope[0]) if self.scope else None
        label = _checks()[issue.rule].label
        menu = QMenu(self)
        scopes = []
        if issue.show:
            scopes.append((f"for {display_show(issue.show)}", f"show:{issue.show}"))
        if tree is not None:
            scopes.append((f"in {tree.info.name}", f"library:{tree.info.root}"))
        scopes.append(("everywhere", "global"))
        for verb, level in (("Don't report", "off"), ("Lower to low", "low"), ("Raise to high", "high")):
            sub = menu.addMenu(f"{verb}: {label}")
            for text, scope in scopes:
                sub.addAction(text, lambda s=scope, lv=level: self._override(s, issue.rule, lv))
        menu.addSeparator()
        if issue.show:
            menu.addAction(f"Edit rules for {display_show(issue.show)}…",
                           lambda: self.edit_rules(f"show:{issue.show}"))
        menu.addAction("Edit rules…", lambda: self.edit_rules("global"))
        menu.exec(self.issues.viewport().mapToGlobal(pos))

    def _override(self, scope: str, check: str, level: str) -> None:
        from continuity_ledger.gui.rules_dialog import save_rules
        rules = self.rules.with_override(scope, check, level)
        path = Path(self.rules.source) if self.rules.source else default_rules_path()
        try:
            save_rules(rules, path)
        except (RulesError, OSError) as exc:
            QMessageBox.warning(self, APP_NAME, f"Could not save the rule.\n\n{exc}")
            return
        self.statusBar().showMessage(f"{check} set to {level} ({scope}) in {path}. Rules → Edit rules to change it.",
                                     15000)
        self._rules_applied(rules)

    # ----- scanning ----------------------------------------------------------------------

    def scan_profiles(self) -> None:
        from continuity_ledger.gui.scan_dialog import ScanDialog
        dialog = ScanDialog(self, catalog=str(self.view.path) if self.view else None)
        dialog.scanned.connect(self._catalog_updated)
        dialog.exec()

    def _catalog_updated(self, path: str) -> None:
        if self.view is not None and Path(path).resolve() == self.view.path.resolve():
            self._reopen()

    def _reopen(self) -> None:
        """Read the catalog again after a scan, keeping the selection."""
        scope = self.scope
        if self.open_catalog(str(self.view.path), remember=False):
            self.scope = scope

    def _nav_menu(self, pos) -> None:
        item = self.nav.itemAt(pos)
        scope = tuple(item.data(0, Qt.UserRole)) if item else ()
        if not scope or scope[0] not in self.trees or (len(scope) > 1 and scope[1] == "unreadable"):
            return
        tree = self.trees[scope[0]]
        folder, name = tree.info.root, tree.info.name
        if len(scope) >= 2:
            show = tree.shows[scope[1]]
            group = show.groups[scope[2]] if len(scope) == 3 else show.groups[0]
            if group.audit.group.how != "season":
                return
            parts = group.audit.group.key.split("/")
            folder = os.path.join(tree.info.root, *(parts if len(scope) == 3 else parts[:-1]))
            name = group.title if len(scope) == 3 else show.title
        menu = QMenu(self)
        act = menu.addAction(f"Re-scan {name}", lambda: self.rescan(folder))
        reachable = os.path.isdir(folder)
        act.setEnabled(reachable and not self.scan_progress.running and self.view is not None)
        if not reachable:
            act.setText(f"Re-scan {name} (folder not reachable here)")
        if len(scope) >= 2:
            show = tree.shows[scope[1]]
            menu.addAction(f"Edit rules for {show.title}…", lambda: self.edit_rules(f"show:{show.name}"))
        menu.exec(self.nav.viewport().mapToGlobal(pos))

    def rescan(self, folder: str) -> None:
        """Re-scan one folder into the open catalog, with the settings of a profile that covers it."""
        from continuity_ledger.application.scan_profiles import ScanProfile, ScanProfileError, load_scan_profiles
        try:
            profiles = load_scan_profiles()
        except ScanProfileError:
            profiles = {}
        here = Path(self.view.path).resolve()
        base = next((p for p in profiles.values()
                     if p.catalog and Path(p.catalog).expanduser().resolve() == here
                     and any(folder == f or folder.startswith(f.rstrip("/") + "/") for f in p.folders)), None)
        profile = ScanProfile("re-scan", [folder], str(here)) if base is None else \
            ScanProfile(**{**base.__dict__, "name": "re-scan", "folders": [folder], "catalog": str(here)})
        self.scan_progress.start(profile)

    def _rescan_finished(self, results) -> None:
        if results is not None and self.view is not None:
            self._reopen()

    def _preset_changed(self, index: int) -> None:
        self.preset = None if index == 0 else PRESETS[index - 1]
        self.reload_rules()

    # ----- auditing --------------------------------------------------------------------

    def _start_audit(self) -> None:
        if self.view is None:
            return
        self.generation += 1
        self.trees = {}
        task = AuditTask(self.view, self.libraries, self.rules, self.generation)
        task.signals.ready.connect(self._library_ready)
        task.signals.failed.connect(self._library_failed)
        task.signals.finished.connect(self._audit_finished)
        self._task = task  # keep the signals alive
        self.statusBar().showMessage(f"Auditing {len(self.libraries)} libraries from the catalog…")
        self._update_mode()
        self.pool.start(task)

    def _library_ready(self, generation: int, index: int, tree: LibraryTree) -> None:
        if generation != self.generation:
            return
        self.trees[index] = tree
        self._fill_library_item(index)
        if self.scope and self.scope[0] == index:
            self._refresh_files()
        elif not self.scope and index == 0:
            self.nav.setCurrentItem(self.nav.topLevelItem(0))

    def _library_failed(self, generation: int, index: int, message: str) -> None:
        if generation == self.generation:
            item = self.nav.topLevelItem(index)
            item.setText(1, "failed")
            item.setToolTip(1, message)

    def _audit_finished(self, generation: int) -> None:
        if generation == self.generation:
            files = sum(len(g.rows) for t in self.trees.values() for s in t.shows for g in s.groups)
            self.statusBar().showMessage(f"Audited {files} files from the catalog (no media accessed).", 10000)

    def _update_mode(self) -> None:
        if self.view is None:
            self.mode_label.setText("No catalog")
            return
        reachable = [i.name for i in self.libraries if i.reachable]
        media = "media reachable" if reachable else "offline: media not reachable"
        if reachable and len(reachable) < len(self.libraries):
            media = f"media reachable for {', '.join(reachable)}"
        rules = self.rules.source or "no rules file"
        self.mode_label.setText(f"{self.view.path.name} · read-only · {media} · rules: {self.rules.preset}"
                                f" ({rules})")

    # ----- navigation tree -------------------------------------------------------------

    def _fill_nav(self) -> None:
        self.nav.clear()
        self.scope = ()
        for info in self.libraries:
            item = QTreeWidgetItem([info.name, "…"])
            item.setData(0, Qt.UserRole, (len(self.nav.findItems("*", Qt.MatchWildcard)),))
            item.setToolTip(0, f"{info.root}\n{info.files} files"
                            + (f", {info.missing} missing" if info.missing else "")
                            + (f"\nlast scan {info.last_scan}" if info.last_scan else ""))
            self.nav.addTopLevelItem(item)
        for i in range(self.nav.topLevelItemCount()):
            self.nav.topLevelItem(i).setData(0, Qt.UserRole, (i,))

    def _fill_library_item(self, index: int) -> None:
        tree = self.trees[index]
        item = self.nav.topLevelItem(index)
        selected = self.scope
        self.nav.blockSignals(True)
        item.takeChildren()
        _badge(item, tree.level, tree.counts)
        for s, show in enumerate(tree.shows):
            child = QTreeWidgetItem([show.title])
            child.setData(0, Qt.UserRole, (index, s))
            child.setToolTip(0, f"{show.name}\n{show.files} files · {counts_text(show.counts)}")
            _badge(child, show.level, show.counts)
            item.addChild(child)
            if len(show.groups) > 1 or show.groups[0].audit.group.how == "season":
                for g, group in enumerate(show.groups):
                    leaf = QTreeWidgetItem([group.title])
                    leaf.setData(0, Qt.UserRole, (index, s, g))
                    _badge(leaf, group.level, group.counts)
                    if group.audit.ignored:
                        leaf.setText(1, "ignored")
                        leaf.setToolTip(1, group.audit.ignored)
                    child.addChild(leaf)
        if tree.unreadable:
            bad = QTreeWidgetItem(["Unreadable files"])
            bad.setData(0, Qt.UserRole, (index, "unreadable"))
            _badge(bad, "critical", {"critical": len(tree.unreadable)})
            item.addChild(bad)
        item.setExpanded(True)
        self.nav.blockSignals(False)
        if selected and selected[0] == index:
            self._select_scope(selected)

    def _select_scope(self, scope: tuple) -> None:
        def walk(item):
            if item.data(0, Qt.UserRole) == scope:
                return item
            for i in range(item.childCount()):
                found = walk(item.child(i))
                if found:
                    return found
            return None
        for i in range(self.nav.topLevelItemCount()):
            found = walk(self.nav.topLevelItem(i))
            if found:
                self.nav.blockSignals(True)
                self.nav.setCurrentItem(found)
                self.nav.blockSignals(False)
                return

    def _nav_changed(self) -> None:
        items = self.nav.selectedItems()
        self.scope = tuple(items[0].data(0, Qt.UserRole)) if items else ()
        self._refresh_files()

    # ----- file table and issues -------------------------------------------------------

    def _scope_shows(self):
        if not self.scope or self.scope[0] not in self.trees:
            return [], []
        tree = self.trees[self.scope[0]]
        if len(self.scope) == 2 and self.scope[1] == "unreadable":
            return [], tree.unreadable
        shows = tree.shows
        if len(self.scope) >= 2:
            shows = [shows[self.scope[1]]]
        if len(self.scope) == 3:
            show = shows[0]
            shows = [type(show)(show.name, [show.groups[self.scope[2]]], show.shared)]
        issues = [i for s in shows for g in s.groups for i in g.issues]
        if len(self.scope) == 1:
            issues += tree.unreadable
        return shows, issues

    def _refresh_files(self) -> None:
        shows, issues = self._scope_shows()
        minimum = FILTERS[self.level_filter.currentIndex()][1]
        text = self.search.text().strip().casefold()

        def keep(row: FileRow) -> bool:
            if minimum and (row.level is None or RANK[row.level] > RANK[minimum]):
                return False
            return not text or text in row.relative_path.casefold()

        filtering = bool(minimum or text)
        if text:
            shows = [s for s in shows if True]
        self.model.set_content(shows, keep if filtering else None)
        self._size_columns()
        self.files.expandAll() if (len(self.scope) >= 2 or filtering) else self.files.expandToDepth(1)
        for r in range(self.model.rowCount()):
            self.files.setFirstColumnSpanned(r, self.files.rootIndex(), True)
        self._fill_issues(issues, shows)
        self._update_mode()
        self.details.clear()
        if len(self.scope) == 2 and self.scope[1] == "unreadable":
            self.details.setHtml(_unreadable_html(issues))

    def _size_columns(self) -> None:
        header = self.files.header()
        widths = [260, 75, 190] + [190] * self.model.audio_slots + [150] * self.model.sub_slots + [70, 80]
        for col, width in enumerate(widths):
            header.setSectionResizeMode(col, QHeaderView.Interactive)
            self.files.setColumnWidth(col, width)

    def _fill_issues(self, issues: list[Issue], shows=()) -> None:
        self.issues.clear()
        episodes = {r.relative_path: r.episode for s in shows for g in s.groups for r in g.rows}
        by_level: dict[str, list[Issue]] = {}
        for issue in issues:
            by_level.setdefault(issue.priority, []).append(issue)
        for level in PRIORITIES:
            group = by_level.get(level)
            if not group:
                continue
            top = QTreeWidgetItem([f"{level.capitalize()} ({len(group)})"])
            top.setForeground(0, QBrush(QColor(theme().level_text[level])))
            top.setBackground(0, QBrush(QColor(theme().level_fill[level])))
            font = top.font(0)
            font.setBold(True)
            top.setFont(0, font)
            self.issues.addTopLevelItem(top)
            for issue in group:
                what = KIND_TEXT.get(issue.kind, issue.kind.replace("_", " "))
                show = display_show(issue.show) if len(self.scope) < 2 else ""
                where = " · ".join(x for x in (show, issue.season) if x) or issue.group
                names = [episodes.get(f, os.path.basename(f)) for f in issue.files]
                files = (episode_range(names) or f"{len(names)} files") if len(names) > 1 else \
                    (names[0] if names else "")
                child = QTreeWidgetItem([f"{where} — {what}: {issue.subject}", files, issue.baseline,
                                         issue.actual, issue.rule])
                tip = f"{issue.count} file(s)\n" + "\n".join(issue.files[:20])
                if issue.note:
                    tip = f"{issue.note}\n\n{tip}"
                child.setToolTip(0, tip)
                child.setToolTip(4, f"{issue.rule}, set by {issue.rule_source}" if issue.rule_source else issue.rule)
                child.setData(0, Qt.UserRole, issue)
                top.addChild(child)
            top.setExpanded(level in ("critical", "high") or len(issues) < 40)

    def _issue_selected(self) -> None:
        items = self.issues.selectedItems()
        issue = items[0].data(0, Qt.UserRole) if items else None
        if not isinstance(issue, Issue):
            return
        indexes = self.model.file_indexes(set(issue.files), issue.group)
        if not indexes:
            return
        selection = QItemSelection()
        for idx in indexes:
            selection.select(idx, idx.siblingAtColumn(self.model.columnCount() - 1))
        self.files.selectionModel().select(selection, QItemSelectionModel.ClearAndSelect)
        self.files.scrollTo(indexes[0], QAbstractItemView.PositionAtCenter)

    def _file_selected(self) -> None:
        rows = self.files.selectionModel().selectedRows()
        if not rows:
            return
        node: Node = self.model.node(rows[0])
        if node.kind == "file":
            self.details.setHtml(_file_html(node.payload, node.group))
        elif node.kind == "group":
            self.details.setHtml(_group_html(node.payload))
        else:
            self.details.setHtml(_show_html(node.payload))

    def set_theme(self, name: str) -> None:
        self.settings["theme"] = name
        save_settings(self.settings)
        apply_theme(QApplication.instance(), name)
        self._refresh_files()
        for i in range(self.nav.topLevelItemCount()):
            if i in self.trees:
                self._fill_library_item(i)

    def about(self) -> None:
        QMessageBox.about(self, APP_NAME, f"<b>{APP_NAME}</b> {__version__}<br>Read-only viewer for library "
                          "catalogs. Nothing here changes your media or the catalog.")

    def closeEvent(self, event) -> None:
        self.generation += 1
        self.pool.waitForDone(3000)
        if self.view is not None:
            self.view.close()
        super().closeEvent(event)


_SYSTEM_STYLE: str | None = None
_SYSTEM_PALETTE: QPalette | None = None


def _palette(dark: bool) -> QPalette:
    pal = QPalette()
    if dark:
        colors = {QPalette.Window: "#1f2329", QPalette.WindowText: "#e8eaed", QPalette.Base: "#181b20",
                  QPalette.AlternateBase: "#20252c", QPalette.Text: "#e8eaed", QPalette.Button: "#2a3038",
                  QPalette.ButtonText: "#e8eaed", QPalette.ToolTipBase: "#2a3038", QPalette.ToolTipText: "#e8eaed",
                  QPalette.Highlight: "#2f6fb3", QPalette.HighlightedText: "#ffffff",
                  QPalette.PlaceholderText: "#8a96a3", QPalette.Link: "#7ab7ff"}
    else:
        colors = {QPalette.Window: "#f3f4f6", QPalette.WindowText: "#1f2328", QPalette.Base: "#ffffff",
                  QPalette.AlternateBase: "#f6f8fa", QPalette.Text: "#1f2328", QPalette.Button: "#eceef1",
                  QPalette.ButtonText: "#1f2328", QPalette.ToolTipBase: "#ffffe8", QPalette.ToolTipText: "#1f2328",
                  QPalette.Highlight: "#2f6fb3", QPalette.HighlightedText: "#ffffff",
                  QPalette.PlaceholderText: "#7a8692", QPalette.Link: "#1a5fb4"}
    for role, color in colors.items():
        pal.setColor(role, QColor(color))
    for role in (QPalette.Text, QPalette.WindowText, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, QColor("#7a8692"))
    return pal


def apply_theme(app: QApplication, name: str) -> None:
    """``system`` keeps the desktop's own style and colours; ``light`` and ``dark`` use Qt's
    Fusion style with a fixed palette, so the GUI looks the same on every desktop."""
    global _SYSTEM_STYLE, _SYSTEM_PALETTE
    if _SYSTEM_STYLE is None:
        _SYSTEM_STYLE, _SYSTEM_PALETTE = app.style().name(), QPalette(app.palette())
    if name == "system":
        app.setStyle(QStyleFactory.create(_SYSTEM_STYLE) or app.style())
        app.setPalette(_SYSTEM_PALETTE)
        dark = _SYSTEM_PALETTE.color(QPalette.Base).lightness() < 128
    else:
        dark = name == "dark"
        app.setStyle(QStyleFactory.create("Fusion"))
        app.setPalette(_palette(dark))
    set_theme("dark" if dark else "light")


def _checks():
    from continuity_ledger.application.rules import CHECKS
    return CHECKS


def _badge(item: QTreeWidgetItem, level: str | None, counts: dict[str, int]) -> None:
    if level:
        item.setText(1, f"{counts[level]} {level}")
        item.setForeground(1, QBrush(QColor(theme().level_text[level])))
        item.setToolTip(1, counts_text(counts))
    else:
        item.setText(1, "")


# ----- details pane (HTML) -------------------------------------------------------------

STYLE = "<style>td,th{padding:1px 8px 1px 0;text-align:left;vertical-align:top} th{color:#8a96a3}</style>"


def _e(text) -> str:
    return html.escape(str(text if text is not None else ""))


def _file_html(row: FileRow, group: GroupView) -> str:
    m = row.media
    out = [STYLE, f"<h3>{_e(row.episode)}</h3>", "<table>"]
    for label, value in (("File", m.name), ("Folder", os.path.dirname(m.relative_path)),
                         ("Length", row.cells["duration"].text), ("Size", row.cells["size_mb"].text),
                         ("Container", m.container), ("Status", row.status), ("Language", row.language)):
        if value:
            out.append(f"<tr><th>{label}</th><td>{_e(value)}</td></tr>")
    out.append("</table><h4>Tracks</h4><table><tr><th>#</th><th>Type</th><th>Track</th><th>Title</th>"
               "<th>Matched as</th></tr>")
    assigned = {id(s): key for key, s in group.audit.assignments.get(m.relative_path, {}).items()}
    labels = {tg.id: tg.label for kind in group.audit.track_groups.values() for tg in kind}
    for s in m.streams:
        if s.type == "video":
            text = f"{s.width}x{s.height} · {s.codec} · {s.bit_depth or ''}-bit · {s.hdr or ''}"
        else:
            text = track_text(s)
        matched = labels.get(assigned.get(id(s), ""), "")
        out.append(f"<tr><td>{s.index}</td><td>{_e(s.type)}</td><td>{_e(text)}</td><td>{_e(s.title)}</td>"
                   f"<td>{_e(matched)}</td></tr>")
    out.append("</table>")
    diffs = group.audit.differences_for(m.relative_path)
    if diffs:
        out.append("<h4>Differences</h4><table><tr><th>Priority</th><th>What</th><th>Expected</th>"
                   "<th>Found</th><th>Rule</th></tr>")
        for d in sorted(diffs, key=lambda d: RANK.get(getattr(d, "priority", "low") or "low", 9)):
            out.append(f"<tr><td>{_e(getattr(d, 'priority', ''))}</td><td>{_e(d.subject)}</td>"
                       f"<td>{_e(d.baseline)}</td><td>{_e(d.actual)}</td>"
                       f"<td>{_e(getattr(d, 'rule', ''))}</td></tr>")
        out.append("</table>")
    return "".join(out)


def _group_html(group: GroupView) -> str:
    a = group.audit
    out = [STYLE, f"<h3>{_e(display_show(a.group.show))} · {_e(group.title)}</h3><table>",
           f"<tr><th>Files</th><td>{len(group.rows)}</td></tr>",
           f"<tr><th>Baseline</th><td>{_e(a.baseline_source)}</td></tr>",
           f"<tr><th>Issues</th><td>{_e(counts_text(group.counts))}</td></tr>"]
    if a.ignored:
        out.append(f"<tr><th>Ignored</th><td>{_e(a.ignored)}</td></tr>")
    out.append("</table><h4>Shared by every file</h4><table>")
    for c in group.columns:
        if c.key in group.shared:
            out.append(f"<tr><th>{_e(c.title)}</th><td>{_e(group.shared[c.key])}</td></tr>")
    out.append("</table><h4>Layouts</h4><table>")
    for layout, count in sorted(a.layouts.items(), key=lambda kv: -kv[1]):
        out.append(f"<tr><td>{count}×</td><td>{_e(layout)}</td></tr>")
    out.append("</table>")
    return "".join(out)


def _show_html(show) -> str:
    out = [STYLE, f"<h3>{_e(show.title)}</h3><p>{len(show.groups)} groups · {show.files} files · "
           f"{_e(counts_text(show.counts))}</p><h4>Shared by every file</h4><table>"]
    for key, value in show.shared.items():
        kind, title, _ = key.split(":", 2)
        out.append(f"<tr><th>{_e(kind)} {_e(title if kind != 'video' else '')}</th><td>{_e(value)}</td></tr>")
    out.append("</table>")
    return "".join(out)


def _unreadable_html(issues: list[Issue]) -> str:
    out = [STYLE, "<h3>Unreadable files</h3><table>"]
    for i in issues:
        out.append(f"<tr><td>{_e(i.files[0] if i.files else '')}</td><td>{_e(i.actual)}</td></tr>")
    out.append("</table>")
    return "".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="continuity-ledger-gui", description="Read-only catalog viewer.")
    parser.add_argument("catalog", nargs="?", help="library catalog (SQLite) to open")
    parser.add_argument("--demo", action="store_true", help="open a demo catalog with invented shows")
    args = parser.parse_args(argv)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    apply_theme(app, load_settings().get("theme", "system"))
    window = MainWindow()
    window.show()
    if args.demo:
        window.open_demo()
    elif args.catalog:
        window.open_catalog(args.catalog)
    elif window.settings.get("recent"):
        window.open_catalog(window.settings["recent"][0])
    return app.exec()
