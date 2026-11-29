"""Read a catalog and prepare what a viewer shows, without Qt.

The GUI (and any other viewer) calls this module only: it opens a catalog read-only,
audits one library at a time with the given rules, and turns each group into a
display-ready structure with a header at every level. A header holds the values
every file below it shares, so the file rows only need to show what is unique.

Nothing here writes to the catalog or touches the media.
"""

from __future__ import annotations

import os
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from continuity_ledger.application.audit import AuditOptions, audit_scan
from continuity_ledger.application.issues import PRIORITIES, Issue, build_issues, file_levels
from continuity_ledger.application.rules import (
    DEFAULT_PRESET, RuleSet, default_rules_path, load_rules, preset_rules,
)
from continuity_ledger.application.scan import ScanResult
from continuity_ledger.domain.models import AuditResult, GroupAudit, MediaFile
from continuity_ledger.infrastructure.catalog import Catalog
from continuity_ledger.reports.tables import MISSING, display_show, overview_table, status_text

RANK = {p: i for i, p in enumerate(PRIORITIES)}


def default_rules(preset: str | None = None, path: str | Path | None = None) -> RuleSet:
    """The rules the CLI would use: ``path``, else the default rules file if it exists, else a preset."""
    path = Path(path) if path else default_rules_path()
    if path.exists():
        return load_rules(path, preset)
    return preset_rules(preset or DEFAULT_PRESET)


def worst(levels) -> str | None:
    levels = [lv for lv in levels if lv]
    return min(levels, key=RANK.__getitem__) if levels else None


@dataclass
class LibraryInfo:
    id: int
    root: str
    name: str
    files: int
    unreadable: int
    missing: int
    last_scan: str | None

    @property
    def reachable(self) -> bool:
        """Whether the library's folder can be read here (checked without listing it)."""
        return os.path.isdir(self.root) and os.access(self.root, os.R_OK | os.X_OK)


@dataclass
class Cell:
    text: str
    marked: bool = False  # differs from the group's baseline


@dataclass
class Column:
    key: str  # video, a1.., s1.., duration, size
    title: str  # "Video", "jpn", "eng signs", ...
    kind: str  # video, audio, subtitle, info


@dataclass
class FileRow:
    media: MediaFile
    episode: str
    status: str
    level: str | None
    issues: int
    cells: dict[str, Cell]
    language: str = ""

    @property
    def relative_path(self) -> str:
        return self.media.relative_path


@dataclass
class GroupView:
    audit: GroupAudit
    title: str  # "Season 01", a folder name, ...
    columns: list[Column]
    rows: list[FileRow]
    shared: dict[str, str]  # column key -> the value every file has (only unmarked, identical cells)
    issues: list[Issue]
    counts: dict[str, int]  # priority -> number of issues

    @property
    def level(self) -> str | None:
        return worst(self.counts)

    @property
    def key(self) -> str:
        return self.audit.group.key

    @property
    def hidden(self) -> int:
        """Findings of checks hidden for now."""
        return len(self.audit.hidden)

    def title_keys(self) -> dict[str, str]:
        """Column key -> a key that is the same for equivalent columns in other groups of the show."""
        seen: Counter = Counter()
        out = {}
        for c in self.columns:
            seen[(c.kind, c.title)] += 1
            out[c.key] = f"{c.kind}:{c.title}:{seen[(c.kind, c.title)]}"
        return out

    def shared_by_title(self) -> dict[str, str]:
        keys = self.title_keys()
        return {keys[c.key]: self.shared[c.key] for c in self.columns if c.key in self.shared}


@dataclass
class ShowView:
    name: str  # folder name, with any [tvdb-...] tag
    groups: list[GroupView]
    shared: dict[str, str] = field(default_factory=dict)  # "kind:title" -> value shared by every group

    @property
    def title(self) -> str:
        return display_show(self.name)

    @property
    def counts(self) -> dict[str, int]:
        total: Counter = Counter()
        for g in self.groups:
            total.update(g.counts)
        return dict(total)

    @property
    def level(self) -> str | None:
        return worst(self.counts)

    @property
    def files(self) -> int:
        return sum(len(g.rows) for g in self.groups)

    @property
    def hidden(self) -> int:
        return sum(g.hidden for g in self.groups)


@dataclass
class LibraryTree:
    info: LibraryInfo
    result: AuditResult
    shows: list[ShowView]
    unreadable: list[Issue]

    @property
    def counts(self) -> dict[str, int]:
        total: Counter = Counter()
        for s in self.shows:
            total.update(s.counts)
        if self.unreadable:
            total["critical"] += len(self.unreadable)
        return dict(total)

    @property
    def level(self) -> str | None:
        return worst(self.counts)

    @property
    def hidden(self) -> int:
        return sum(s.hidden for s in self.shows)

    def found_by_check(self) -> dict[str, int]:
        """Findings per check in this library, hidden ones included (a release line counts for
        each check folded into it)."""
        out: Counter = Counter()
        for show in self.shows:
            for group in show.groups:
                for d in group.audit.differences + group.audit.hidden:
                    for check in d.parts or (d.rule,):
                        out[check] += 1
        return dict(out)


