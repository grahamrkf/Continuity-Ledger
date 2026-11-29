"""Audit rules editor: every check, setting and requirement, per scope (everywhere, a library, a show).

It edits a copy of the rule set and writes ``rules.toml`` with the same code the CLI reads, so the
file stays the single source for both. Comments in a hand-edited file are not kept; the previous
file is saved next to it as ``rules.toml.bak``.
"""

from __future__ import annotations

import copy
import shutil
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from continuity_ledger.application.rules import (
    CHECKS, EQUIVALENCES, GROUP_SETTINGS, LEVELS, PRESETS, SUMMARIES, TOLERANCES, Layer, Requirement, RulesError,
    RuleSet, default_rules_path, dump_rules, parse_rules,
)

INHERIT = "(inherit)"
SECTIONS = (("tolerances", TOLERANCES), ("equivalent", EQUIVALENCES), ("summary", SUMMARIES),
            ("groups", GROUP_SETTINGS))


def save_rules(rules: RuleSet, path: Path) -> Path:
    """Write ``rules`` to ``path`` after checking it reads back; keep the old file as .bak."""
    text = dump_rules(rules)
    parse_rules(text, str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        shutil.copy2(path, path.with_suffix(path.suffix + ".bak"))
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
    rules.source = str(path)
    return path


def _value_text(value) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


class RulesDialog(QDialog):
    """Edits a copy of the rules. "Try without saving" uses them in the window for this session
    only; "Save" writes the rules file. Closing with changes that are not saved asks first."""

    tried = Signal(object)  # RuleSet in use for this session, not saved
    saved = Signal(object)  # RuleSet written to the rules file
    discarded = Signal()  # tried rules thrown away on closing: go back to the rules from before

    def __init__(self, rules: RuleSet, libraries: list[str], shows: list[tuple[str, str]], parent=None,
                 path: Path | None = None, scope: str | None = None):
        """``libraries``: library roots; ``shows``: (show folder name, library root) for the show list."""
        super().__init__(parent)
        self.setWindowTitle("Audit rules")
        self.resize(1050, 680)
        self.rules = copy.deepcopy(rules)
        self.path = Path(path or rules.source or default_rules_path())
        self.show_roots = dict(shows)
        self.scope_box = QComboBox()
        self.scope_box.setEditable(False)
        self.scope_box.addItem("Everywhere", "global")
        for root in sorted(set(libraries) | set(self.rules.libraries)):
            self.scope_box.addItem(f"Library: {root}", f"library:{root}")
        for name in sorted(set(self.show_roots) | set(self.rules.shows), key=str.casefold):
            self.scope_box.addItem(f"Show: {name}", f"show:{name}")
        self.scope_box.currentIndexChanged.connect(self._scope_changed)
        self.preset = QComboBox()
        self.preset.addItems(PRESETS)
        self.preset.setCurrentText(self.rules.preset)
        self.preset.currentTextChanged.connect(self._preset_changed)
        top = QHBoxLayout()
        top.addWidget(QLabel("Rules for:"))
        top.addWidget(self.scope_box, 1)
        top.addSpacing(20)
        top.addWidget(QLabel("Preset (everywhere):"))
        top.addWidget(self.preset)

        self.ignore = QCheckBox("Set this show aside: report nothing for it")
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("reason, for example: only VHS rips exist")
        self.ignore.toggled.connect(self._ignore_changed)
        self.reason.editingFinished.connect(self._ignore_changed)
        ign = QHBoxLayout()
        ign.addWidget(self.ignore)
        ign.addWidget(self.reason, 1)
        self.ignore_row = QWidget()
        self.ignore_row.setLayout(ign)
        ign.setContentsMargins(0, 0, 0, 0)

        self.checks = QTableWidget(0, 5)
        self.checks.setHorizontalHeaderLabels(["Check", "Strict", "Standard", "This scope", "In effect (set by)"])
        self.checks.verticalHeader().setVisible(False)
        self.checks.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for col, width in ((1, 70), (2, 80), (3, 110), (4, 230)):
            self.checks.setColumnWidth(col, width)
        self.settings = QTableWidget(0, 3)
        self.settings.setHorizontalHeaderLabels(["Setting", "This scope", "In effect (set by)"])
        self.settings.verticalHeader().setVisible(False)
        self.settings.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.settings.setColumnWidth(1, 160)
        self.settings.setColumnWidth(2, 230)
        self.require = QTableWidget(0, 4)
        self.require.setHorizontalHeaderLabels(["Track", "Language", "When", "Priority"])
        self.require.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        add = QPushButton("Add requirement")
        add.clicked.connect(lambda: self._add_requirement(Requirement("subtitle", "eng", "no-audio:eng", "high")))
        remove = QPushButton("Remove")
        remove.clicked.connect(lambda: self.require.removeRow(self.require.currentRow()))
        req_page = QWidget()
        rv = QVBoxLayout(req_page)
        rv.addWidget(QLabel("When is always, no-audio:LANG (only when that audio is missing) or audio:LANG. "
                            "Languages are ISO codes such as eng, jpn, und."))
        rv.addWidget(self.require, 1)
        rb = QHBoxLayout()
        rb.addWidget(add)
        rb.addWidget(remove)
        rb.addStretch(1)
        rv.addLayout(rb)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.checks, "Checks")
        self.tabs.addTab(self.settings, "Tolerances and equivalences")
        self.tabs.addTab(req_page, "Requirements")

        bb = QDialogButtonBox()
        apply = bb.addButton("Try without saving", QDialogButtonBox.ApplyRole)
        apply.setToolTip("Re-audit with these rules for this session only; the rules file is not changed")
        apply.clicked.connect(self.try_rules)
        save = bb.addButton("Save to rules file", QDialogButtonBox.AcceptRole)
        save.setToolTip(f"Write {self.path} (the old file is kept as .bak) and re-audit")
        save.clicked.connect(self.save)
        close = bb.addButton(QDialogButtonBox.Close)
        close.clicked.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.ignore_row)
        lay.addWidget(self.tabs, 1)
        lay.addWidget(QLabel(f"File: {self.path}   ·   the CLI reads the same file"))
        lay.addWidget(bb)
        self.scope = "global"
        if scope:
            i = self.scope_box.findData(scope)
            if i < 0:
                label = scope.replace("show:", "Show: ").replace("library:", "Library: ")
                self.scope_box.addItem(label, scope)
                i = self.scope_box.count() - 1
            self.scope_box.setCurrentIndex(i)
        self._load_scope()
        try:
            self._store()  # read the form once, so values are compared in the same form later
        except RulesError:
            pass
        self._last = dump_rules(self.rules)  # the rules as last tried or saved
        self._tried = False  # rules tried and not saved since the dialog opened

    # ----- scope --------------------------------------------------------------------

    def _layer(self, create: bool = False) -> Layer | None:
        return self.rules.layer(self.scope, create=create)

    def _effective(self):
        if self.scope.startswith("library:"):
            return self.rules.effective(self.scope.split(":", 1)[1], None)
        if self.scope.startswith("show:"):
            name = self.scope.split(":", 1)[1]
            return self.rules.effective(self.show_roots.get(name), name)
        return self.rules.effective(None, None)

    def _scope_changed(self) -> None:
        self._store()
        self.scope = self.scope_box.currentData()
        self._load_scope()

    def _load_scope(self) -> None:
        layer = self._layer() or Layer()
        eff = self._effective()
        self.preset.setEnabled(self.scope == "global")
        self.ignore_row.setVisible(self.scope.startswith("show:"))
        self.ignore.blockSignals(True)
        self.ignore.setChecked(bool(layer.ignore))
        self.ignore.blockSignals(False)
        self.reason.setText(layer.reason)

        self.checks.setRowCount(0)
        for cid, check in CHECKS.items():
            r = self.checks.rowCount()
            self.checks.insertRow(r)
            name = QTableWidgetItem(check.label)
            name.setToolTip(f"{cid} ({check.family})\n{check.description}"
                            + (f"\nAffected by: {', '.join(check.affected_by)}" if check.affected_by else ""))
            name.setData(Qt.UserRole, cid)
            self.checks.setItem(r, 0, name)
            self.checks.setItem(r, 1, QTableWidgetItem(check.strict))
            self.checks.setItem(r, 2, QTableWidgetItem(check.standard))
            box = QComboBox()
            box.addItems([INHERIT, *LEVELS])
            box.setCurrentText(layer.checks.get(cid, INHERIT))
            box.currentTextChanged.connect(self._changed)
            self.checks.setCellWidget(r, 3, box)
            level, src = eff.checks[cid]
            self.checks.setItem(r, 4, QTableWidgetItem(f"{level}  ({src})"))

        self.settings.setRowCount(0)
        for section, registry in SECTIONS:
            values = getattr(layer, section)
            effective = getattr(eff, section)
            for name, setting in registry.items():
                r = self.settings.rowCount()
                self.settings.insertRow(r)
                label = QTableWidgetItem(setting.label)
                label.setToolTip(f"[{section}] {name}\n{setting.description}\n"
                                 f"strict: {_value_text(setting.strict)} · standard: {_value_text(setting.standard)}")
                label.setData(Qt.UserRole, (section, name))
                self.settings.setItem(r, 0, label)
                current = values.get(name)
                if isinstance(setting.strict, bool):
                    w = QComboBox()
                    w.addItems([INHERIT, "yes", "no"])
                    w.setCurrentText(INHERIT if current is None else _value_text(current))
                    w.currentTextChanged.connect(self._changed)
                elif setting.choices:
                    w = QComboBox()
                    w.addItems([INHERIT, *setting.choices])
                    w.setCurrentText(INHERIT if current is None else str(current))
                    w.currentTextChanged.connect(self._changed)
                else:
                    w = QLineEdit("" if current is None else _value_text(current))
                    w.setPlaceholderText(INHERIT)
                    w.editingFinished.connect(self._changed)
                self.settings.setCellWidget(r, 1, w)
                value, src = effective[name]
                self.settings.setItem(r, 2, QTableWidgetItem(f"{_value_text(value)}  ({src})"))

        self.require.setRowCount(0)
        for req in layer.require:
            self._add_requirement(req)

    def _add_requirement(self, req: Requirement) -> None:
        r = self.require.rowCount()
        self.require.insertRow(r)
        track = QComboBox()
        track.addItems(["audio", "subtitle"])
        track.setCurrentText(req.track)
        self.require.setCellWidget(r, 0, track)
        self.require.setItem(r, 1, QTableWidgetItem(req.language))
        self.require.setItem(r, 2, QTableWidgetItem(req.when))
        level = QComboBox()
        level.addItems(list(LEVELS))
        level.setCurrentText(req.priority)
        self.require.setCellWidget(r, 3, level)

    # ----- reading the form back ----------------------------------------------------------

    def _store(self) -> None:
        layer = self._layer(create=True)
        layer.checks = {}
        for r in range(self.checks.rowCount()):
            value = self.checks.cellWidget(r, 3).currentText()
            if value != INHERIT:
                layer.checks[self.checks.item(r, 0).data(Qt.UserRole)] = value
        for section, _ in SECTIONS:
            getattr(layer, section).clear()
        for r in range(self.settings.rowCount()):
            section, name = self.settings.item(r, 0).data(Qt.UserRole)
            setting = dict(SECTIONS)[section][name]
            w = self.settings.cellWidget(r, 1)
            text = w.currentText() if isinstance(w, QComboBox) else w.text().strip()
            if text in (INHERIT, ""):
                continue
            if isinstance(setting.strict, bool):
                value = text == "yes"
            elif setting.choices:
                value = text
            else:
                try:
                    value = float(text)
                except ValueError:
                    raise RulesError(f"{setting.label}: {text!r} is not a number") from None
            getattr(layer, section)[name] = value
        layer.require = []
        for r in range(self.require.rowCount()):
            lang = (self.require.item(r, 1).text() if self.require.item(r, 1) else "").strip()
            when = (self.require.item(r, 2).text() if self.require.item(r, 2) else "always").strip() or "always"
            if lang:
                layer.require.append(Requirement(self.require.cellWidget(r, 0).currentText(), lang, when,
                                                 self.require.cellWidget(r, 3).currentText()))
        if self.scope.startswith("show:"):
            layer.ignore = True if self.ignore.isChecked() else None
            layer.reason = self.reason.text().strip() if self.ignore.isChecked() else ""

    def _changed(self, *_) -> None:
        try:
            self._store()
        except RulesError:
            return
        self._refresh_effective()

    def _refresh_effective(self) -> None:
        eff = self._effective()
        for r in range(self.checks.rowCount()):
            level, src = eff.checks[self.checks.item(r, 0).data(Qt.UserRole)]
            self.checks.item(r, 4).setText(f"{level}  ({src})")
        for r in range(self.settings.rowCount()):
            section, name = self.settings.item(r, 0).data(Qt.UserRole)
            value, src = getattr(eff, section)[name]
            self.settings.item(r, 2).setText(f"{_value_text(value)}  ({src})")

    def _preset_changed(self, preset: str) -> None:
        self.rules.preset = preset
        self._refresh_effective()

    def _ignore_changed(self, *_) -> None:
        self.reason.setEnabled(self.ignore.isChecked())
        self._changed()

    def _validated(self) -> RuleSet | None:
        try:
            self._store()
            checked = parse_rules(dump_rules(self.rules), str(self.path))  # same checks as loading the file
        except RulesError as exc:
            QMessageBox.warning(self, "Audit rules", str(exc))
            return None
        checked.source = self.rules.source
        return checked

    def _pending(self) -> bool:
        """The form differs from the rules last tried or saved."""
        try:
            self._store()
        except RulesError:
            return True
        return dump_rules(self.rules) != self._last

    def try_rules(self) -> bool:
        rules = self._validated()
        if rules is None:
            return False
        self._last = dump_rules(self.rules)
        self._tried = True
        self.tried.emit(rules)
        return True

    def save(self) -> None:
        rules = self._validated()
        if rules is None:
            return
        try:
            save_rules(rules, self.path)
        except (RulesError, OSError) as exc:
            QMessageBox.warning(self, "Audit rules", f"Could not save.\n\n{exc}")
            return
        self.rules.source = rules.source
        self._last = dump_rules(self.rules)
        self._tried = False
        self.saved.emit(rules)
        self.accept()

    def reject(self) -> None:
        if self._confirm_close():
            super().reject()

    def _confirm_close(self) -> bool:
        pending = self._pending()
        if not pending and not self._tried:
            return True
        box = QMessageBox(QMessageBox.Question, "Audit rules",
                          f"These rule changes are not saved to {self.path.name}.", parent=self)
        box.setInformativeText("Save them to the rules file, keep using them until you close the program, "
                               "or discard them.")
        save = box.addButton("Save to rules file", QMessageBox.AcceptRole)
        keep = box.addButton("Keep for this session", QMessageBox.ActionRole)
        discard = box.addButton("Discard", QMessageBox.DestructiveRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(keep)
        box.exec()
        clicked = box.clickedButton()
        if clicked is save:
            self.save()
            return False  # save() closes the dialog when it succeeds
        if clicked is keep:
            return self.try_rules() if pending else True
        if clicked is discard:
            if self._tried:
                self.discarded.emit()
            return True
        return False
