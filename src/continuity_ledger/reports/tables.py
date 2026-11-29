"""Turn an AuditResult into flat tables shared by the XLSX and CSV writers.

Track columns are *slots*: "A1" is the first track group of the row's own
group, so within a season every file lines up, and a missing track leaves
that slot's cells empty.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from continuity_ledger.application.issues import PRIORITIES, build_issues, file_levels
from continuity_ledger.application.rules import release_subjects
from continuity_ledger.domain.languages import LANGUAGE_NAMES, language_from_title, language_name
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
        levels = file_levels(audit)
        for media in audit.group.files:
            row, marks = _file_row(audit, media, audio_slots, sub_slots, levels)
            index = len(table.rows)
            table.rows.append([row.get(k, "") for k in keys])
            table.marked.update((index, k) for k in marks)
            if row["diffs"]:
                table.flagged_rows.add(index)
    return table


def _file_row(audit: GroupAudit, media: MediaFile, audio_slots: int, sub_slots: int,
              levels: dict[str, tuple[str, int]]):
    diffs = audit.differences_for(media.relative_path)
    video = media.video
    assigned = audit.assignments[media.relative_path]
    row: dict[str, object] = {
        "status": status_text(audit, *levels.get(media.relative_path, (None, 0))),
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
    subjects = {x for d in diffs for x in release_subjects(d)}
    kinds = {d.kind for d in diffs}
    if any(x.startswith("video resolution") for x in subjects):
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
    if audit.ignored:
        return audit.ignored
    if audit.baseline_source == "inventory":
        return "inventory"
    if audit.baseline_source == "single":
        return "single"
    if diffs:
        return f"≠ {diffs}"
    return "ok" if audit.baseline_source != "none" else "no baseline"


LEVEL_SHORT = {"critical": "crit", "high": "high", "medium": "med", "low": "low"}


def status_text(audit: GroupAudit, level: str | None, count: int) -> str:
    if level:
        return f"{LEVEL_SHORT[level]} {count}"
    if audit.ignored:
        return "ignored"
    if audit.baseline_source == "inventory":
        return "inventory"
    if audit.baseline_source == "single":
        return "single"
    return "ok" if audit.baseline_source != "none" else "no baseline"


def issues_table(result: AuditResult) -> Table:
    """One row per difference per file (CSV detail)."""
    table = Table([
        Column("priority", "Priority", 9),
        Column("group", "Group", 30),
        Column("file", "File", 40),
        Column("kind", "Kind", 16),
        Column("subject", "What", 26),
        Column("baseline", "Baseline", 24),
        Column("actual", "This file", 24),
        Column("note", "Note", 40),
        Column("path", "Relative path", 60),
    ])
    for issue in build_issues(result):
        for path in issue.files:
            table.rows.append([issue.priority, issue.group, path.replace("\\", "/").rsplit("/", 1)[-1],
                               issue.kind, issue.subject, issue.baseline, issue.actual, issue.note, path])
    return table


KIND_TEXT = {
    "missing_track": "missing track", "extra_track": "extra track", "default_differs": "different default",
    "order_differs": "different track order", "codec_differs": "different codec",
    "channels_differs": "different channels", "video_differs": "different video",
    "duration_short": "much shorter than the rest", "unreadable": "cannot be read",
    "language_from_title": "language read from title", "language_title_conflict": "tag and title disagree",
    "missing_in_show": "missing audio track",
    "pref_missing_audio": "lacks preferred audio", "pref_default": "preferred audio not default",
    "pref_missing_subtitle": "lacks preferred subtitle",
    "release_differs": "different release", "required_missing": "required track missing",
    "file_size": "unusual file size", "group_varies": "files differ from each other",
    "season_split": "season split across folders", "name_pattern": "file name pattern differs",
}

_EPISODE = re.compile(r"^S(\d+)E(\d+)(?:-?E(\d+))?", re.IGNORECASE)


def episode_range(labels: list[str]) -> str:
    """"S01E03 to S01E07" for a run of files. When episode numbers are skipped inside the
    run (files not on disk), list them instead, or say how many of the range are included."""
    if len(labels) == 1:
        return labels[0]
    first, last = labels[0], labels[-1]
    numbers = [_EPISODE.match(x) for x in labels]
    if all(numbers) and len({m.group(1) for m in numbers}) == 1:
        start, end = int(numbers[0].group(2)), int(numbers[-1].group(3) or numbers[-1].group(2))
        span = end - start + 1
        covered = sum(int(m.group(3) or m.group(2)) - int(m.group(2)) + 1 for m in numbers)
        if span != covered:
            if len(labels) <= 6:
                return f"{first}, " + ", ".join("E" + m.group(2) for m in numbers[1:])
            return f"{first} to {_last_episode(last)} ({covered} of {span} episodes)"
    return f"{first} to {_last_episode(last)}"


def _last_episode(label: str) -> str:
    """End a range on a single episode: "S05E17-E19" becomes "S05E19"."""
    return re.sub(r"^(S\d+E)\d+-?E(?=\d)", r"\1", label, flags=re.IGNORECASE)


@dataclass
class IssueSheet(Table):
    priority_col: str = "priority"


def issue_summary_table(result: AuditResult) -> IssueSheet:
    """XLSX Issues sheet: sorted by priority, consecutive files with the same difference merged."""
    table = IssueSheet([
        Column("priority", "Priority", 9),
        Column("show", "Show", 26),
        Column("season", "Season", 10),
        Column("episodes", "Episodes", 18),
        Column("count", "Files", 6, "number"),
        Column("what", "What", 26),
        Column("subject", "Track / property", 24),
        Column("baseline", "Expected", 22),
        Column("actual", "These files", 26),
        Column("note", "Note", 44),
    ])
    labels: dict[str, str] = {}
    for audit in result.groups:
        names = short_names([m.name for m in audit.group.files])
        if audit.group.how == "season":
            names = [_ABSOLUTE.sub(r"\1 - ", n) for n in names]
        for media, name in zip(audit.group.files, names):
            labels[media.relative_path] = name.split(" - ", 1)[0] if " - " in name else name
    for issue in build_issues(result):
        episodes = episode_range([labels.get(f, f.replace("\\", "/").rsplit("/", 1)[-1]) for f in issue.files])
        table.rows.append([
            issue.priority, display_show(issue.show) if issue.show else issue.group, issue.season, episodes,
            issue.count, KIND_TEXT.get(issue.kind, issue.kind), issue.subject, issue.baseline, issue.actual,
            issue.note,
        ])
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
        Column("events", "Events", 8, "number"),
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
                    labels.get(by_stream.get(s.index, ""), ""),
                    "" if s.type == "video" else (f"{s.language} (title)" if s.language_source == "title" else s.language),
                    s.raw_language or "", "" if s.role == "main" else s.role, s.codec or "",
                    _channels(s) if s.type == "audio" else "", s.flags,
                    s.frames if s.type == "subtitle" and s.frames is not None else "", s.title or "",
                ])
    return table


def summary_table(result: AuditResult) -> Table:
    table = Table([
        Column("group", "Group", 34),
        Column("how", "Grouped by", 11),
        Column("files", "Files", 7, "number"),
        Column("flagged", "Files differing", 15, "number"),
        Column("highest", "Highest", 9),
        Column("audio_langs", "Audio languages (files)", 26),
        Column("language", "Language profile (files)", 30),
        Column("what", "What differs (files)", 40),
        Column("layouts", "Track layouts", 13, "number"),
        Column("baseline_source", "Baseline", 11),
        Column("baseline", "Baseline track layout", 60),
        Column("others", "Other track layouts (files)", 80),
    ])
    for audit in result.groups:
        flagged = len({d.file for d in audit.differences})
        others = [f"{text} ({count})" for text, count in audit.layouts.items() if text != audit.baseline_layout]
        per_subject = Counter()
        for subject in {(d.file, d.subject) for d in audit.differences}:
            per_subject[subject[1]] += 1
        what = ", ".join(f"{subj} ({n})" for subj, n in per_subject.most_common())
        levels = {level for level, _ in file_levels(audit).values()}
        highest = next((p for p in PRIORITIES if p in levels), "")
        langs = Counter()
        for media in audit.group.files:
            for lang in {s.language for s in media.streams_of("audio")}:
                langs[lang] += 1
        audio_langs = ", ".join(f"{lang} {n}" for lang, n in langs.most_common())
        statuses = ", ".join(f"{st} {n}" for st, n in Counter(audit.language_status.values()).most_common())
        table.rows.append([
            audit.group.key, audit.group.how, len(audit.group.files), flagged, highest, audio_langs, statuses, what,
            len(audit.layouts),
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


# ---------------------------------------------------------------------------
# Concise overview for the XLSX "Files" sheet: one cell per track and short
# episode names. The CSV and JSON reports keep the detailed form.

_SEPARATORS = " -._([{"


def _strip_extension(name: str) -> str:
    stem, dot, ext = name.rpartition(".")
    return stem if dot and 1 <= len(ext) <= 5 else name


def short_names(names: list[str]) -> list[str]:
    """Drop the text every name in a group shares at the start (the show name)
    and the bracketed release tags they share at the end."""
    stems = [_strip_extension(n) for n in names]
    if len(stems) < 2:
        return stems
    prefix = stems[0]
    for s in stems[1:]:
        while not s.startswith(prefix):
            prefix = prefix[:-1]
    cut = max((prefix.rfind(c) for c in _SEPARATORS), default=-1) + 1 if prefix else 0
    suffix = stems[0]
    for s in stems[1:]:
        while not s.endswith(suffix):
            suffix = suffix[1:]
    bracket = suffix.find("[")
    tail = len(suffix) - bracket if bracket >= 0 else 0
    out = []
    for s in stems:
        core = s[cut: len(s) - tail if tail else len(s)].strip(" -._")
        out.append(core or s)
    return out


_LAYOUTS = {"mono": "1.0", "stereo": "2.0", "quad": "4.0"}


def channel_text(stream: Stream) -> str:
    layout = (stream.channel_layout or "").lower()
    if layout:
        if layout in _LAYOUTS:
            return _LAYOUTS[layout]
        base = layout.split("(", 1)[0]
        if base and base[0].isdigit():
            return base
        return layout
    by_count = {1: "1.0", 2: "2.0", 6: "5.1", 8: "7.1"}
    if stream.channels:
        return by_count.get(stream.channels, f"{stream.channels}ch")
    return ""


SHORT_CODECS = {
    "hdmv_pgs_subtitle": "pgs", "subrip": "srt", "dvd_subtitle": "vobsub", "mov_text": "tx3g",
    "webvtt": "vtt", "dvb_subtitle": "dvbsub", "eac3": "eac3", "truehd": "truehd",
}


def short_codec(codec: str | None) -> str:
    return SHORT_CODECS.get(codec or "", codec or "")


_NOISE = {
    "sub", "subs", "subtitle", "subtitles", "dub", "dubbed", "audio", "original", "track", "full",
    "dialogue", "stereo", "surround", "mono", "aac", "ac3", "eac3", "dts", "flac", "opus", "truehd",
    "atmos", "lpcm", "pcm", "mp3", "ddp", "dd", "srt", "ass", "ssa", "pgs", "sup", "signs", "songs",
    "forced", "sdh", "cc", "commentary", "hi", "default", "ma", "hd", "x", "and", "the", "ch",
}


def informative_title(stream: Stream) -> str | None:
    """The track title, when it says something the cell does not already show."""
    title = (stream.title or "").strip()
    if not title:
        return None
    words = re.findall(r"[^\W\d_]+", title.casefold())
    own = {stream.language}
    named = language_from_title(title)
    leftover = [w for w in words if w not in _NOISE and not (LANGUAGE_NAMES.get(w) in own)]
    if named and named != stream.language:
        return title  # the title names a different language than the tag
    return title if leftover else None


def track_text(stream: Stream) -> str:
    if stream.language_source == "title":
        name = language_from_title(stream.title)
        parts = [f'"{language_name(name) or stream.title}"']
    else:
        parts = [stream.language]
    if stream.role != "main":
        parts.append(stream.role)
    if stream.codec:
        parts.append(short_codec(stream.codec))
    if stream.type == "audio":
        ch = channel_text(stream)
        if ch:
            parts.append(ch)
    if stream.default:
        parts.append("default")
    if stream.forced and stream.role != "forced":
        parts.append("forced")
    if stream.hearing_impaired and stream.role != "sdh":
        parts.append("HI")
    if stream.external:
        parts.append("ext")
    if stream.language_source != "title":
        title = informative_title(stream)
        if title:
            parts.append(f'"{title}"')
    return " · ".join(parts)


@dataclass
class Overview(Table):
    group_of_row: list[int] = field(default_factory=list)  # group number per row, for banding
    levels: list[str | None] = field(default_factory=list)  # highest issue priority per row
    status_col: str = "status"


_ABSOLUTE = re.compile(r"^((?:S\d+)?E\d+(?:-?E\d+)*) - \d{1,4} - ", re.IGNORECASE)


def _resolution_label(video: Stream) -> str:
    if not (video.width and video.height):
        return ""
    standard = {(3840, 2160): "2160p", (1920, 1080): "1080p", (1280, 720): "720p",
                (720, 480): "480p", (720, 576): "576p"}
    return standard.get((video.width, video.height), f"{video.width}x{video.height}")


_ID_TAG = re.compile(r"\s*[\[{](?:tvdb|tmdb|imdb|anidb)[-=][^\]}]*[\]}]", re.IGNORECASE)


def display_show(name: str) -> str:
    """Show name without Sonarr/Radarr id tags such as [tvdb-12345]."""
    return _ID_TAG.sub("", name).strip() or name


def video_text(media: MediaFile) -> str:
    video = media.video
    if video is None:
        return "no video"
    codec = video.codec or ""
    if video.bit_depth and video.bit_depth != 8:
        codec = f"{codec} {video.bit_depth}-bit"
    return " · ".join(x for x in (_resolution_label(video), codec, video.hdr or "") if x)


def overview_table(result: AuditResult, audio_slots: int = 4, sub_slots: int = 4) -> Overview:
    # Only as many track columns as the report needs, up to the limits.
    audio_slots = max(1, min(audio_slots, max((len(a.track_groups["audio"]) for a in result.groups), default=0)))
    sub_slots = max(1, min(sub_slots, max((len(a.track_groups["subtitle"]) for a in result.groups), default=0)))
    with_language = any(a.language_status for a in result.groups)
    columns = [Column("status", "Status", 8)]
    if with_language:
        columns.append(Column("language", "Language", 10))
    columns += [
        Column("episode", "Episode", 34),
        Column("show", "Show", 22),
        Column("season", "Season", 10),
        Column("video", "Video", 24),
    ]
    columns += [Column(f"a{n}", f"Audio {n}", 24) for n in range(1, audio_slots + 1)]
    columns.append(Column("a_more", "+A", 4, "number"))
    columns += [Column(f"s{n}", f"Subtitle {n}", 22) for n in range(1, sub_slots + 1)]
    columns.append(Column("s_more", "+S", 4, "number"))
    columns += [
        Column("duration", "Length", 8),
        Column("size_mb", "Size MB", 9, "number"),
        Column("file", "File name", 60),
        Column("path", "Relative path", 60),
    ]
    table = Overview(columns)
    keys = [c.key for c in columns]

    for group_no, audit in enumerate(result.groups):
        names = short_names([m.name for m in audit.group.files])
        if audit.group.how == "season":
            names = [_ABSOLUTE.sub(r"\1 - ", n) for n in names]
        levels = file_levels(audit)
        for media, short in zip(audit.group.files, names):
            diffs = audit.differences_for(media.relative_path)
            subjects = {x for d in diffs if d.kind not in ("language_from_title",) for x in release_subjects(d)}
            assigned = audit.assignments[media.relative_path]
            level, count = levels.get(media.relative_path, (None, 0))
            row: dict[str, object] = {
                "status": status_text(audit, level, count),
                "language": audit.language_status.get(media.relative_path, ""),
                "episode": short,
                "video": video_text(media),
                "duration": _duration(media.duration),
                "size_mb": _mb(media.size),
                "show": display_show(audit.group.show),
                "season": audit.group.season,
                "file": media.name,
                "path": "" if media.relative_path == media.name else media.relative_path,
            }
            marks: set[str] = set()
            if any(x.startswith("video ") for x in subjects):
                marks.add("video")
                # Show the exact size when the resolution is what differs.
                if any(x.startswith("video resolution") for x in subjects) and media.video:
                    v = media.video
                    row["video"] = str(row["video"]).replace(_resolution_label(v), f"{v.width}x{v.height}", 1)
            for kind, prefix, slots in (("audio", "a", audio_slots), ("subtitle", "s", sub_slots)):
                groups = audit.track_groups[kind]
                for n, tg in enumerate(groups[:slots], 1):
                    key = f"{prefix}{n}"
                    stream = assigned.get(tg.id)
                    row[key] = track_text(stream) if stream else MISSING
                    touched = (
                        f"{kind} {tg.label}" in subjects
                        or f"{kind} {tg.label} codec" in subjects
                        or f"{kind} {tg.label} channels" in subjects
                        or f"{kind} order" in subjects
                        or (stream is not None and f"{kind} default" in subjects
                            and stream.default != _baseline_default(audit, tg.label, kind))
                    )
                    if touched:
                        marks.add(key)
                row[f"{prefix}_more"] = max(0, len(groups) - slots) or ""
            for key in marks:
                if row[key] not in (MISSING, ""):
                    row[key] = f"≠ {row[key]}"
            index = len(table.rows)
            table.rows.append([row.get(k, "") for k in keys])
            table.marked.update((index, k) for k in marks)
            table.group_of_row.append(group_no)
            table.levels.append(level)
            if level and level != "low":
                table.flagged_rows.add(index)
    return table
