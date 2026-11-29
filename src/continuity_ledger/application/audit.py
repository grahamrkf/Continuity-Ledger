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
from continuity_ledger.application.naming import merge_split_seasons, name_differences
from continuity_ledger.application.preferences import ProfileSet, check_preferences
from continuity_ledger.application.rules import (
    STRICT, EffectiveRules, RuleSet, apply_rules, check_requirements,
)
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
    rules: RuleSet | None = None  # audit rules; None is the strict preset (every difference, as in 0.1)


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


def _defaults(assigned: dict[str, Stream], kind: str, labels: dict[str, str], skip_roles=frozenset()) -> str:
    ids = [k for k, s in assigned.items() if k.startswith(kind + ":") and s.default and s.role not in skip_roles]
    return ", ".join(labels[k] for k in ids) or "none"


def _same_defaults_untagged(expected: str, actual: str) -> bool:
    """Default lists that only differ by an untagged track where the other has a tagged one."""
    a, b = expected.split(", "), actual.split(", ")
    if len(a) != len(b):
        return False
    for x, y in zip(a, b):
        xs, ys = x.split(" ", 1), y.split(" ", 1)
        if x != y and not ("und" in (xs[0], ys[0]) and xs[1:] == ys[1:]):
            return False
    return True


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


def _channel_total(stream: Stream) -> str:
    if stream.channels:
        return f"{stream.channels}ch"
    return _channels(stream)


TEXT_SUBTITLES = frozenset({"subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text", "ttml", "microdvd",
                            "subviewer", "subviewer1", "sami", "realtext", "jacosub", "mpl2", "pjs", "stl",
                            "vplayer", "eia_608"})
IMAGE_SUBTITLES = frozenset({"hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub", "dvb_teletext"})


def subtitle_family(codec: str | None) -> str:
    if codec in TEXT_SUBTITLES:
        return "text"
    if codec in IMAGE_SUBTITLES:
        return "image"
    return codec or "unknown"


def _size(text: str) -> tuple[int, int] | None:
    match = re.fullmatch(r"(\d+)x(\d+)", text)
    return (int(match.group(1)), int(match.group(2))) if match else None


MINOR_RESOLUTION = "video resolution (same class)"
FULL_SUBTITLE_ROLES = frozenset({"main", "sdh"})


def resolution_tier(value: str) -> str:
    """SD, 720p, 1080p or 2160p, from the width or height, whichever is larger for its class."""
    size = _size(value)
    if size is None:
        return value
    width, height = size
    if width >= 3000 or height >= 1800:
        return "2160p"
    if width >= 1700 or height >= 900:
        return "1080p"
    if width >= 1100 or height >= 650:
        return "720p"
    return "SD"


def _main_audio_track(files, compared, track_groups, counted) -> str | None:
    candidates = [tg for tg in track_groups["audio"] if counted(tg.id) and tg.role == "main"]
    if not candidates:
        return None
    holders = {tg.id: sum(1 for m in files if tg.id in compared[m.relative_path]) for tg in candidates}
    most = max(holders.values())
    top = [tg.id for tg in candidates if holders[tg.id] == most]
    if len(top) > 1:
        defaults = Counter(k for m in files for k, st in compared[m.relative_path].items()
                           if k in top and st.default)
        if defaults:
            key, count = defaults.most_common(1)[0]
            if count * 2 > len(files):
                return key
    return top[0]


def _channel_rule(baseline: str, actual: str, main_track: bool) -> str:
    from continuity_ledger.application.rules import _channel_count
    base, now = _channel_count(baseline), _channel_count(actual)
    if base is not None and now is not None and now > base:
        return "channels_more"
    if not main_track:
        return "channels_fewer_dub"
    if base == 2 and now == 1:
        return "channels_mono"
    return "channels_fewer"


