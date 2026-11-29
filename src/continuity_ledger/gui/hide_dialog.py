"""Hide checks for now: a session-only view filter, kept apart from the saved audit rules.

Hidden checks are left out of the window until they are shown again or the program closes.
Nothing here is written to the rules file and no priority changes; the CLI never sees it.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout,
)

from continuity_ledger.application.rules import CHECKS

INTRO = ("Hidden checks are left out of this window until you show them again or close the program. "
         "Nothing is saved and no priority changes. To change what is reported for good, use "
         "Rules → Edit rules.")


def scope_text(scope: str) -> str:
    if scope == "global":
        return "everywhere"
    kind, _, name = scope.partition(":")
    return f"for {name}" if kind == "show" else f"in {name}"


class HideChecksDialog(QDialog):
    """Pick the checks to hide everywhere; checks hidden for one show or library are listed
    with a button to show them again."""

    def __init__(self, hidden: dict[str, set[str]], found: dict[str, int], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Hide checks for now")
        self.resize(760, 640)
        self.hidden = {scope: set(checks) for scope, checks in hidden.items()}
        intro = QLabel(INTRO)
        intro.setWordWrap(True)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Hide everywhere", "Check", "Found now"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 120)
        self.table.setColumnWidth(2, 100)
        self.table.setAccessibleName("Checks to hide everywhere")
        self.table.setSelectionMode(QTableWidget.NoSelection)
        self.table.verticalHeader().setDefaultSectionSize(24)
        # Checks with findings first, most findings first; then the rest in their usual order.
        order = sorted(CHECKS, key=lambda c: (-found.get(c, 0), list(CHECKS).index(c)))
        everywhere = self.hidden.get("global", set())
        for cid in order:
            check = CHECKS[cid]
            r = self.table.rowCount()
            self.table.insertRow(r)
            box = QTableWidgetItem()
            box.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            box.setCheckState(Qt.Checked if cid in everywhere else Qt.Unchecked)
            box.setData(Qt.UserRole, cid)
            self.table.setItem(r, 0, box)
            name = QTableWidgetItem(check.label)
            name.setToolTip(f"{cid}\n{check.description}")
            name.setFlags(Qt.ItemIsEnabled)
            self.table.setItem(r, 1, name)
            count = QTableWidgetItem(str(found.get(cid, 0)) if found.get(cid) else "")
            count.setFlags(Qt.ItemIsEnabled)
            count.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.table.setItem(r, 2, count)

        self.scoped = QTableWidget(0, 3)
        self.scoped.setHorizontalHeaderLabels(["Check", "Hidden", ""])
        self.scoped.verticalHeader().setVisible(False)
        self.scoped.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.scoped.setColumnWidth(0, 260)
        self.scoped.setColumnWidth(2, 110)
        self.scoped.setAccessibleName("Checks hidden for one show or library")
        self.scoped.setSelectionMode(QTableWidget.NoSelection)
        self.scoped.verticalHeader().setDefaultSectionSize(28)
        self._fill_scoped()

        show_all = QPushButton("Show everything")
        show_all.setToolTip("Hide nothing")
        show_all.clicked.connect(self._show_all)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Apply for now")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addWidget(show_all)
        buttons.addStretch(1)
        buttons.addWidget(bb)

        lay = QVBoxLayout(self)
        lay.addWidget(intro)
        lay.addWidget(self.table, 3)
        self.scoped_label = QLabel("Hidden for one show or library (right-click an issue to add):")
        lay.addWidget(self.scoped_label)
        lay.addWidget(self.scoped, 1)
        lay.addLayout(buttons)

    def _fill_scoped(self) -> None:
        self.scoped.setRowCount(0)
        for scope in sorted(s for s in self.hidden if s != "global"):
            for cid in sorted(self.hidden[scope]):
                r = self.scoped.rowCount()
                self.scoped.insertRow(r)
                self.scoped.setItem(r, 0, QTableWidgetItem(CHECKS[cid].label if cid in CHECKS else cid))
                self.scoped.setItem(r, 1, QTableWidgetItem(scope_text(scope)))
                button = QPushButton("Show again")
                button.clicked.connect(lambda _=False, s=scope, c=cid: self._unhide(s, c))
                self.scoped.setCellWidget(r, 2, button)

    def _unhide(self, scope: str, check: str) -> None:
        self.hidden.get(scope, set()).discard(check)
        self._fill_scoped()

    def _show_all(self) -> None:
        self.hidden = {}
        for r in range(self.table.rowCount()):
            self.table.item(r, 0).setCheckState(Qt.Unchecked)
        self._fill_scoped()

    def result_hidden(self) -> dict[str, set[str]]:
        """The hidden checks as chosen in the dialog."""
        out = {scope: set(checks) for scope, checks in self.hidden.items() if scope != "global" and checks}
        everywhere = {self.table.item(r, 0).data(Qt.UserRole) for r in range(self.table.rowCount())
                      if self.table.item(r, 0).checkState() == Qt.Checked}
        if everywhere:
            out["global"] = everywhere
        return out
