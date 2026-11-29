"""Rank differences by priority and merge runs of consecutive files into one issue.

Priority is about how likely a difference is to matter, not about which value
is right: a file that cannot be read or is missing an audio track the rest of
its season has ranks above a different default flag or an extra track.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from continuity_ledger.domain.models import AuditResult, Difference, GroupAudit

PRIORITIES = ("critical", "high", "medium", "low")
LATEST_NOTE = "the season's most recent episodes (for example not dubbed yet)"
SHOW_LATEST_NOTE = "the show's most recent episodes; the dub may not exist yet"


def _channel_count(text: str) -> int | None:
    named = {"mono": 1, "stereo": 2, "quad": 4}
    low = text.lower()
    if low in named:
        return named[low]
    match = re.match(r"(\d+)\.(\d)", low)
    if match:
        return int(match.group(1)) + int(match.group(2))
    match = re.match(r"(\d+)ch", low)
    return int(match.group(1)) if match else None


def priority_of(diff: Difference) -> str:
    kind, subject = diff.kind, diff.subject
    if kind == "unreadable":
        return "critical"
    if kind == "pref_missing_audio":
        return "low" if diff.actual == "untagged audio" else "high"
    if kind == "pref_default":
        return "medium"
    if kind == "pref_missing_subtitle":
        return "low"
    if kind == "duration_short":
        return "high"
    if kind == "missing_in_show":
        return "high" if diff.actual == "missing" else "low"
    if kind == "missing_track" and diff.actual.endswith("audio instead"):
        return "low"
    if kind == "missing_track":
        if subject.startswith("audio "):
            return "high"
        words = subject.split(" ")
        if diff.baseline.endswith(", additional") or len(words) > 2:
            return "medium"  # an additional subtitle language, a second track, signs, forced, SDH, ext
        return "high"
    if kind == "channels_differs":
        base, actual = _channel_count(diff.baseline), _channel_count(diff.actual)
        if base is not None and actual is not None and actual > base:
            return "low"
        return "high"
    if kind in ("codec_differs", "video_differs", "order_differs", "language_title_conflict"):
        return "medium"
    return "low"  # default_differs, extra_track, language_from_title


@dataclass
class Issue:
    priority: str
    group: str
    show: str
    season: str
    kind: str
    subject: str
    baseline: str
    actual: str
    files: list[str] = field(default_factory=list)  # relative paths, in episode order
    first: int = 0  # index of the first file in the group
    note: str = ""

    @property
    def count(self) -> int:
        return len(self.files)


def _issues_for_group(audit: GroupAudit) -> list[Issue]:
    order = {m.relative_path: i for i, m in enumerate(audit.group.files)}
    last = len(audit.group.files) - 1
    buckets: dict[tuple[str, str, str, str], list[int]] = {}
    for d in audit.differences:
        buckets.setdefault((d.kind, d.subject, d.baseline, d.actual), []).append(order[d.file])
    issues: list[Issue] = []
    for (kind, subject, baseline, actual), indexes in buckets.items():
        indexes = sorted(set(indexes))
        runs: list[list[int]] = [[indexes[0]]]
        for i in indexes[1:]:
            if i == runs[-1][-1] + 1:
                runs[-1].append(i)
            else:
                runs.append([i])
        for run in runs:
            probe = Difference(audit.group.key, "", kind, subject, baseline, actual)
            level = priority_of(probe)
            note = ""
            if kind == "missing_in_show" and actual.startswith("missing, recent"):
                note = SHOW_LATEST_NOTE
            elif (kind == "missing_track" and subject.startswith("audio ") and run[-1] == last
                  and len(run) >= 2 and run[0] > 0):
                level, note = "low", LATEST_NOTE
            issues.append(Issue(
                level, audit.group.key, audit.group.show, audit.group.season, kind, subject, baseline,
                actual, [audit.group.files[i].relative_path for i in run], run[0], note,
            ))
    return issues


def build_issues(result: AuditResult) -> list[Issue]:
    issues: list[Issue] = []
    for audit in result.groups:
        issues.extend(_issues_for_group(audit))
    for media in result.unreadable:
        folder = media.relative_path.replace("\\", "/").rsplit("/", 1)[0] if "/" in media.relative_path else ""
        issues.append(Issue("critical", folder, "", "", "unreadable", "file", "readable",
                            media.probe_error or "unreadable", [media.relative_path]))
    rank = {p: i for i, p in enumerate(PRIORITIES)}
    group_rank = {a.group.key: i for i, a in enumerate(result.groups)}
    issues.sort(key=lambda x: (rank[x.priority], group_rank.get(x.group, -1), x.first, x.kind, x.subject))
    return issues


def file_levels(audit: GroupAudit) -> dict[str, tuple[str, int]]:
    """Per file: the highest priority among its issues, and how many issues it has."""
    rank = {p: i for i, p in enumerate(PRIORITIES)}
    out: dict[str, tuple[str, int]] = {}
    for issue in _issues_for_group(audit):
        for path in issue.files:
            level, count = out.get(path, ("low", 0))
            if count == 0 or rank[issue.priority] < rank[level]:
                level = issue.priority
            out[path] = (level, count + 1)
    return out