def resolution_classes(values: dict[str, str], pct: float) -> dict[str, str]:
    """Map each resolution to the most common resolution within ``pct`` percent of it."""
    if pct <= 0:
        return {v: v for v in set(values.values())}
    mapping: dict[str, str] = {}
    canon: list[tuple[int, int]] = []
    for value, _ in Counter(values.values()).most_common():
        size = _size(value)
        if size is None:
            mapping[value] = value
            continue
        for c in canon:
            if abs(size[0] - c[0]) <= c[0] * pct / 100 and abs(size[1] - c[1]) <= c[1] * pct / 100:
                mapping[value] = f"{c[0]}x{c[1]}"
                break
        else:
            canon.append(size)
            mapping[value] = value
    return mapping


# Related languages: a tag of the first and a title naming the second is not a conflict.
RELATED_LANGUAGES = {
    "cat": "spa", "baq": "spa", "glg": "spa", "enm": "eng", "yue": "chi", "cmn": "chi", "ind": "may",
    "may": "ind", "kan": "hin", "mal": "hin", "tel": "hin", "tam": "hin", "mar": "hin", "ben": "hin",
    "guj": "hin", "pan": "hin", "urd": "hin",
}


def _rules_for(group: MediaGroup, options: AuditOptions) -> EffectiveRules:
    ruleset = options.rules or STRICT
    path = group.files[0].path if group.files else group.library
    return ruleset.effective(path, group.show)


