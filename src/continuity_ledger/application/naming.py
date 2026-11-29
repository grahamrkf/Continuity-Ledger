"""File naming checks: one season split across folders, and a naming pattern that changes
within a season.

Both are descriptive like the rest of the audit. A season whose episodes sit in two folders
of the same show ("Season 1" and "Season 01") is audited as one season, and the files in the
smaller folder are reported. Within a season, each file name is reduced to its pattern (the
text before the episode number, how the episode number is written, and the shape of what
follows it), and files whose pattern differs from the season's usual one are reported.

Release tags in brackets ([Bluray-1080p], [x265]) are not part of the pattern; a different
release is already reported by the track and video checks.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from continuity_ledger.domain.models import Difference, MediaFile, MediaGroup
from continuity_ledger.domain.sorting import natural_key

SPLIT_KIND = "season_split"
PATTERN_KIND = "name_pattern"
MIN_FILES = 3  # a name pattern needs at least this many files to have a usual form

_EXTENSION = re.compile(r"\.[A-Za-z0-9]{2,4}$")
_BRACKETS = re.compile(r"\[[^\]]*\]|\([^)]*\)|\{[^}]*\}")
_TAG_IN_PARENS = re.compile(r"\d{3,4}p|x26[45]|h\.?26[45]|hevc|avc|web|bd\b|blu-?ray|dvd|hdtv|10.?bit",
                            re.IGNORECASE)
_YEAR = re.compile(r"^\((19|20)\d{2}\)$")
_MARKERS = [
    ("S01E01", re.compile(r"S\d{1,4}[ ._-]?E\d{1,4}(?:[ ._-]?-?E\d{1,4})*", re.IGNORECASE)),
    ("1x01", re.compile(r"(?<![\dA-Za-z])\d{1,2}x\d{2,4}(?!\d)", re.IGNORECASE)),
    ("E01", re.compile(r"(?<![A-Za-z])(?:episode|ep|e)[ ._]?\d{1,4}(?!\d)", re.IGNORECASE)),
    ("01", re.compile(r"(?<= - )\d{1,4}(?:v\d)?(?=$|[ ._\-\[(])")),  # "Show - 05" first, then any
    ("01", re.compile(r"(?<=[ ._-])\d{1,4}(?:v\d)?(?=$|[ ._\-\[(])")),
]
MARKER_TEXT = {"S01E01": "S01E01", "1x01": "1x01", "E01": "E01 or Episode 01",
               "01": "episode number alone", "none": "no episode number"}

_EPISODE = re.compile(r"S(\d{1,4})[ ._-]?E(\d{1,4})", re.IGNORECASE)


@dataclass(frozen=True)
class NamePattern:
    """A file name reduced to the parts that stay the same from episode to episode."""

    before: str  # text before the episode number, normalized ("show name 2019 []")
    marker: str  # how the episode number is written: S01E01, 1x01, E01, 01, none
    after: str  # the shape of what follows: "- t []" (separator, title, tags)
    dotted: bool  # words joined by dots (Show.S01E05.Title.1080p) rather than spaces

    def differences(self, other: "NamePattern") -> list[str]:
        out = []
        if self.before != other.before:
            out.append("other text before the episode number")
        if self.marker != other.marker:
            out.append("another episode number style")
        if self.after != other.after:
            out.append("another layout after the episode number")
        if self.dotted != other.dotted:
            out.append("dots instead of spaces" if other.dotted else "spaces instead of dots")
        return out


def _blank(text: str) -> str:
    """The text with the inside of every bracket replaced, so numbers there are not found."""
    return _BRACKETS.sub(lambda m: m.group()[0] + "_" * (len(m.group()) - 2) + m.group()[-1], text)


def _words(text: str) -> str:
    return " ".join(re.sub(r"[^0-9a-z]+", " ", text.casefold()).split())


def _before(text: str) -> str:
    parts = []
    pos = 0
    for m in _BRACKETS.finditer(text):
        parts.append(_words(text[pos:m.start()]))
        token = m.group()
        if _YEAR.match(token):
            parts.append(token[1:-1])
        elif token.startswith("(") and not _TAG_IN_PARENS.search(token):
            parts.append(_words(token))
        else:
            parts.append("[]")
        pos = m.end()
    parts.append(_words(text[pos:]))
    return " ".join(p for p in parts if p)


def _after(text: str) -> str:
    tokens: list[str] = []
    stripped = text.lstrip(" ._")
    if stripped.startswith("-"):
        tokens.append("-")
    pos = 0
    for m in list(_BRACKETS.finditer(text)) + [None]:
        chunk = text[pos:m.start()] if m else text[pos:]
        if re.search(r"[0-9A-Za-z]", chunk):
            tokens.append("t")
        if m is None:
            break
        token = m.group()
        if token.startswith("(") and not _TAG_IN_PARENS.search(token):
            tokens.append("t")  # "(1)" or "(Part 2)" in an episode title
        else:
            tokens.append("[]")
        pos = m.end()
    out: list[str] = []
    for t in tokens:
        if not out or out[-1] != t:
            out.append(t)
    return " ".join(out)


def stem(name: str) -> str:
    return _EXTENSION.sub("", name)


def name_pattern(name: str) -> NamePattern:
    text = stem(name)
    dotted = " " not in text and text.count(".") >= 2
    blank = _blank(text)
    for marker, regex in _MARKERS:
        m = regex.search(blank)
        if m:
            return NamePattern(_before(text[:m.start()]), marker, _after(text[m.end():]), dotted)
    return NamePattern(_before(text), "none", "", dotted)


def _majority(values: list) -> object | None:
    counts = Counter(values).most_common(2)
    if not counts:
        return None
    top, n = counts[0]
    if len(counts) > 1 and counts[1][1] == n:
        return None
    return top if n * 2 >= len(values) else None


def name_differences(group: MediaGroup) -> list[Difference]:
    """Files whose name pattern differs from the one most files of the group share."""
    files = group.files
    if group.how not in ("season", "folder") or len(files) < MIN_FILES:
        return []
    patterns = {m.relative_path: name_pattern(m.name) for m in files}
    usual = _majority(list(patterns.values()))
    if usual is None:
        return []
    example: dict[NamePattern, str] = {}
    count = Counter(patterns.values())
    for m in files:
        example.setdefault(patterns[m.relative_path], m.name)
    baseline = f"like {example[usual]} ({count[usual]} of {len(files)} files)"
    out = []
    for m in files:
        pattern = patterns[m.relative_path]
        if pattern == usual:
            continue
        parts = usual.differences(pattern)
        what = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
        out.append(Difference(group.key, m.relative_path, PATTERN_KIND, "file name", baseline,
                              f"{what}: like {example[pattern]}"))
    return out


def _episode_order(files: list[MediaFile]):
    numbers = [_EPISODE.search(m.name) for m in files]
    if all(numbers):
        return sorted(files, key=lambda m: (tuple(int(x) for x in _EPISODE.search(m.name).groups()),
                                            natural_key(m.relative_path)))
    return files


def merge_split_seasons(groups: list[MediaGroup], season_number) -> tuple[list[MediaGroup], dict[str, list[Difference]]]:
    """Merge season groups of one show that have the same season number ("Season 1" and
    "Season 01"). The merged group keeps the key of the folder with the most files; the files
    of the other folders are reported. Returns the groups and the differences per group key."""
    by_season: dict[tuple[str, int], list[MediaGroup]] = defaultdict(list)
    for g in groups:
        if g.how != "season":
            continue
        number = season_number(g.season)
        if number is not None:
            by_season[(g.key.rsplit("/", 1)[0], number)].append(g)
    found: dict[str, list[Difference]] = {}
    replaced: dict[str, MediaGroup | None] = {}
    for parts in by_season.values():
        if len(parts) < 2:
            continue
        parts.sort(key=lambda g: (-len(g.files), natural_key(g.key)))
        main = parts[0]
        names = [g.key.rsplit("/", 1)[-1] for g in parts]
        merged = MediaGroup(key=main.key, show=main.show, season=" + ".join(names), how="season",
                            files=_episode_order([m for g in parts for m in g.files]), library=main.library,
                            folders=[g.key for g in parts])
        baseline = f"{names[0]} ({len(main.files)} files)"
        diffs = []
        for g, name in zip(parts[1:], names[1:]):
            for m in g.files:
                diffs.append(Difference(merged.key, m.relative_path, SPLIT_KIND, "season folder", baseline,
                                        f"{name} ({len(g.files)} files)"))
        order = {m.relative_path: i for i, m in enumerate(merged.files)}
        diffs.sort(key=lambda d: order[d.file])
        found[merged.key] = diffs
        replaced[main.key] = merged
        for g in parts[1:]:
            replaced[g.key] = None
    if not replaced:
        return groups, found
    out = []
    for g in groups:
        if g.key in replaced:
            if replaced[g.key] is not None:
                out.append(replaced[g.key])
        else:
            out.append(g)
    return out, found