def _counts(issues: list[Issue]) -> dict[str, int]:
    return dict(Counter(i.priority for i in issues))


def group_view(audit: GroupAudit, root: str = "") -> GroupView:
    """Columns, file rows and shared header values for one audited group."""
    single = AuditResult(root=root, groups=[audit])
    audio_n = max(1, len(audit.track_groups["audio"]))
    sub_n = max(1, len(audit.track_groups["subtitle"]))
    table = overview_table(single, audio_slots=audio_n, sub_slots=sub_n)
    keys = [c.key for c in table.columns]
    columns = [Column("video", "Video", "video")]
    columns += [Column(f"a{n}", tg.label, "audio") for n, tg in enumerate(audit.track_groups["audio"], 1)]
    columns += [Column(f"s{n}", tg.label, "subtitle") for n, tg in enumerate(audit.track_groups["subtitle"], 1)]
    columns += [Column("duration", "Length", "info"), Column("size_mb", "Size", "info")]
    levels = file_levels(audit)
    rows = []
    for i, media in enumerate(audit.group.files):
        values = dict(zip(keys, table.rows[i]))
        diffs = audit.differences_for(media.relative_path)
        subjects = {d.subject for d in diffs if d.kind in ("missing_track", "missing_in_show", "required_missing")}
        kinds = {d.kind for d in diffs}
        cells = {}
        for c in columns:
            text = values.get(c.key, "")
            if c.key == "size_mb":
                text = _size(media.size)
            text = str(text)
            marked = ((i, c.key) in table.marked
                      or (c.kind in ("audio", "subtitle") and f"{c.kind} {c.title}" in subjects)
                      or (c.key == "duration" and "duration_short" in kinds)
                      or (c.key == "size_mb" and "file_size" in kinds))
            if marked and text.startswith("≠ "):
                text = text[2:]
            cells[c.key] = Cell(text, marked)
        level, count = levels.get(media.relative_path, (None, 0))
        rows.append(FileRow(media, str(values.get("episode", media.name)), status_text(audit, level, count),
                            level, count, cells, audit.language_status.get(media.relative_path, "")))
    shared = {}
    if len(rows) > 1:
        for c in columns:
            if c.kind == "info":
                continue
            texts = {r.cells[c.key].text for r in rows}
            if len(texts) == 1 and not any(r.cells[c.key].marked for r in rows):
                text = texts.pop()
                if text not in ("", MISSING):
                    shared[c.key] = text
    issues = build_issues(single)
    title = audit.group.season or os.path.basename(audit.group.key.rstrip("/")) or audit.group.key
    if len(audit.group.folders) > 1:
        title = " + ".join(k.rsplit("/", 1)[-1] for k in audit.group.folders)
    return GroupView(audit, title, columns, rows, shared, issues, _counts(issues))


def _size(size: int) -> str:
    mb = size / (1024 * 1024)
    return f"{mb / 1024:.1f} GB" if mb >= 1024 else f"{mb:.0f} MB"


def build_tree(info: LibraryInfo, result: AuditResult) -> LibraryTree:
    shows: dict[str, ShowView] = {}
    for audit in result.groups:
        view = group_view(audit, result.root)
        name = audit.group.show if audit.group.how == "season" else audit.group.key
        shows.setdefault(name, ShowView(name, [])).groups.append(view)
    for show in shows.values():
        if len(show.groups) > 1:
            maps = [g.shared_by_title() for g in show.groups]
            common = {k: v for k, v in maps[0].items() if all(m.get(k) == v for m in maps[1:])}
        else:
            common = show.groups[0].shared_by_title() if show.groups[0].rows else {}
        show.shared = common
    unreadable = [i for i in build_issues(AuditResult(result.root, [], result.unreadable))]
    return LibraryTree(info, result, list(shows.values()), unreadable)


class LibraryView:
    """A catalog opened for viewing. Never writes to it."""

    def __init__(self, catalog_path: str | Path):
        self.path = Path(catalog_path)
        self.catalog = Catalog(self.path, readonly=True)

    def libraries(self) -> list[LibraryInfo]:
        db = self.catalog._db
        out = []
        for row in self.catalog.libraries():
            counts = dict(db.execute("SELECT status, COUNT(*) FROM files WHERE library_id = ? GROUP BY status",
                                     (row["id"],)).fetchall())
            last = db.execute("SELECT MAX(finished) FROM scans WHERE library_id = ?", (row["id"],)).fetchone()[0]
            out.append(LibraryInfo(row["id"], row["root"], row["name"],
                                   counts.get("present", 0) + counts.get("unreadable", 0),
                                   counts.get("unreadable", 0), counts.get("missing", 0), last))
        return out

    def audit_library(self, info: LibraryInfo, rules: RuleSet | None = None, **options) -> LibraryTree:
        """Audit one library from the catalog with ``rules`` and return its display tree."""
        with self.catalog._lock:
            files = self.catalog.media_files(info.id)
        result = audit_scan(ScanResult(root=info.root, files=files), AuditOptions(rules=rules, **options))
        result.meta.update({"catalog": str(self.path), "offline": True})
        return build_tree(info, result)

    def close(self) -> None:
        self.catalog.close()