def audit_group(group: MediaGroup, options: AuditOptions, deferred: set[str] = frozenset(),
                rules: EffectiveRules | None = None, show_diffs: list[Difference] = ()) -> GroupAudit:
    """Audit one group: compare its files, add the show-wide findings (``show_diffs``, from
    ``show_audio_differences``), language profile and requirement checks, then apply the rules.

    Track groups in ``deferred`` are checked across the whole show instead, so their presence is
    not compared here. ``rules`` defaults to the rules in ``options`` (strict when none)."""
    rules = rules or _rules_for(group, options)
    eq = rules.eq
    files = group.files
    track_groups, assignments = match_group(files)
    labels = _labels(track_groups)

    ignore_commentary = eq("ignore_commentary")

    def counted(key: str) -> bool:
        return not (ignore_commentary and key.split(":")[2].split("+")[0] in ("commentary", "descriptive"))

    compared = {p: {k: s for k, s in a.items() if counted(k)} for p, a in assignments.items()}
    file_layouts = {m.relative_path: layout_text(compared[m.relative_path], labels) for m in files}
    layouts = Counter(file_layouts.values())

    roles_eq, ext_eq = eq("subtitle_roles_count_as_language"), eq("external_subs_count_as_embedded")

    def compatible(a: str, b: str, full: bool = False) -> bool:
        """Two different subtitle track groups that count as the same language under the rules.
        With ``full``, a missing full subtitle (main or SDH) is only replaced by a full one,
        never by a forced or signs track."""
        ka, la, ra, _ = a.split(":")
        kb, lb, rb, _ = b.split(":")
        if ka != "subtitle" or kb != "subtitle" or la != lb or a == b:
            return False
        role_a, role_b = ra.split("+")[0], rb.split("+")[0]
        ext_a, ext_b = ra.endswith("+ext"), rb.endswith("+ext")
        if role_a == role_b and ext_a == ext_b:
            return False
        if full and role_a in FULL_SUBTITLE_ROLES and role_b not in FULL_SUBTITLE_ROLES:
            return False
        return (role_a == role_b or roles_eq) and (ext_a == ext_b or ext_eq)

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
        _file_facts(audit, labels, rules)
        _finish(audit, options, rules, show_diffs)
        return audit

    def diff(media: MediaFile, kind: str, subject: str, baseline: str, actual: str) -> None:
        audit.differences.append(Difference(group.key, media.relative_path, kind, subject, baseline, actual))

    # The group's main audio track: the main-role track most files have; among equally common ones,
    # the one most files mark as default (when most agree), else the first. A missing track or a
    # channel drop there matters more than on a dub. With untagged_as_one, untagged (und) and
    # tagged main tracks count as the same track.
    main_audio = _main_audio_track(files, compared, track_groups, counted)
    untagged_same = eq("untagged_as_one")

    def is_main(key: str) -> bool:
        if main_audio is None or key == main_audio:
            return key == main_audio or main_audio is None
        k1, l1, r1, o1 = key.split(":")
        _, l2, r2, o2 = main_audio.split(":")
        return untagged_same and "und" in (l1, l2) and r1 == r2 == "main" and o1 == o2 == "1"

    # The second audio language (the dub of a dual-audio season) still matters; a third or later
    # language (a set of foreign dubs) is "additional".
    others = [tg.id for tg in track_groups["audio"]
              if counted(tg.id) and tg.role == "main" and tg.ordinal == 1 and not is_main(tg.id)]
    secondary = others[0] if others else None

    def missing_audio(media: MediaFile, key: str, subject: str, expected: str, actual: str) -> None:
        diff(media, "missing_track", subject, expected, actual)
        if key.startswith("audio:") and actual == "missing" and not is_main(key) and key != secondary:
            audit.differences[-1].rule = "missing_audio_additional"

    # Track presence and order, against the baseline layout.
    if baseline_layout is not None:
        reference = baseline_file or next(p for p, t in file_layouts.items() if t == baseline_layout)
        base_ids = list(compared[reference])
        sub_rank = {tg.id: i for i, tg in enumerate(track_groups["subtitle"])}
        for media in files:
            ids = list(compared[media.relative_path])
            if file_layouts[media.relative_path] == baseline_layout:
                continue
            for key in base_ids:
                if key not in ids and key not in deferred and not any(compatible(key, k, True) for k in ids):
                    expected = "present, additional" if sub_rank.get(key, 0) > 0 else "present"
                    missing_audio(media, key, f"{key.split(':')[0]} {labels[key]}", expected,
                                  _swap_text(key, [k for k in ids if k not in base_ids]))
            for key in ids:
                if key not in base_ids and key not in deferred and not any(compatible(key, k) for k in base_ids):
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
        holders_of = {tg.id: {m.relative_path for m in files if tg.id in compared[m.relative_path]}
                      for kind in TRACK_TYPES for tg in track_groups[kind] if counted(tg.id)}
        common = [k for k, h in holders_of.items() if len(h) * 2 > n]
        for kind in TRACK_TYPES:
            for rank, tg in enumerate(track_groups[kind]):
                if tg.id in deferred or not counted(tg.id):
                    continue
                holders = holders_of[tg.id]
                subject = f"{kind} {tg.label}"
                # Track groups are ordered most common first; the first subtitle group is the
                # season's main subtitle, the rest are additional languages.
                expected = f"present in {len(holders)} of {n}"
                if kind == "subtitle" and rank > 0:
                    expected += ", additional"
                for media in files:
                    has = media.relative_path in holders
                    if len(holders) * 2 > n and not has:
                        if not any(compatible(tg.id, k, True) for k in compared[media.relative_path]):
                            missing_audio(media, tg.id, subject, expected, "missing")
                    elif len(holders) * 2 < n and has:
                        if not any(compatible(tg.id, k) for k in common):
                            diff(media, "extra_track", subject, f"absent in {n - len(holders)} of {n}", "present")

    # Default tracks, against the group's clear majority.
    for kind in TRACK_TYPES:
        skip = frozenset({"forced", "signs"}) if kind == "subtitle" and roles_eq else frozenset()
        values = {m.relative_path: _defaults(compared[m.relative_path], kind, labels, skip) for m in files}
        expected = (
            values[baseline_file] if baseline_file else clear_majority(list(values.values()))
        )
        if expected is None:
            continue
        for media in files:
            actual = values[media.relative_path]
            if actual == expected:
                continue
            if kind == "audio" and eq("untagged_as_one") and _same_defaults_untagged(expected, actual):
                continue
            diff(media, "default_differs", f"{kind} default", expected, actual)

    if options.compare_codecs:
        for kind in TRACK_TYPES:
            for tg in track_groups[kind]:
                if not counted(tg.id):
                    continue
                holders = [m for m in files if tg.id in assignments[m.relative_path]]
                stream_of = {m.relative_path: assignments[m.relative_path][tg.id] for m in holders}

                def expected_of(values: dict[str, str]) -> str | None:
                    return values.get(baseline_file) if baseline_file else clear_majority(list(values.values()))

                channel_key = _channel_total if eq("channel_layout_variants") else _channels
                channel_values = {p: channel_key(s) for p, s in stream_of.items()} if kind == "audio" else {}
                channel_expected = expected_of(channel_values) if channel_values else None

                codec_key = (lambda s: subtitle_family(s.codec)) if (
                    kind == "subtitle" and eq("subtitle_codec") == "text-vs-image") else (
                    lambda s: s.codec or "unknown")
                codec_values = {p: codec_key(s) for p, s in stream_of.items()}
                codec_expected = expected_of(codec_values)
                if codec_expected is not None:
                    if baseline_file in stream_of:
                        shown = stream_of[baseline_file].codec or "unknown"
                    else:
                        shown = next(stream_of[p].codec or "unknown" for p, v in codec_values.items()
                                     if v == codec_expected)
                    if codec_expected in ("text", "image"):
                        shown = f"{shown} ({codec_expected})"
                    expected_total = _majority_total(stream_of, baseline_file)
                    for media in holders:
                        path = media.relative_path
                        if codec_values[path] == codec_expected:
                            continue
                        if (kind == "audio" and eq("audio_codec_when_channels_match")
                                and _channel_total(stream_of[path]) == expected_total):
                            continue
                        diff(media, "codec_differs", f"{kind} {tg.label} codec", shown,
                             stream_of[path].codec or "unknown")
                if channel_expected is not None and not eq("channels_when_same_language") and kind == "audio":
                    main_track = is_main(tg.id)
                    shown = next(_channels(stream_of[p]) for p, v in channel_values.items() if v == channel_expected)
                    if baseline_file in stream_of:
                        shown = _channels(stream_of[baseline_file])
                    for media in holders:
                        if channel_values[media.relative_path] != channel_expected:
                            stream = stream_of[media.relative_path]
                            diff(media, "channels_differs", f"{kind} {tg.label} channels", shown, _channels(stream))
                            audit.differences[-1].rule = _channel_rule(shown, _channels(stream), main_track)

    # Video properties.
    if options.compare_video:
        props = {m.relative_path: _video_props(m) for m in files}
        names = sorted({n for p in props.values() for n in p})
        for name in names:
            values = {path: p.get(name, "none") for path, p in props.items()}
            mapped = values
            if name == "resolution":
                classes = resolution_classes(values, rules.tol("resolution_pct"))
                mapped = {p: classes[v] for p, v in values.items()}
            expected = mapped[baseline_file] if baseline_file else clear_majority(list(mapped.values()))
            if name == "resolution" and eq("resolution_class"):
                # Compare SD / 720p / 1080p / 2160p; a change within a class is a minor finding.
                tiers = {p: resolution_tier(v) for p, v in values.items()}
                tier = tiers[baseline_file] if baseline_file else clear_majority(list(tiers.values()))
                if tier is not None:
                    shown = expected or next(mapped[p] for p, t in tiers.items() if t == tier)
                    for media in files:
                        path = media.relative_path
                        if tiers[path] != tier:
                            diff(media, "video_differs", "video resolution", f"{shown} ({tier})",
                                 f"{values[path]} ({tiers[path]})")
                        elif expected is not None and mapped[path] != expected:
                            diff(media, "video_differs", MINOR_RESOLUTION, expected, values[path])
                continue
            if expected is None:
                continue
            for media in files:
                if mapped[media.relative_path] != expected:
                    diff(media, "video_differs", f"video {name}", expected, values[media.relative_path])

    # Much shorter than the rest of the group (possible truncated file). Only in groups whose
    # files are normally about the same length: not specials, and not shows made of segments.
    ratio = rules.tol("duration_short_pct") / 100
    durations = sorted(m.duration for m in files if m.duration)
    if len(durations) >= 3 and not is_specials(group.season):
        typical = median(durations)
        short = [d for d in durations if d < typical * ratio]
        rest = [d for d in durations if d >= typical * ratio]
        similar = sum(1 for d in rest if abs(d - typical) <= typical * SIMILAR_DURATION)
        # A few short files in a group of evenly long files; many short files means the
        # show simply has episodes of different lengths.
        if len(short) <= max(1, len(durations) * SHORT_SHARE) and similar >= len(rest) * SIMILAR_SHARE:
            for media in files:
                if media.duration and media.duration < typical * ratio:
                    diff(media, "duration_short", "duration", _minutes(typical), _minutes(media.duration))

    # Much smaller or larger per minute than the rest of the group.
    if rules.priority("file_size")[0] != "off":
        rates = {m.relative_path: m.size / (m.duration / 60) for m in files
                 if m.duration and m.duration > 0 and m.size}
        if len(rates) >= 3:
            typical = median(rates.values())
            low, high = rules.tol("size_low_pct") / 100, rules.tol("size_high_pct") / 100
            for media in files:
                rate = rates.get(media.relative_path)
                if rate is not None and (rate < typical * low or rate > typical * high):
                    diff(media, "file_size", "file size", f"{_mb(typical)} per minute (median)",
                         f"{_mb(rate)} per minute")

    # A file name pattern that differs from the rest of the group.
    if rules.priority("name_pattern")[0] != "off":
        audit.differences.extend(name_differences(group))

    _file_facts(audit, labels, rules)
    _finish(audit, options, rules, show_diffs)
    return audit


