"""Consistency audit: compare every file in a group with the group's baseline.

The audit is descriptive. It has no language preferences; a value is only
ever reported as *different from the baseline*, never as wrong.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from statistics import median

from continuity_ledger.application.group import group_files
from continuity_ledger.application.match_tracks import TRACK_TYPES, match_group
from continuity_ledger.application.scan import ScanResult
from continuity_ledger.domain.languages import language_from_title
from continuity_ledger.domain.models import (
    AuditResult, Difference, GroupAudit, MediaFile, MediaGroup, Stream, TrackGroup,
)

TYPE_LABEL = {"audio": "audio", "subtitle": "sub"}


@dataclass
class AuditOptions:
    grouping: str = "auto"  # auto, folder, root
    reference: str | None = None  # substring of a file name used as the baseline in its group
    compare_codecs: bool = True
    compare_video: bool = True


def clear_majority(values: list[str]) -> str | None:
    """Most common value if it is strictly most common and covers at least half."""
    if not values:
        return None
    ranked = Counter(values).most_common()
    top, count = ranked[0]
    if len(ranked) > 1 and ranked[1][1] == count:
        return None
    if count * 2 < len(values):
        return None
    return top


def _labels(track_groups: dict[str, list[TrackGroup]]) -> dict[str, str]:
    return {tg.id: tg.label for kind in TRACK_TYPES for tg in track_groups[kind]}


def layout_text(assigned: dict[str, Stream], labels: dict[str, str]) -> str:
    """Human-readable, comparable layout: track groups in file order, per type."""
    parts = []
    for kind in TRACK_TYPES:
        ids = [k for k in assigned if k.startswith(kind + ":")]
        parts.append(f"{TYPE_LABEL[kind]}: " + (", ".join(labels[k] for k in ids) or "none"))
    return " | ".join(parts)


def _defaults(assigned: dict[str, Stream], kind: str, labels: dict[str, str]) -> str:
    ids = [k for k, s in assigned.items() if k.startswith(kind + ":") and s.default]
    return ", ".join(labels[k] for k in ids) or "none"


def _video_props(media: MediaFile) -> dict[str, str]:
    video = media.video
    if video is None:
        return {"video": "none"}
    return {
        "resolution": f"{video.width}x{video.height}" if video.width and video.height else "unknown",
        "video codec": video.codec or "unknown",
        "HDR": video.hdr or "unknown",
        "bit depth": str(video.bit_depth) if video.bit_depth else "unknown",
    }


def _channels(stream: Stream) -> str:
    if stream.channel_layout:
        return stream.channel_layout
    return f"{stream.channels}ch" if stream.channels else "unknown"


def audit_group(group: MediaGroup, options: AuditOptions) -> GroupAudit:
    files = group.files
    track_groups, assignments = match_group(files)
    labels = _labels(track_groups)
    file_layouts = {m.relative_path: layout_text(assignments[m.relative_path], labels) for m in files}
    layouts = Counter(file_layouts.values())

    baseline_layout: str | None = None
    baseline_file: str | None = None
    source = "none"
    if group.how == "singles":
        source = "inventory"
    elif len(files) == 1:
        source = "single"
    else:
        if options.reference:
            needle = options.reference.casefold()
            matches = [m for m in files if needle in m.name.casefold()]
            if matches:
                baseline_file = matches[0].relative_path
                baseline_layout = file_layouts[baseline_file]
                source = "reference"
        if baseline_layout is None:
            top = clear_majority(list(file_layouts.values()))
            if top is not None:
                baseline_layout = top
                source = "majority"

    audit = GroupAudit(group, track_groups, assignments, dict(layouts.most_common()),
                       source, baseline_layout)
    if source in ("single", "inventory"):
        _file_facts(audit, labels)
        return audit

    def diff(media: MediaFile, kind: str, subject: str, baseline: str, actual: str) -> None:
        audit.differences.append(Difference(group.key, media.relative_path, kind, subject, baseline, actual))

    # Track presence and order, against the baseline layout.
    if baseline_layout is not None:
        reference = baseline_file or next(p for p, t in file_layouts.items() if t == baseline_layout)
        base_ids = list(assignments[reference])
        for media in files:
            ids = list(assignments[media.relative_path])
            if file_layouts[media.relative_path] == baseline_layout:
                continue
            for key in base_ids:
                if key not in ids:
                    diff(media, "missing_track", f"{key.split(':')[0]} {labels[key]}", "present", "missing")
            for key in ids:
                if key not in base_ids:
                    diff(media, "extra_track", f"{key.split(':')[0]} {labels[key]}", "absent", "present")
            for kind in TRACK_TYPES:
                common_base = [k for k in base_ids if k in ids and k.startswith(kind + ":")]
                common_file = [k for k in ids if k in base_ids and k.startswith(kind + ":")]
                if common_base != common_file:
                    diff(media, "order_differs", f"{kind} order",
                         ", ".join(labels[k] for k in common_base), ", ".join(labels[k] for k in common_file))

    # Default tracks, against the group's clear majority.
    for kind in TRACK_TYPES:
        values = {m.relative_path: _defaults(assignments[m.relative_path], kind, labels) for m in files}
        expected = (
            values[baseline_file] if baseline_file else clear_majority(list(values.values()))
        )
        if expected is None:
            continue
        for media in files:
            if values[media.relative_path] != expected:
                diff(media, "default_differs", f"{kind} default", expected, values[media.relative_path])

    # Codec and channels within each track group.
    if options.compare_codecs:
        for kind in TRACK_TYPES:
            for tg in track_groups[kind]:
                holders = [m for m in files if tg.id in assignments[m.relative_path]]
                props = {"codec": lambda s: s.codec or "unknown"}
                if kind == "audio":
                    props["channels"] = _channels
                for name, getter in props.items():
                    values = {m.relative_path: getter(assignments[m.relative_path][tg.id]) for m in holders}
                    expected = (
                        values.get(baseline_file) if baseline_file else clear_majority(list(values.values()))
                    )
                    if expected is None:
                        continue
                    for media in holders:
                        if values[media.relative_path] != expected:
                            diff(media, f"{name}_differs", f"{kind} {tg.label} {name}", expected,
                                 values[media.relative_path])

    # Video properties.
    if options.compare_video:
        props = {m.relative_path: _video_props(m) for m in files}
        names = sorted({n for p in props.values() for n in p})
        for name in names:
            values = {path: p.get(name, "none") for path, p in props.items()}
            expected = values[baseline_file] if baseline_file else clear_majority(list(values.values()))
            if expected is None:
                continue
            for media in files:
                if values[media.relative_path] != expected:
                    diff(media, "video_differs", f"video {name}", expected, values[media.relative_path])

    # Much shorter than the rest of the group (possible truncated file).
    durations = sorted(m.duration for m in files if m.duration)
    if len(durations) >= 3:
        typical = median(durations)
        for media in files:
            if media.duration and media.duration < typical * SHORT_DURATION_RATIO:
                diff(media, "duration_short", "duration", _minutes(typical), _minutes(media.duration))

    _file_facts(audit, labels)
    return audit


SHORT_DURATION_RATIO = 0.6


def _minutes(seconds: float) -> str:
    return f"{seconds / 60:.0f} min"


def _file_facts(audit: GroupAudit, labels: dict[str, str]) -> None:
    """Facts about single files that do not depend on the baseline."""
    for media in audit.group.files:
        for key, stream in audit.assignments[media.relative_path].items():
            subject = f"{key.split(':')[0]} {labels[key]}"
            title_language = language_from_title(stream.title)
            if stream.language_source == "title":
                audit.differences.append(Difference(
                    audit.group.key, media.relative_path, "language_from_title", subject,
                    "language tag", f'untagged, title "{stream.title}"'))
            elif title_language and stream.language not in ("und", title_language):
                audit.differences.append(Difference(
                    audit.group.key, media.relative_path, "language_title_conflict", subject,
                    f"tag {stream.language}", f'title "{stream.title}"'))


def audit_scan(scan: ScanResult, options: AuditOptions | None = None) -> AuditResult:
    options = options or AuditOptions()
    parts = [p for p in scan.root.replace("\\", "/").split("/") if p]
    root_name = parts[-1] if parts else scan.root
    root_parent = parts[-2] if len(parts) > 1 else None
    groups = group_files(scan.readable, root_name, options.grouping, root_parent)
    return AuditResult(
        root=scan.root,
        groups=[audit_group(g, options) for g in groups],
        unreadable=scan.unreadable,
        meta={"grouping": options.grouping, "reference": options.reference},
    )
