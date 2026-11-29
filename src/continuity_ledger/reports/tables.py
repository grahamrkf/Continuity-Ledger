"""Turn an AuditResult into flat tables shared by the XLSX and CSV writers.

Track columns are *slots*: "A1" is the first track group of the row's own
group, so within a season every file lines up, and a missing track leaves
that slot's cells empty.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from continuity_ledger.domain.models import AuditResult, GroupAudit, MediaFile, Stream

MISSING = "—"


@dataclass
class Column:
    key: str
    header: str
    width: float  # Excel character units
    kind: str = "text"  # text, number


@dataclass
class Table:
    columns: list[Column]
    rows: list[list[object]] = field(default_factory=list)
    # (row index, column key) cells that differ from the group's baseline
    marked: set[tuple[int, str]] = field(default_factory=set)
    # row indexes whose file has at least one difference
    flagged_rows: set[int] = field(default_factory=set)


def _mb(size: int) -> float:
    return round(size / (1024 * 1024), 1)


def _duration(seconds: float | None) -> str:
    if not seconds:
        return ""
    total = int(round(seconds))
    return f"{total // 3600}:{total % 3600 // 60:02d}:{total % 60:02d}"


def _channels(stream: Stream) -> str:
    if stream.channel_layout:
        return stream.channel_layout
    return f"{stream.channels}ch" if stream.channels else ""


def _audio_slot_cols(n: int) -> list[Column]:
    return [
        Column(f"a{n}_lang", f"A{n} Lang", 7),
        Column(f"a{n}_role", f"A{n} Role", 9),
        Column(f"a{n}_codec", f"A{n} Codec", 9),
        Column(f"a{n}_ch", f"A{n} Ch", 8),
        Column(f"a{n}_flags", f"A{n} Flags", 8),
    ]


def _sub_slot_cols(n: int) -> list[Column]:
    return [
        Column(f"s{n}_lang", f"S{n} Lang", 7),
        Column(f"s{n}_role", f"S{n} Role", 9),
        Column(f"s{n}_codec", f"S{n} Codec", 9),
        Column(f"s{n}_flags", f"S{n} Flags", 8),
    ]


def files_table(result: AuditResult, audio_slots: int = 4, sub_slots: int = 4) -> Table:
    columns = [
        Column("status", "Status", 9),
        Column("group", "Group", 30),
        Column("show", "Show", 28),
        Column("season", "Season", 10),
        Column("file", "File", 40),
        Column("diffs", "Diffs", 6, "number"),
        Column("container", "Container", 12),
        Column("duration", "Duration", 9),
        Column("size_mb", "Size MB", 9, "number"),
        Column("resolution", "Resolution", 11),
        Column("vcodec", "V Codec", 9),
        Column("hdr", "HDR", 12),
        Column("bit_depth", "Bits", 5),
        Column("audio_n", "Audio #", 7, "number"),
    ]
    for n in range(1, audio_slots + 1):
        columns += _audio_slot_cols(n)
    columns.append(Column("audio_more", "A More", 7, "number"))
    columns.append(Column("sub_n", "Subs #", 7, "number"))
    for n in range(1, sub_slots + 1):
        columns += _sub_slot_cols(n)
    columns.append(Column("sub_more", "S More", 7, "number"))
    columns.append(Column("path", "Relative path", 60))

    table = Table(columns)
    keys = [c.key for c in columns]
    for audit in result.groups:
        for media in audit.group.files:
            row, marks = _file_row(audit, media, audio_slots, sub_slots)
            index = len(table.rows)
            table.rows.append([row.get(k, "") for k in keys])
            table.marked.update((index, k) for k in marks)
            if row["diffs"]:
                table.flagged_rows.add(index)
    return table


def _file_row(audit: GroupAudit, media: MediaFile, audio_slots: int, sub_slots: int):
    diffs = audit.differences_for(media.relative_path)
    video = media.video
    assigned = audit.assignments[media.relative_path]
    row: dict[str, object] = {
        "status": _status(audit, len(diffs)),
        "group": audit.group.key,
        "show": audit.group.show,
        "season": audit.group.season,
        "file": media.name,
        "diffs": len(diffs),
        "container": (media.container or "").split(",")[0],
        "duration": _duration(media.duration),
        "size_mb": _mb(media.size),
        "resolution": f"{video.width}x{video.height}" if video and video.width else "",
        "vcodec": video.codec if video else "",
        "hdr": video.hdr if video else "",
        "bit_depth": video.bit_depth if video and video.bit_depth else "",
        "audio_n": len(media.streams_of("audio")),
        "sub_n": len(media.streams_of("subtitle")),
        "path": media.relative_path,
    }
    marks: set[str] = set()
    subjects = {d.subject for d in diffs}
    kinds = {d.kind for d in diffs}
    if "video resolution" in subjects:
        marks.add("resolution")
    if "video video codec" in subjects:
        marks.add("vcodec")
    if "video HDR" in subjects:
        marks.add("hdr")
    if "video bit depth" in subjects:
        marks.add("bit_depth")

    for kind, prefix, slots in (("audio", "a", audio_slots), ("subtitle", "s", sub_slots)):
        groups = audit.track_groups[kind]
        for n, tg in enumerate(groups[:slots], 1):
            stream = assigned.get(tg.id)
            base = f"{prefix}{n}_"
            if stream is None:
                row[base + "lang"] = MISSING
                if f"{kind} {tg.label}" in subjects:
                    marks.update({base + "lang", base + "role", base + "codec", base + "flags"})
                    if kind == "audio":
                        marks.add(base + "ch")
                continue
            row[base + "lang"] = stream.language
            row[base + "role"] = "" if stream.role == "main" else stream.role
            row[base + "codec"] = stream.codec or ""
            row[base + "flags"] = stream.flags
            if kind == "audio":
                row[base + "ch"] = _channels(stream)
            if f"{kind} {tg.label}" in subjects:  # extra track
                marks.update({base + "lang", base + "role"})
            if f"{kind} {tg.label} codec" in subjects:
                marks.add(base + "codec")
            if f"{kind} {tg.label} channels" in subjects:
                marks.add(base + "ch")
            if f"{kind} default" in subjects and stream.default != _baseline_default(audit, tg.label, kind):
                marks.add(base + "flags")
        extra = max(0, len(groups) - slots)
        row["audio_more" if kind == "audio" else "sub_more"] = extra or ""
        if f"{kind} order" in subjects:
            marks.add("audio_n" if kind == "audio" else "sub_n")
    if "missing_track" in kinds or "extra_track" in kinds:
        marks.add("diffs")
    return row, marks


def _baseline_default(audit: GroupAudit, label: str, kind: str) -> bool:
    for d in audit.differences:
        if d.subject == f"{kind} default":
            return label in [x.strip() for x in d.baseline.split(",")]
    return False


def _status(audit: GroupAudit, diffs: int) -> str:
    if audit.baseline_source == "inventory":
        return "inventory"
    if audit.baseline_source == "single":
        return "single"
    if diffs:
        return f"≠ {diffs}"
    return "ok" if audit.baseline_source != "none" else "no baseline"


def issues_table(result: AuditResult) -> Table:
    table = Table([
        Column("group", "Group", 30),
        Column("file", "File", 40),
        Column("kind", "Kind", 16),
        Column("subject", "What", 26),
        Column("baseline", "Baseline", 24),
        Column("actual", "This file", 24),
        Column("path", "Relative path", 60),
    ])
    for audit in result.groups:
        for d in audit.differences:
            table.rows.append([d.group, d.file.replace("\\", "/").rsplit("/", 1)[-1], d.kind,
                               d.subject, d.baseline, d.actual, d.file])
    return table


def tracks_table(result: AuditResult) -> Table:
    table = Table([
        Column("group", "Group", 30),
        Column("file", "File", 40),
        Column("type", "Type", 9),
        Column("index", "Index", 6, "number"),
        Column("track_group", "Track group", 18),
        Column("lang", "Lang", 7),
        Column("raw_lang", "Lang tag", 9),
        Column("role", "Role", 11),
        Column("codec", "Codec", 11),
        Column("ch", "Ch", 9),
        Column("flags", "Flags", 8),
        Column("title", "Title", 40),
    ])
    for audit in result.groups:
        labels = {tg.id: tg.label for kind in audit.track_groups for tg in audit.track_groups[kind]}
        for media in audit.group.files:
            by_stream = {s.index: k for k, s in audit.assignments[media.relative_path].items()}
            for s in media.streams:
                if s.type not in ("audio", "subtitle", "video"):
                    continue
                table.rows.append([
                    audit.group.key, media.name, s.type, s.index,
                    labels.get(by_stream.get(s.index, ""), ""), s.language if s.type != "video" else "",
                    s.raw_language or "", "" if s.role == "main" else s.role, s.codec or "",
                    _channels(s) if s.type == "audio" else "", s.flags, s.title or "",
                ])
    return table


def summary_table(result: AuditResult) -> Table:
    table = Table([
        Column("group", "Group", 34),
        Column("how", "Grouped by", 11),
        Column("files", "Files", 7, "number"),
        Column("flagged", "Files differing", 15, "number"),
        Column("layouts", "Track layouts", 13, "number"),
        Column("baseline_source", "Baseline", 11),
        Column("baseline", "Baseline track layout", 60),
        Column("others", "Other track layouts (files)", 80),
    ])
    for audit in result.groups:
        flagged = len({d.file for d in audit.differences})
        others = [f"{text} ({count})" for text, count in audit.layouts.items() if text != audit.baseline_layout]
        table.rows.append([
            audit.group.key, audit.group.how, len(audit.group.files), flagged, len(audit.layouts),
            audit.baseline_source, audit.baseline_layout or "", "; ".join(others),
        ])
        if flagged:
            table.flagged_rows.add(len(table.rows) - 1)
    return table


def unreadable_table(result: AuditResult) -> Table:
    table = Table([Column("path", "Relative path", 80), Column("error", "Error", 60)])
    for media in result.unreadable:
        table.rows.append([media.relative_path, media.probe_error or ""])
    return table
