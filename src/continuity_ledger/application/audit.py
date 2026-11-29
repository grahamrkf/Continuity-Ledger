"""Consistency audit: compare every file in a group with the group's baseline.

The audit is descriptive. It has no language preferences; a value is only
ever reported as *different from the baseline*, never as wrong.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from statistics import median

from continuity_ledger.application.group import group_files
from continuity_ledger.application.match_tracks import TRACK_TYPES, match_group
from continuity_ledger.application.preferences import ProfileSet, check_preferences
from continuity_ledger.application.scan import ScanResult
from continuity_ledger.domain.languages import language_from_title, same_language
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
    profiles: "ProfileSet | None" = None  # optional language profiles; None keeps the audit neutral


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


def _swap_text(missing: str, extra: list[str]) -> str:
    """ "missing", or a note that the file has the same kind of audio with or without a tag."""
    kind, language, role, _ = missing.split(":")
    if kind != "audio" or role != "main":
        return "missing"
    for key in extra:
        k, lang, r, _ = key.split(":")
        if k == "audio" and r == "main" and (lang == "und") != (language == "und"):
            return "untagged audio instead" if lang == "und" else "tagged audio instead"
    return "missing"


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


def audit_group(group: MediaGroup, options: AuditOptions, deferred: set[str] = frozenset()) -> GroupAudit:
    """Compare the files of one group. Track groups in ``deferred`` are checked across the
    whole show instead (see ``show_audio_differences``), so their presence is not compared here."""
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
            elif len(files) >= 3:
                source = "tracks"  # no common layout: compare each track group's presence instead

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
            sub_rank = {tg.id: i for i, tg in enumerate(track_groups["subtitle"])}
            for key in base_ids:
                if key not in ids and key not in deferred:
                    expected = "present, additional" if sub_rank.get(key, 0) > 0 else "present"
                    diff(media, "missing_track", f"{key.split(':')[0]} {labels[key]}", expected,
                         _swap_text(key, [k for k in ids if k not in base_ids]))
            for key in ids:
                if key not in base_ids and key not in deferred:
                    diff(media, "extra_track", f"{key.split(':')[0]} {labels[key]}", "absent", "present")
            for kind in TRACK_TYPES:
                common_base = [k for k in base_ids if k in ids and k.startswith(kind + ":")]
                common_file = [k for k in ids if k in base_ids and k.startswith(kind + ":")]
                if common_base != common_file:
                    diff(media, "order_differs", f"{kind} order",
                         ", ".join(labels[k] for k in common_base), ", ".join(labels[k] for k in common_file))
    elif source == "tracks":
        # Every file has its own mix of tracks. A track most files have is expected;
        # a track only a few files have is extra. Exactly half is not reported.
        n = len(files)
        for kind in TRACK_TYPES:
            for rank, tg in enumerate(track_groups[kind]):
                if tg.id in deferred:
                    continue
                holders = {m.relative_path for m in files if tg.id in assignments[m.relative_path]}
                subject = f"{kind} {tg.label}"
                # Track groups are ordered most common first; the first subtitle group is the
                # season's main subtitle, the rest are additional languages.
                expected = f"present in {len(holders)} of {n}"
                if kind == "subtitle" and rank > 0:
                    expected += ", additional"
                for media in files:
                    has = media.relative_path in holders
                    if len(holders) * 2 > n and not has:
                        diff(media, "missing_track", subject, expected, "missing")
                    elif len(holders) * 2 < n and has:
                        diff(media, "extra_track", subject, f"absent in {n - len(holders)} of {n}", "present")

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

    # Much shorter than the rest of the group (possible truncated file). Only in groups whose
    # files are normally about the same length: not specials, and not shows made of segments.
    durations = sorted(m.duration for m in files if m.duration)
    if len(durations) >= 3 and not is_specials(group.season):
        typical = median(durations)
        short = [d for d in durations if d < typical * SHORT_DURATION_RATIO]
        rest = [d for d in durations if d >= typical * SHORT_DURATION_RATIO]
        similar = sum(1 for d in rest if abs(d - typical) <= typical * SIMILAR_DURATION)
        # A few short files in a group of evenly long files; many short files means the
        # show simply has episodes of different lengths.
        if len(short) <= max(1, len(durations) * SHORT_SHARE) and similar >= len(rest) * SIMILAR_SHARE:
            for media in files:
                if media.duration and media.duration < typical * SHORT_DURATION_RATIO:
                    diff(media, "duration_short", "duration", _minutes(typical), _minutes(media.duration))

    _file_facts(audit, labels)
    return audit


SHORT_DURATION_RATIO = 0.6  # under 60% of the group's median length
SIMILAR_DURATION = 0.15  # "about the same length": within 15% of the median ...
SIMILAR_SHARE = 0.8  # ... for at least 80% of the other files
SHORT_SHARE = 0.2  # and at most 20% of the files are short


def season_number(season: str) -> int | None:
    """0 for specials, the number in "Season 03" / "S03", None when there is none."""
    if re.match(r"^specials?$", season.strip(), re.IGNORECASE):
        return 0
    match = re.search(r"\d+", season)
    return int(match.group()) if match else None


def is_specials(season: str) -> bool:
    return season_number(season) == 0 if season else False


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
            elif title_language and stream.language != "und" and not same_language(stream.language, title_language):
                audit.differences.append(Difference(
                    audit.group.key, media.relative_path, "language_title_conflict", subject,
                    f"tag {stream.language}", f'title "{stream.title}"'))


DUB_TAIL_SHARE = 0.75  # the show's latest episodes: a final stretch where at least 75% lack the track
RECENT = "missing, recent episodes"
UNTAGGED = "und"


def _main_audio(media: MediaFile) -> set[str]:
    return {s.language for s in media.streams_of("audio") if s.role == "main"}


def _tail_start(missing: set[int], n: int) -> int | None:
    """Start of the final stretch of episodes that mostly lack a track, or None."""
    best, count = None, 0
    for j in range(n - 1, -1, -1):
        if j in missing:
            count += 1
            if count >= 2 and count >= (n - j) * DUB_TAIL_SHARE:
                best = j
    return best


def show_audio_differences(groups: list[MediaGroup]) -> tuple[dict[str, set[str]], dict[str, list[Difference]]]:
    """Audio languages checked across a whole show rather than per season.

    For each show (the season folders under one show folder, specials left out), an audio
    language that most episodes have is expected in every episode. Episodes without it are
    reported; when they are the show's latest episodes (a dub that has not caught up yet)
    they are marked as such and ranked low. Seasons where most episodes lack the language
    are then not reported backwards as having an "extra" track.

    Returns the track group ids handled this way per group key, and the differences per group key.
    """
    by_show: dict[str, list[MediaGroup]] = defaultdict(list)
    for g in groups:
        number = season_number(g.season) if g.how == "season" else None
        if number:
            by_show[g.key.rsplit("/", 1)[0]].append(g)
    deferred: dict[str, set[str]] = defaultdict(set)
    found: dict[str, list[Difference]] = defaultdict(list)
    for seasons in by_show.values():
        seasons.sort(key=lambda g: season_number(g.season) or 0)
        episodes = [(g, m) for g in seasons for m in g.files]
        n = len(episodes)
        if n < 3:
            continue
        languages = [_main_audio(m) for _, m in episodes]
        counts = Counter(lang for langs in languages for lang in langs)
        for lang, count in counts.items():
            if count * 2 <= n:
                continue
            key = f"audio:{lang}:main:1"
            for g in seasons:
                deferred[g.key].add(key)
            missing = {i for i, langs in enumerate(languages) if lang not in langs}
            # An untagged track where the show has a tagged one (or the reverse) is most likely
            # the same audio with a missing or added tag: reported, but low and not as a gap.
            swapped = {i for i in missing if (UNTAGGED in languages[i]) != (lang == UNTAGGED)
                       and languages[i]}
            tail = _tail_start(missing - swapped, n)
            baseline = f"show: {count} of {n} episodes"
            for i in sorted(missing):
                g, media = episodes[i]
                if i in swapped:
                    actual = "untagged audio instead" if lang != UNTAGGED else "tagged audio instead"
                else:
                    actual = RECENT if tail is not None and i >= tail else "missing"
                found[g.key].append(Difference(g.key, media.relative_path, "missing_in_show",
                                               f"audio {lang}", baseline, actual))
    return deferred, found


def audit_scan(scan: ScanResult, options: AuditOptions | None = None) -> AuditResult:
    options = options or AuditOptions()
    parts = [p for p in scan.root.replace("\\", "/").split("/") if p]
    root_name = parts[-1] if parts else scan.root
    root_parent = parts[-2] if len(parts) > 1 else None
    groups = group_files(scan.readable, root_name, options.grouping, root_parent)
    for g in groups:
        g.library = scan.root
    deferred, show_diffs = show_audio_differences(groups) if options.grouping == "auto" else ({}, {})
    audits = []
    for g in groups:
        audit = audit_group(g, options, deferred.get(g.key, set()))
        if audit.baseline_source != "inventory":
            audit.differences.extend(show_diffs.get(g.key, []))
        if options.profiles is not None and not options.profiles.empty:
            check_preferences(audit, options.profiles)
        audits.append(audit)
    return AuditResult(
        root=scan.root,
        groups=audits,
        unreadable=scan.unreadable,
        meta={"grouping": options.grouping, "reference": options.reference,
              "skipped_extras": list(getattr(scan, "skipped_extras", [])),
              "profiles": sorted({name for a in audits for name in a.profiles.values()})},
    )