def _mb(size: float) -> str:
    return f"{size / (1024 * 1024):.1f} MB"


def _majority_total(stream_of: dict[str, Stream], baseline_file: str | None) -> str | None:
    if baseline_file in stream_of:
        return _channel_total(stream_of[baseline_file])
    return clear_majority([_channel_total(s) for s in stream_of.values()])


def _finish(audit: GroupAudit, options: AuditOptions, rules: EffectiveRules, show_diffs) -> None:
    if audit.baseline_source != "inventory":
        audit.differences.extend(show_diffs)
    if options.profiles is not None and not options.profiles.empty:
        check_preferences(audit, options.profiles)
    check_requirements(audit, rules)
    apply_rules(audit, rules)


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


def _file_facts(audit: GroupAudit, labels: dict[str, str], rules: EffectiveRules | None = None) -> None:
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
                if rules is not None and rules.eq("related_title_languages") and (
                        RELATED_LANGUAGES.get(stream.language) == title_language):
                    continue
                if stream.role == "signs":
                    audit.differences.append(Difference(
                        audit.group.key, media.relative_path, "language_title_conflict", subject,
                        f"tag {stream.language}", f'title "{stream.title}"', rule="language_title_conflict_signs"))
                    continue
                audit.differences.append(Difference(
                    audit.group.key, media.relative_path, "language_title_conflict", subject,
                    f"tag {stream.language}", f'title "{stream.title}"'))


