"""Rank differences by priority and merge runs of consecutive files into one issue.

Priority is about how likely a difference is to matter, not about which value
is right: a file that cannot be read or is missing an audio track the rest of
its season has ranks above a different default flag or an extra track.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from continuity_ledger.application.rules import VARIED_KIND, highest, strict_priority
from continuity_ledger.domain.models import AuditResult, Difference, GroupAudit

PRIORITIES = ("critical", "high", "medium", "low")
LATEST_NOTE = "the season's most recent episodes (for example not dubbed yet)"
SHOW_LATEST_NOTE = "the show's most recent episodes; the dub may not exist yet"


def priority_of(diff: Difference) -> str:
    """A difference's priority: the one the audit rules set, else the strict preset's."""
    return diff.priority or strict_priority(diff)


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
    rule: str = ""  # the check that set the priority
    rule_source: str = ""  # the scope that set it: preset:standard, global, library:/path, show:Name
    parts: tuple = ()  # for a "different release" line: the checks folded into it

    @property
    def count(self) -> int:
        return len(self.files)


def _issues_for_group(audit: GroupAudit) -> list[Issue]:
    order = {m.relative_path: i for i, m in enumerate(audit.group.files)}
    last = len(audit.group.files) - 1
    buckets: dict[tuple[str, str, str, str], list[int]] = {}
    first: dict[tuple[str, str, str, str], Difference] = {}
    for d in audit.differences:
        key = (d.kind, d.subject, d.baseline, d.actual)
        buckets.setdefault(key, []).append(order[d.file])
        first.setdefault(key, d)
    rules = audit.rules
    issues: list[Issue] = []
    for key, indexes in buckets.items():
        kind, subject, baseline, actual = key
        sample = first[key]
        indexes = sorted(set(indexes))
        runs: list[list[int]] = [[indexes[0]]]
        for i in indexes[1:]:
            if i == runs[-1][-1] + 1:
                runs[-1].append(i)
            else:
                runs.append([i])
        for run in runs:
            level, rule, source = priority_of(sample), sample.rule, sample.rule_source
            note = ""
            if kind == "missing_in_show" and actual.startswith("missing, recent"):
                note = SHOW_LATEST_NOTE
            elif (kind == "missing_track" and subject.startswith("audio ") and len(run) >= 2
                  and _latest(audit, run, last)):
                # The season's latest episodes lack a track: probably a dub that is not out yet.
                level, source = rules.priority("dub_not_yet") if rules else ("low", "")
                rule, note = "dub_not_yet", LATEST_NOTE
                if level == "off" or "dub_not_yet" in rules.hidden:
                    continue
            issues.append(Issue(
                level, audit.group.key, audit.group.show, audit.group.season, kind, subject, baseline,
                actual, [audit.group.files[i].relative_path for i in run], run[0], note, rule, source,
                sample.parts,
            ))
    if rules is not None and rules.summarize("varied_groups"):
        issues = _summarize_varied(audit, issues, rules)
    return issues


_EPISODE = re.compile(r"S(\d{1,4})E(\d{1,4})", re.IGNORECASE)


def _episode(name: str) -> tuple[int, int] | None:
    match = _EPISODE.search(name)
    return (int(match.group(1)), int(match.group(2))) if match else None


def _latest(audit: GroupAudit, run: list[int], last: int) -> bool:
    """True when a run of files are the group's latest episodes, but not all of them.

    Uses SxxEyy episode numbers when every file has one (file names can sort differently
    from episode order), else the order of the files."""
    numbers = [_episode(m.name) for m in audit.group.files]
    if all(numbers):
        inside = [numbers[i] for i in run]
        outside = [numbers[i] for i in range(len(numbers)) if i not in set(run)]
        return bool(outside) and min(inside) > max(outside)
    return run[-1] == last and run[0] > 0


VARIED_SHARE = 0.8  # a group "varies" when at least 80% of its files have medium or low findings


def _summarize_varied(audit: GroupAudit, issues: list[Issue], rules) -> list[Issue]:
    n = len(audit.group.files)
    minor = [i for i in issues if i.priority in ("medium", "low")]
    # Untagged audio alone does not make a group "varied"; it is folded in when the group is.
    files = {f for i in minor if i.rule != "audio_untagged" for f in i.files}
    if n < 3 or len(files) < n * VARIED_SHARE or len(minor) < 2:
        return issues
    order = {m.relative_path: i for i, m in enumerate(audit.group.files)}
    subjects = sorted({i.subject for i in minor})
    shown = ", ".join(subjects[:6]) + (f" and {len(subjects) - 6} more" if len(subjects) > 6 else "")
    summary = Issue(
        highest(i.priority for i in minor), audit.group.key, audit.group.show, audit.group.season, VARIED_KIND,
        shown, "files differ from each other", f"{sum(i.count for i in minor)} findings",
        sorted(files, key=order.get), min(order[f] for f in files),
        "summarized because most files of this group differ; see the Files sheet for details",
        VARIED_KIND, rules.summary["varied_groups"][1])
    return [i for i in issues if i.priority not in ("medium", "low")] + [summary]


def build_issues(result: AuditResult) -> list[Issue]:
    issues: list[Issue] = []
    for audit in result.groups:
        issues.extend(_issues_for_group(audit))
    for media in result.unreadable:
        folder = media.relative_path.replace("\\", "/").rsplit("/", 1)[0] if "/" in media.relative_path else ""
        issues.append(Issue("critical", folder, "", "", "unreadable", "file", "readable",
                            media.probe_error or "unreadable", [media.relative_path], rule="unreadable"))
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
