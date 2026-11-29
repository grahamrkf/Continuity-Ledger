"""Qt item models over the Qt-free views in ``application.library_view``. No audit logic here."""

from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import QAbstractItemModel, QModelIndex, Qt
from PySide6.QtGui import QBrush, QColor, QFont

from continuity_ledger.application.library_view import RANK, FileRow, GroupView, ShowView
from continuity_ledger.reports.tables import LEVEL_SHORT, MISSING

@dataclass(frozen=True)
class Theme:
    name: str
    text: str  # text on the fills below
    dim: str
    level_text: dict
    level_fill: dict
    mark_fill: str  # a value that differs from its season
    show_fill: str
    group_fill: str


THEMES = {
    "light": Theme("light", "#1f2328", "#7a8692",
                   {"critical": "#b71c1c", "high": "#c2410c", "medium": "#8a6500", "low": "#4f5d6b"},
                   {"critical": "#f9d6d5", "high": "#fbe3d3", "medium": "#fbf0cc", "low": "#e6ebf0"},
                   "#f8d7a8", "#d5dee8", "#eef2f6"),
    "dark": Theme("dark", "#e8eaed", "#98a4b0",
                  {"critical": "#ff7b7b", "high": "#ffa066", "medium": "#f0c75e", "low": "#a9b8c6"},
                  {"critical": "#4d1f22", "high": "#4a2a17", "medium": "#433816", "low": "#2b3440"},
                  "#5c3d12", "#2e3b4a", "#222b35"),
}
_theme = THEMES["light"]


def theme() -> Theme:
    return _theme


def set_theme(name: str) -> None:
    global _theme
    _theme = THEMES[name]


MARKER = "≠ "


def level_text(level: str | None, count: int) -> str:
    return f"{LEVEL_SHORT[level]} {count}" if level else ""


def counts_text(counts: dict[str, int]) -> str:
    parts = [f"{counts[p]} {p}" for p in sorted(counts, key=RANK.__getitem__) if counts[p]]
    return " · ".join(parts) if parts else "no issues"


@dataclass
class Node:
    kind: str  # show, group, file
    payload: object
    parent: "Node | None" = None
    children: list["Node"] = field(default_factory=list)
    row: int = 0
    group: GroupView | None = None  # for group and file nodes
    show: ShowView | None = None

    def add(self, child: "Node") -> "Node":
        child.parent, child.row = self, len(self.children)
        self.children.append(child)
        return child