SHOW_MOSTLY = 0.8  # a language at least 80% of the show's episodes have is one of its main languages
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
                if actual == "missing" and count < n * SHOW_MOSTLY:
                    found[g.key][-1].rule = "missing_audio_show_partial"
    return deferred, found


def audit_scan(scan: ScanResult, options: AuditOptions | None = None) -> AuditResult:
    options = options or AuditOptions()
    parts = [p for p in scan.root.replace("\\", "/").split("/") if p]
    root_name = parts[-1] if parts else scan.root
    root_parent = parts[-2] if len(parts) > 1 else None
    groups = group_files(scan.readable, root_name, options.grouping, root_parent)
    for g in groups:
        g.library = scan.root
    split_diffs: dict[str, list[Difference]] = {}
    if options.grouping == "auto":
        groups, split_diffs = merge_split_seasons(groups, season_number)
    deferred, show_diffs = show_audio_differences(groups) if options.grouping == "auto" else ({}, {})
    for key, diffs in split_diffs.items():
        show_diffs[key] = diffs + list(show_diffs.get(key, []))
    audits = [audit_group(g, options, deferred.get(g.key, set()), show_diffs=show_diffs.get(g.key, []))
              for g in groups]
    return AuditResult(
        root=scan.root,
        groups=audits,
        unreadable=scan.unreadable,
        meta={"grouping": options.grouping, "reference": options.reference,
              "skipped_extras": list(getattr(scan, "skipped_extras", [])),
              "profiles": sorted({name for a in audits for name in a.profiles.values()}),
              "rules": {"preset": (options.rules or STRICT).preset, "file": (options.rules or STRICT).source}},
    )
