"""Assign audio and subtitle streams to track groups across the files of a group.

Identity is (type, language, role, ordinal). The ordinal separates repeated
tracks with the same language and role inside one file (for example an
English 5.1 and an English 2.0 track): the first is #1, the second #2.
Codec, channels and default/forced flags are never part of identity; they
are compared afterwards. External subtitle files get their own identity
(role suffix ``+ext``), so an ``Episode.en.srt`` next to a file with an
embedded English subtitle is not mistaken for a second embedded track.

This is deliberately simple and deterministic (algorithm version 1).
"""

from __future__ import annotations

from collections import defaultdict
from statistics import median

from continuity_ledger.domain.models import MediaFile, Stream, TrackGroup

ALGORITHM_VERSION = 1
TRACK_TYPES = ("audio", "subtitle")


def track_role(stream: Stream) -> str:
    return f"{stream.role}+ext" if stream.external else stream.role


def track_key(stream: Stream, ordinal: int) -> str:
    return f"{stream.type}:{stream.language}:{track_role(stream)}:{ordinal}"


def assign_file(media: MediaFile) -> dict[str, Stream]:
    """Map track-group ids to this file's streams."""
    out: dict[str, Stream] = {}
    for kind in TRACK_TYPES:
        seen: dict[tuple[str, str], int] = defaultdict(int)
        for stream in media.streams_of(kind):
            role = track_role(stream)
            seen[(stream.language, role)] += 1
            out[track_key(stream, seen[(stream.language, role)])] = stream
    return out


def match_group(files: list[MediaFile]) -> tuple[dict[str, list[TrackGroup]], dict[str, dict[str, Stream]]]:
    """Return track groups per type in display order, and per-file assignments."""
    assignments = {media.relative_path: assign_file(media) for media in files}
    positions: dict[str, list[int]] = defaultdict(list)
    first_seen: dict[str, int] = {}
    order = 0
    for media in files:
        for kind in TRACK_TYPES:
            ids = [k for k in assignments[media.relative_path] if k.startswith(kind + ":")]
            for position, key in enumerate(ids):
                positions[key].append(position)
                if key not in first_seen:
                    first_seen[key] = order
                    order += 1

    groups: dict[str, list[TrackGroup]] = {kind: [] for kind in TRACK_TYPES}
    for key, pos in positions.items():
        kind, language, role, ordinal = key.split(":")
        groups[kind].append(
            TrackGroup(id=key, type=kind, language=language, role=role,
                       ordinal=int(ordinal), position=float(median(pos)))
        )
    for kind in TRACK_TYPES:
        # Most common tracks first, then by typical position, then first appearance.
        groups[kind].sort(key=lambda g: (-len(positions[g.id]), g.position, first_seen[g.id]))
    return groups, assignments