class FileTreeModel(QAbstractItemModel):
    """Shows → groups (seasons) → files. Header rows carry what every file below them shares;
    file rows show only their own, differing values unless ``show_all`` is on."""

    FIXED = ["Episode", "Status", "Video"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.root = Node("root", None)
        self.audio_slots = 1
        self.sub_slots = 1
        self.show_all = False

    # ----- content ------------------------------------------------------------------

    def set_content(self, shows: list[ShowView], keep=None) -> None:
        """``keep(row) -> bool`` filters file rows; groups and shows left empty are dropped."""
        self.beginResetModel()
        self.root = Node("root", None)
        self.audio_slots = max([1] + [sum(c.kind == "audio" for c in g.columns) for s in shows for g in s.groups])
        self.sub_slots = max([1] + [sum(c.kind == "subtitle" for c in g.columns) for s in shows for g in s.groups])
        for show in shows:
            show_node = Node("show", show, show=show)
            for group in show.groups:
                rows = [r for r in group.rows if keep is None or keep(r)]
                if not rows and keep is not None:
                    continue
                group_node = show_node.add(Node("group", group, group=group, show=show))
                for r in rows:
                    group_node.add(Node("file", r, group=group, show=show))
            if show_node.children:
                self.root.add(show_node)
        self.endResetModel()

    def set_show_all(self, on: bool) -> None:
        self.show_all = on
        if self.root.children:
            self.dataChanged.emit(self.index(0, 0), self.index(self.rowCount() - 1, self.columnCount() - 1))
            self.layoutChanged.emit()

    def headers(self) -> list[str]:
        return (self.FIXED + [f"Audio {n}" for n in range(1, self.audio_slots + 1)]
                + [f"Subtitle {n}" for n in range(1, self.sub_slots + 1)] + ["Length", "Size"])

    def column_key(self, group: GroupView, column: int) -> str | None:
        """The group's column key shown in view column ``column``."""
        if column == 2:
            return "video"
        a0, s0 = 3, 3 + self.audio_slots
        end = s0 + self.sub_slots
        if a0 <= column < s0:
            n = column - a0 + 1
            return f"a{n}" if any(c.key == f"a{n}" for c in group.columns) else None
        if s0 <= column < end:
            n = column - s0 + 1
            return f"s{n}" if any(c.key == f"s{n}" for c in group.columns) else None
        if column == end:
            return "duration"
        if column == end + 1:
            return "size_mb"
        return None

    def node(self, index: QModelIndex) -> Node:
        return index.internalPointer() if index.isValid() else self.root

    def file_indexes(self, paths: set[str], group_key: str) -> list[QModelIndex]:
        out = []
        for show in self.root.children:
            for group in show.children:
                if group.group.key != group_key:
                    continue
                for f in group.children:
                    if f.payload.relative_path in paths:
                        out.append(self.createIndex(f.row, 0, f))
        return out

    def group_index(self, group_key: str) -> QModelIndex:
        for show in self.root.children:
            for group in show.children:
                if group.group.key == group_key:
                    return self.createIndex(group.row, 0, group)
        return QModelIndex()

    # ----- QAbstractItemModel ---------------------------------------------------------

    def index(self, row, column, parent=QModelIndex()):
        node = self.node(parent)
        if 0 <= row < len(node.children):
            return self.createIndex(row, column, node.children[row])
        return QModelIndex()

    def parent(self, index=QModelIndex()):
        if not index.isValid():
            return QModelIndex()
        node = index.internalPointer().parent
        if node is None or node is self.root:
            return QModelIndex()
        return self.createIndex(node.row, 0, node)

    def rowCount(self, parent=QModelIndex()):
        if parent.isValid() and parent.column() != 0:
            return 0
        return len(self.node(parent).children)

    def columnCount(self, parent=QModelIndex()):
        return len(self.headers())

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.headers()[section]
        return None

    def flags(self, index):
        return Qt.ItemIsEnabled | Qt.ItemIsSelectable if index.isValid() else Qt.NoItemFlags

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        value = self._data(index.internalPointer(), index.column(), role)
        if value is None and role == Qt.ForegroundRole:
            # Any cell with a fill gets text that is readable on it, whatever the system palette.
            if self._data(index.internalPointer(), index.column(), Qt.BackgroundRole) is not None:
                return QBrush(QColor(theme().text))
        return value

    def _data(self, node: Node, col: int, role):
        if node.kind == "show":
            return self._show_data(node.payload, col, role)
        if node.kind == "group":
            return self._group_data(node.payload, node.show, col, role)
        return self._file_data(node.payload, node.group, col, role)

    def _show_data(self, show: ShowView, col: int, role):
        if role == Qt.DisplayRole and col == 0:
            seasons = len(show.groups)
            text = (f"{show.title}  —  {seasons} {'season' if seasons == 1 else 'seasons'} · {show.files} files"
                    f" · {counts_text(show.counts)}")
            if show.shared:
                text += "      shared: " + "   ".join(_shared_label(k, v) for k, v in show.shared.items())
            return text
        if role == Qt.BackgroundRole:
            return QBrush(QColor(theme().show_fill))
        if role == Qt.FontRole:
            font = QFont()
            font.setBold(True)
            return font
        if role == Qt.ToolTipRole and col == 0:
            return "\n".join(_shared_label(k, v) for k, v in show.shared.items()) or show.name
        return None

    def _group_data(self, group: GroupView, show: ShowView, col: int, role):
        show_keys = group.title_keys()
        if role == Qt.DisplayRole:
            if col == 1:
                if group.audit.ignored:
                    return "ignored"
                return level_text(group.level, sum(group.counts.values())) or "ok"
            if col == 0:
                return f"{group.title}  ({len(group.rows)} files)"
            key = self.column_key(group, col)
            if key is None:
                return ""
            column = next(c for c in group.columns if c.key == key)
            if key in group.shared:
                return group.shared[key]
            if column.kind == "info":
                return ""
            return f"[{column.title}]" if column.kind != "video" else "[varies]"
        if role == Qt.ForegroundRole:
            if col == 1 and group.level:
                return QBrush(QColor(theme().level_text[group.level]))
            key = self.column_key(group, col)
            if key and (key not in group.shared or show_keys.get(key) in show.shared):
                return QBrush(QColor(theme().dim))  # a label, or a value the show header already gives
        if role == Qt.BackgroundRole:
            if col == 1 and group.level:
                return QBrush(QColor(theme().level_fill[group.level]))
            return QBrush(QColor(theme().group_fill))
        if role == Qt.FontRole:
            font = QFont()
            font.setBold(col in (0, 1))
            font.setItalic(col > 1 and self.column_key(group, col) not in group.shared)
            return font
        if role == Qt.ToolTipRole:
            if col == 1 and group.audit.ignored:
                return group.audit.ignored
            if col == 0:
                return f"{group.key}\nbaseline: {group.audit.baseline_source}"
            key = self.column_key(group, col)
            if key:
                column = next(c for c in group.columns if c.key == key)
                where = "every file" if key in group.shared else "files differ"
                return f"{column.title}: {group.shared.get(key, '')} ({where})"
        return None

    def _file_data(self, row: FileRow, group: GroupView, col: int, role):
        if role == Qt.DisplayRole:
            if col == 1:
                return level_text(row.level, row.issues)
            if col == 0:
                return row.episode
            key = self.column_key(group, col)
            if key is None:
                return ""
            cell = row.cells[key]
            if cell.marked:
                return MARKER + cell.text if cell.text not in ("", MISSING) else cell.text
            if not self.show_all and key in group.shared:
                return ""
            return cell.text
        if role == Qt.ForegroundRole:
            if col == 1 and row.level:
                return QBrush(QColor(theme().level_text[row.level]))
            key = self.column_key(group, col)
            if key and row.cells[key].text == MISSING and not row.cells[key].marked:
                return QBrush(QColor(theme().dim))
        if role == Qt.BackgroundRole:
            if col == 1 and row.level:
                return QBrush(QColor(theme().level_fill[row.level]))
            key = self.column_key(group, col)
            if key and row.cells[key].marked:
                return QBrush(QColor(theme().mark_fill))
        if role == Qt.ToolTipRole:
            if col == 0:
                return row.relative_path
            key = self.column_key(group, col)
            if key:
                cell = row.cells[key]
                state = "differs from the season" if cell.marked else "same as the season"
                return f"{cell.text} ({state})" if key not in ("duration", "size_mb") else cell.text
        if role == Qt.AccessibleTextRole and col > 1:
            key = self.column_key(group, col)
            if key and row.cells[key].marked:
                return "differs: " + row.cells[key].text
        return None


def _shared_label(key: str, value: str) -> str:
    kind, title, ordinal = key.split(":", 2)
    name = {"video": "Video", "audio": "Audio", "subtitle": "Sub"}.get(kind, kind)
    return f"{name}: {value}"
