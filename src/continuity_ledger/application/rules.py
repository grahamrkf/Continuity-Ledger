"""Audit rules: which differences are reported, and at what priority.

The audit itself stays descriptive: it lists how files differ from their group's
baseline. Rules decide what happens to those differences afterwards:

- **checks**: a priority per check (critical, high, medium, low) or ``off``;
- **tolerances**: how far a value may be from the baseline before it differs;
- **equivalences**: values that count as the same while comparing (stereo vs 5.1,
  an SDH subtitle vs a plain one, an external .srt vs an embedded track);
- **requirements**: conditional language rules ("an English subtitle when the audio
  is not English");
- **summaries**: presentation rules that fold many small findings into one line;
- **groups**: how Specials and extras folders are treated, and shows to ignore.

Rules come from a preset (``strict`` keeps every difference, as in 0.1; ``standard``
drops the usual noise), then the rules file's global values, then the longest
matching library folder, then the show. Every reported difference records the
check and the scope that set its priority.

This module has no Qt and no I/O besides reading and writing the rules file, so the
CLI and the GUI share it.
"""

from __future__ import annotations

import copy
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from continuity_ledger.domain.languages import _ALIASES, LANGUAGE_NAMES, normalize_language
from continuity_ledger.domain.models import Difference

PRIORITIES = ("critical", "high", "medium", "low")
LEVELS = PRIORITIES + ("off",)
PRESETS = ("strict", "standard")
DEFAULT_PRESET = "standard"  # used by the CLI and GUI when no rules file says otherwise
GROUP_MODES = ("compare", "audio", "ignore")


class RulesError(ValueError):
    """A problem in a rules file. ``line`` and ``key`` point at it when known."""

    def __init__(self, message: str, path: str | None = None, line: int | None = None, key: str | None = None):
        where = ""
        if path:
            where = f"{path}:{line}: " if line else f"{path}: "
        super().__init__(where + message)
        self.path, self.line, self.key = path, line, key


# --------------------------------------------------------------------------- registry


@dataclass(frozen=True)
class Check:
    id: str
    family: str  # the audit's difference kind, also accepted as a key in [checks]
    label: str
    description: str
    strict: str
    standard: str
    affected_by: tuple[str, ...] = ()  # tolerances / equivalences that change what this check finds


_CHECK_LIST = [
    Check("unreadable", "unreadable", "Unreadable file", "ffprobe could not read the file.",
          "critical", "critical"),
    Check("missing_audio", "missing_track", "Missing audio track",
          "An audio track the rest of the season has is missing.", "high", "high", ("ignore_commentary",)),
    Check("missing_audio_additional", "missing_track", "Missing additional audio language",
          "A third or later audio language (for example one of several foreign dubs) is missing. The main "
          "language and the second one (the dub of a dual-audio season) stay missing_audio.", "high", "medium",
          ("ignore_commentary", "untagged_as_one")),
    Check("missing_audio_show", "missing_in_show", "Missing audio across the show",
          "An audio language most episodes of the show have is missing.", "high", "high"),
    Check("missing_audio_show_partial", "missing_in_show", "Missing audio only part of the show has",
          "An audio language 50-80% of the show's episodes have is missing (often a dub that covers only "
          "some seasons).", "high", "medium"),
    Check("dub_not_yet", "missing_in_show", "Recent episodes without the dub",
          "The latest episodes lack a language the rest of the show has; often the dub is not out yet.",
          "low", "off"),
    Check("audio_untagged", "missing_track", "Untagged instead of tagged audio",
          "The file has untagged (und) audio where the others have a tagged track, or the reverse.",
          "low", "low", ("untagged_as_one",)),
    Check("missing_subtitle", "missing_track", "Missing main subtitle",
          "The season's main subtitle language is missing.", "high", "high",
          ("subtitle_roles_count_as_language", "external_subs_count_as_embedded")),
    Check("missing_subtitle_additional", "missing_track", "Missing additional subtitle",
          "An additional subtitle language, a second track, or a signs, forced, SDH or external variant "
          "is missing.", "medium", "off",
          ("subtitle_roles_count_as_language", "external_subs_count_as_embedded")),
    Check("extra_audio", "extra_track", "Extra audio track", "An audio track the others do not have.",
          "low", "low", ("ignore_commentary", "untagged_as_one")),
    Check("extra_subtitle", "extra_track", "Extra subtitle track", "A subtitle track the others do not have.",
          "low", "off", ("subtitle_roles_count_as_language", "external_subs_count_as_embedded")),
    Check("audio_default", "default_differs", "Different default audio",
          "Another audio track is marked default.", "low", "low", ("untagged_as_one",)),
    Check("subtitle_default", "default_differs", "Different default subtitle",
          "Another subtitle track (or none) is marked default.", "low", "low",
          ("subtitle_roles_count_as_language",)),
    Check("audio_order", "order_differs", "Different audio order", "Audio tracks are in another order.",
          "medium", "medium"),
    Check("subtitle_order", "order_differs", "Different subtitle order",
          "Subtitle tracks are in another order.", "medium", "off"),
    Check("audio_codec", "codec_differs", "Different audio codec", "An audio track uses another codec.",
          "medium", "medium", ("audio_codec_when_channels_match",)),
    Check("subtitle_codec", "codec_differs", "Different subtitle codec",
          "A subtitle track uses another format.", "medium", "low", ("subtitle_codec",)),
    Check("channels_fewer", "channels_differs", "Fewer audio channels",
          "An audio track has fewer channels than the others (for example 2.0 instead of 5.1).",
          "high", "high", ("channels_when_same_language", "channel_layout_variants")),
    Check("channels_mono", "channels_differs", "Stereo dropping to mono",
          "The main audio track is mono where the others are stereo.", "high", "medium",
          ("channels_when_same_language",)),
    Check("channels_fewer_dub", "channels_differs", "Fewer channels on another language",
          "An audio track other than the group's main (default) one has fewer channels.", "high", "low",
          ("channels_when_same_language", "channel_layout_variants")),
    Check("channels_more", "channels_differs", "More audio channels",
          "An audio track has more channels than the others.", "low", "off",
          ("channels_when_same_language", "channel_layout_variants")),
    Check("video_resolution", "video_differs", "Different resolution", "The video has another resolution.",
          "medium", "medium", ("resolution_pct",)),
    Check("video_resolution_minor", "video_differs", "Different resolution, same class",
          "Another resolution within the same class (SD, 720p, 1080p, 2160p); only with resolution_class.",
          "medium", "low", ("resolution_class", "resolution_pct")),
    Check("video_codec", "video_differs", "Different video codec", "The video uses another codec.",
          "medium", "low"),
    Check("video_hdr", "video_differs", "Different HDR", "The video's HDR format differs.", "medium", "low"),
    Check("video_bit_depth", "video_differs", "Different bit depth", "The video's bit depth differs.",
          "medium", "off"),
    Check("video_missing", "video_differs", "No video", "The file has no video stream.", "medium", "high"),
    Check("duration_short", "duration_short", "Much shorter than the rest",
          "Possibly a truncated file.", "high", "high", ("duration_short_pct",)),
    Check("file_size", "file_size", "Unusual file size",
          "Much smaller or larger per minute than the rest of the group.", "off", "low",
          ("size_low_pct", "size_high_pct")),
    Check("season_split", "season_split", "Season split across folders",
          "The show has two folders for the same season (Season 1 and Season 01). They are audited as one "
          "season; the files in the smaller folder are reported.", "low", "low"),
    Check("name_pattern", "name_pattern", "File name pattern differs",
          "The file is named differently from the rest of its season: other text before the episode "
          "number, another episode number style, or another layout after it. Release tags in brackets "
          "are not compared.", "low", "low"),
    Check("language_title_conflict", "language_title_conflict", "Tag and title disagree",
          "The language tag and the track title name different languages.", "medium", "medium",
          ("related_title_languages",)),
    Check("language_title_conflict_signs", "language_title_conflict", "Signs track tag and title disagree",
          "A signs/songs subtitle whose title names another language than its tag (often 'English Signs' "
          "tagged jpn).", "medium", "low"),
    Check("language_from_title", "language_from_title", "Language read from title",
          "An untagged track whose title names a language.", "low", "low"),
    Check("pref_missing_audio", "pref_missing_audio", "Lacks preferred audio",
          "Language profile: the primary audio language is missing.", "high", "high"),
    Check("pref_untagged_audio", "pref_missing_audio", "Preferred audio untagged",
          "Language profile: only untagged audio where the primary language is expected.", "low", "low"),
    Check("pref_default", "pref_default", "Preferred audio not default",
          "Language profile: the expected language is present but not the default.", "medium", "medium"),
    Check("pref_missing_subtitle", "pref_missing_subtitle", "Lacks preferred subtitle",
          "Language profile: a subtitle language is missing.", "low", "low"),
]
CHECKS: dict[str, Check] = {c.id: c for c in _CHECK_LIST}
FAMILIES: dict[str, list[str]] = {}
for _c in _CHECK_LIST:
    FAMILIES.setdefault(_c.family, []).append(_c.id)
FAMILIES["missing_in_show"].append("audio_untagged")  # also comes from the show-wide check

# Difference kinds made by rules rather than by the comparison.
RELEASE_KIND = "release_differs"
REQUIRED_KIND = "required_missing"
VARIED_KIND = "group_varies"


@dataclass(frozen=True)
class Setting:
    name: str
    label: str
    description: str
    strict: object
    standard: object
    choices: tuple = ()  # allowed string values; empty for booleans and numbers


_TOLERANCE_LIST = [
    Setting("resolution_pct", "Resolution tolerance (%)",
            "Width and height within this many percent count as the same (704x480 vs 720x480).", 0, 10),
    Setting("duration_short_pct", "Short file (% of median)",
            "Files under this share of the group's median length are reported as short.", 60, 60),
    Setting("size_low_pct", "Small file (% of median per minute)",
            "Files under this share of the group's median size per minute are reported.", 50, 50),
    Setting("size_high_pct", "Large file (% of median per minute)",
            "Files over this share of the group's median size per minute are reported.", 200, 200),
]
TOLERANCES: dict[str, Setting] = {s.name: s for s in _TOLERANCE_LIST}

_EQUIVALENCE_LIST = [
    Setting("channels_when_same_language", "Ignore channel counts",
            "Stereo and 5.1 of the same language count as the same track.", False, False),
    Setting("channel_layout_variants", "Same channel count is the same layout",
            "5.1 and 5.1(side) count as the same.", False, True),
    Setting("audio_codec_when_channels_match", "Ignore audio codec when channels match",
            "A different audio codec is not reported when the channel count is the same.", False, True),
    Setting("resolution_class", "Compare resolution classes",
            "Compare SD, 720p, 1080p and 2160p; another size within the same class is a minor finding.",
            False, True),
    Setting("subtitle_codec", "Subtitle formats", "exact: any format change is reported; text-vs-image: "
            "only a change between text (SRT, ASS) and image (PGS, VobSub) formats.",
            "exact", "text-vs-image", ("exact", "text-vs-image")),
    Setting("subtitle_roles_count_as_language", "SDH, forced and signs count as the language",
            "A subtitle variant of the same language satisfies a missing subtitle and is not extra.",
            False, True),
    Setting("external_subs_count_as_embedded", "External subtitles count as embedded",
            "An Episode.en.srt next to the file counts the same as an embedded English subtitle.", False, True),
    Setting("ignore_commentary", "Ignore commentary tracks",
            "Commentary and audio description tracks are not compared and do not affect the baseline.",
            False, True),
    Setting("untagged_as_one", "Untagged audio is one finding",
            "Untagged (und) audio where the others have a tagged track gives one low finding, "
            "not missing + extra + different default.", False, True),
    Setting("related_title_languages", "Accept related language titles",
            "A title naming a closely related language (Catalan tagged, titled Spanish; enm titled English) "
            "is not a conflict.", False, True),
]
EQUIVALENCES: dict[str, Setting] = {s.name: s for s in _EQUIVALENCE_LIST}

_SUMMARY_LIST = [
    Setting("releases", "One line per different release",
            "A file that differs from its season in several release properties (codecs, video, defaults, "
            "order) gets one 'different release' line.", False, True),
    Setting("varied_groups", "One line for groups where most files differ",
            "When most files of a group differ from each other, the medium and low findings become one line.",
            False, True),
]
SUMMARIES: dict[str, Setting] = {s.name: s for s in _SUMMARY_LIST}

_GROUP_LIST = [
    Setting("specials", "Specials", "compare: like any season; audio: only audio-language checks; "
            "ignore: nothing reported.", "compare", "ignore", GROUP_MODES),
    Setting("extras", "Extras folders", "Featurettes, Trailers and other extras folders (only scanned with "
            "--include-extras).", "compare", "ignore", GROUP_MODES),
]
GROUP_SETTINGS: dict[str, Setting] = {s.name: s for s in _GROUP_LIST}

# Checks kept for Specials / extras in "audio" mode.
AUDIO_CHECKS = frozenset({"missing_audio", "missing_audio_additional", "audio_untagged", "extra_audio", "audio_default", "unreadable",
                          "pref_missing_audio", "pref_untagged_audio", "pref_default"})
# Checks folded into one "different release" line.
RELEASE_CHECKS = frozenset({"audio_codec", "subtitle_codec", "video_codec", "video_resolution",
                            "video_resolution_minor", "video_hdr",
                            "video_bit_depth", "audio_default", "subtitle_default", "audio_order",
                            "subtitle_order"})

SECTIONS = {"checks", "tolerances", "equivalent", "summary", "groups", "require", "ignore", "reason"}


# --------------------------------------------------------------------------- classification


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


_VIDEO_SUBJECTS = {"video resolution": "video_resolution", "video resolution (same class)": "video_resolution_minor", "video video codec": "video_codec",
                   "video HDR": "video_hdr", "video bit depth": "video_bit_depth", "video video": "video_missing"}


def classify(diff: Difference) -> str:
    """The check a difference belongs to."""
    if diff.rule:
        return diff.rule
    kind, subject, actual = diff.kind, diff.subject, diff.actual
    if kind == "pref_missing_audio":
        return "pref_untagged_audio" if actual == "untagged audio" else "pref_missing_audio"
    if kind == "missing_in_show":
        if actual == "missing":
            return "missing_audio_show"
        return "dub_not_yet" if actual.startswith("missing, recent") else "audio_untagged"
    if kind == "missing_track":
        if actual.endswith("audio instead"):
            return "audio_untagged"
        if subject.startswith("audio "):
            return "missing_audio"
        if diff.baseline.endswith(", additional") or len(subject.split(" ")) > 2:
            return "missing_subtitle_additional"
        return "missing_subtitle"
    if kind == "extra_track":
        return "extra_audio" if subject.startswith("audio ") else "extra_subtitle"
    if kind in ("default_differs", "order_differs", "codec_differs"):
        prefix = "audio" if subject.startswith("audio") else "subtitle"
        return f"{prefix}_{kind.split('_')[0]}"
    if kind == "channels_differs":
        base, now = _channel_count(diff.baseline), _channel_count(diff.actual)
        return "channels_more" if base is not None and now is not None and now > base else "channels_fewer"
    if kind == "video_differs":
        return _VIDEO_SUBJECTS.get(subject, "video_codec")
    if kind in CHECKS:
        return kind
    return kind  # unknown kinds keep their own name; priority falls back to low


def strict_priority(diff: Difference) -> str:
    """Priority under the strict preset (the 0.1 behaviour)."""
    check = CHECKS.get(classify(diff))
    return check.strict if check and check.strict != "off" else "low"


# --------------------------------------------------------------------------- rule sets


@dataclass(frozen=True)
class Requirement:
    track: str  # "audio" or "subtitle"
    language: str
    when: str = "always"  # always, no-audio:LANG, audio:LANG
    priority: str = "high"
    untagged: str | None = None  # treat untagged audio as this language when checking the condition

    @property
    def id(self) -> str:
        return f"{self.track}={self.language} when {self.when}"

    def describe(self) -> str:
        cond = "always" if self.when == "always" else (
            f"when there is no {self.when.split(':', 1)[1]} audio" if self.when.startswith("no-audio:")
            else f"when there is {self.when.split(':', 1)[1]} audio")
        return f"{self.track} {self.language} required {cond} ({self.priority})"


@dataclass
class Layer:
    """Values set in one scope of the rules file (global, one library, or one show)."""

    checks: dict[str, str] = field(default_factory=dict)  # check id or family -> level
    tolerances: dict[str, float] = field(default_factory=dict)
    equivalent: dict[str, object] = field(default_factory=dict)
    summary: dict[str, bool] = field(default_factory=dict)
    groups: dict[str, str] = field(default_factory=dict)
    require: list[Requirement] = field(default_factory=list)
    ignore: bool | None = None  # a show (or library) known to be bad: nothing is reported
    reason: str = ""

    @property
    def empty(self) -> bool:
        return not (self.checks or self.tolerances or self.equivalent or self.summary or self.groups
                    or self.require or self.ignore is not None or self.reason)


@dataclass
class EffectiveRules:
    """Resolved rules for one scope. Each value is paired with the scope that set it."""

    preset: str
    checks: dict[str, tuple[str, str]]
    tolerances: dict[str, tuple[float, str]]
    equivalent: dict[str, tuple[object, str]]
    summary: dict[str, tuple[bool, str]]
    groups: dict[str, tuple[str, str]]
    require: list[tuple[Requirement, str]]
    ignored: tuple[bool, str, str] = (False, "", "")  # (ignored, reason, scope)
    hidden: frozenset = frozenset()  # checks hidden for now (GUI session only; never in the rules file)

    def priority(self, check: str) -> tuple[str, str]:
        return self.checks.get(check, ("low", "default"))

    def tol(self, name: str) -> float:
        return self.tolerances[name][0]

    def eq(self, name: str):
        return self.equivalent[name][0]

    def summarize(self, name: str) -> bool:
        return bool(self.summary[name][0])

    def group_mode(self, name: str) -> str:
        return self.groups[name][0]

    def lines(self) -> list[str]:
        """Readable listing, one setting per line with the scope that set it."""
        out = [f"preset: {self.preset}"]
        if self.ignored[0]:
            out.append(f"ignored: yes ({self.ignored[1] or 'no reason given'}) [{self.ignored[2]}]")
        out.append("checks:")
        out += [f"  {cid:28} {lvl:8} [{src}]" for cid, (lvl, src) in self.checks.items()]
        for title, values in (("tolerances", self.tolerances), ("equivalent", self.equivalent),
                              ("summary", self.summary), ("groups", self.groups)):
            out.append(f"{title}:")
            out += [f"  {k:34} {_toml_value(v):14} [{src}]" for k, (v, src) in values.items()]
        out.append("require:")
        out += [f"  {r.describe()} [{src}]" for r, src in self.require] or ["  (none)"]
        return out


def _preset_values(preset: str) -> tuple[dict, dict, dict, dict, dict]:
    pick = (lambda s: s.standard) if preset == "standard" else (lambda s: s.strict)
    checks = {c.id: (c.standard if preset == "standard" else c.strict) for c in _CHECK_LIST}
    return (checks, {s.name: pick(s) for s in _TOLERANCE_LIST}, {s.name: pick(s) for s in _EQUIVALENCE_LIST},
            {s.name: pick(s) for s in _SUMMARY_LIST}, {s.name: pick(s) for s in _GROUP_LIST})


def _show_key(name: str) -> str:
    name = re.sub(r"\s*[\[{](tvdb|tmdb|imdb)[-=][^\]}]*[\]}]", "", name, flags=re.IGNORECASE)
    return name.strip().casefold()


def _norm_path(path: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.expanduser(str(path))))  # normcase: Windows only


def _within(path: str, prefix: str) -> bool:
    path, prefix = _norm_path(path), _norm_path(prefix)
    if not os.path.splitdrive(prefix)[0]:
        # A library written without a drive letter (/media/anime, as on the Linux server whose
        # catalog this is) matches that folder on any drive on Windows.
        path = os.path.splitdrive(path)[1]
    return path == prefix or path.startswith(prefix.rstrip(os.sep) + os.sep)


@dataclass
class RuleSet:
    preset: str = "strict"
    global_: Layer = field(default_factory=Layer)
    libraries: dict[str, Layer] = field(default_factory=dict)  # folder prefix -> layer
    shows: dict[str, Layer] = field(default_factory=dict)  # show folder name -> layer
    source: str | None = None  # file the rules came from
    # Checks hidden for now, per scope (global, library:PATH, show:NAME). Only the GUI sets these;
    # they are never written to the rules file and do not change any priority.
    hidden: dict[str, set[str]] = field(default_factory=dict)

    def hidden_for(self, path: str | None, show: str | None) -> frozenset:
        out: set[str] = set()
        for scope, checks in self.hidden.items():
            kind, _, name = scope.partition(":")
            if (scope == "global" or (kind == "library" and path and _within(path, name))
                    or (kind == "show" and show and (name == show or _show_key(name) == _show_key(show)))):
                out |= checks
        return frozenset(out)

    def with_hidden(self, hidden: dict[str, set[str]]) -> "RuleSet":
        """A copy with these checks hidden for now (replacing any hidden before)."""
        out = copy.copy(self)
        out.hidden = {scope: set(checks) for scope, checks in hidden.items() if checks}
        return out

    def scopes(self, path: str | None, show: str | None) -> list[tuple[str, Layer]]:
        """The layers that apply, weakest first: global, longest matching library, show."""
        out = [("global", self.global_)]
        if path:
            matches = [p for p in self.libraries if _within(path, p)]
            if matches:
                best = max(matches, key=lambda p: len(_norm_path(p)))
                out.append((f"library:{best}", self.libraries[best]))
        if show:
            key = _show_key(show)
            for name, layer in self.shows.items():
                if name == show or _show_key(name) == key:
                    out.append((f"show:{name}", layer))
                    break
        return out

    def effective(self, path: str | None = None, show: str | None = None) -> EffectiveRules:
        """Rules for a file or folder (``path``, used for the library match) in ``show``."""
        checks, tols, eqs, sums, grps = _preset_values(self.preset)
        src = f"preset:{self.preset}"
        e_checks = {k: (v, src) for k, v in checks.items()}
        e_tols = {k: (v, src) for k, v in tols.items()}
        e_eqs = {k: (v, src) for k, v in eqs.items()}
        e_sums = {k: (v, src) for k, v in sums.items()}
        e_grps = {k: (v, src) for k, v in grps.items()}
        reqs: dict[str, tuple[Requirement, str]] = {}
        ignored = (False, "", "")
        for scope, layer in self.scopes(path, show):
            # Family keys first, so a specific check in the same scope wins.
            for key in sorted(layer.checks, key=lambda k: k in CHECKS):
                for cid in FAMILIES.get(key, [key]) if key not in CHECKS else [key]:
                    e_checks[cid] = (layer.checks[key], scope)
            for target, values in ((e_tols, layer.tolerances), (e_eqs, layer.equivalent),
                                   (e_sums, layer.summary), (e_grps, layer.groups)):
                for k, v in values.items():
                    target[k] = (v, scope)
            for req in layer.require:
                reqs[f"{req.track}={req.language} when {req.when}"] = (req, scope)
            if layer.ignore is not None:
                ignored = (layer.ignore, layer.reason, scope)
        require = [(r, s) for r, s in reqs.values() if r.priority != "off"]
        return EffectiveRules(self.preset, e_checks, e_tols, e_eqs, e_sums, e_grps, require, ignored,
                              self.hidden_for(path, show))

    def layer(self, scope: str, create: bool = True) -> Layer | None:
        if scope == "global":
            return self.global_
        kind, _, name = scope.partition(":")
        table = {"library": self.libraries, "show": self.shows}.get(kind)
        if table is None or not name:
            raise RulesError(f"unknown scope {scope!r}; use global, library:PATH or show:NAME")
        if name not in table and create:
            table[name] = Layer()
        return table.get(name)

    def with_override(self, scope: str, check: str, priority: str) -> "RuleSet":
        """A copy with one check's priority set for a scope (global, library:PATH, show:NAME)."""
        if check not in CHECKS and check not in FAMILIES:
            raise RulesError(f"unknown check {check!r}")
        if priority not in LEVELS:
            raise RulesError(f"unknown priority {priority!r}; use one of {', '.join(LEVELS)}")
        out = copy.deepcopy(self)
        out.layer(scope).checks[check] = priority
        return out

    def with_ignored(self, show: str, ignored: bool = True, reason: str = "") -> "RuleSet":
        out = copy.deepcopy(self)
        layer = out.layer(f"show:{show}")
        layer.ignore, layer.reason = (True, reason) if ignored else (None, "")
        return out


def preset_rules(preset: str = "strict") -> RuleSet:
    if preset not in PRESETS:
        raise RulesError(f"unknown preset {preset!r}; use strict or standard")
    return RuleSet(preset=preset)


STRICT = RuleSet()


# --------------------------------------------------------------------------- rules file


def default_rules_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return Path(base) / "continuity-ledger" / "rules.toml"


_KNOWN_CODES = set(_ALIASES.values()) | set(LANGUAGE_NAMES.values()) | {"und", "mul", "zxx", "enm"}


def _language(value: object, err) -> str:
    text = str(value).strip()
    code = normalize_language(text)
    if not re.fullmatch(r"[a-z]{3}", code) and code not in _KNOWN_CODES:
        err(f"unknown language {text!r}; use an ISO 639 code such as eng or jpn")
    return code


def _header_path(line: str) -> list[str] | None:
    match = re.match(r"\s*\[\[?\s*(.+?)\s*\]\]?\s*(#.*)?$", line)
    return _split_dotted(match.group(1)) if match else None


def _split_dotted(text: str) -> list[str]:
    parts, buf, quote = [], "", None
    for ch in text:
        if quote:
            if ch == quote:
                quote = None
            else:
                buf += ch
        elif ch in "\"'":
            quote = ch
        elif ch == ".":
            parts.append(buf.strip())
            buf = ""
        else:
            buf += ch
    parts.append(buf.strip())
    return parts


def _locate(text: str, path: list[str]) -> int | None:
    """Line number of a key (given as its full table path) in TOML text, best effort."""
    header: list[str] = []
    best = None
    for no, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("#"):
            continue
        found = _header_path(line)
        if found is not None and not re.match(r"\s*[\w\"'.\- ]+\s*=", line):
            header = found
            if header == path:
                return no
            continue
        match = re.match(r"\s*((?:\"[^\"]*\"|'[^']*'|[\w\-]+)(?:\s*\.\s*(?:\"[^\"]*\"|'[^']*'|[\w\-]+))*)\s*=",
                         line)
        if not match:
            continue
        full = header + _split_dotted(match.group(1))
        if full == path:
            return no
        if full == path[: len(full)] and best is None:
            # An inline table such as  "Show" = { ignore = true }: look for the key on this line.
            if len(path) > len(full) and re.search(rf"\b{re.escape(path[-1])}\s*=", line[match.end():]):
                return no
            best = no
    return best


class _Parser:
    def __init__(self, text: str, path: str | None):
        self.text, self.path = text, path

    def error(self, message: str, keys: list[str]):
        raise RulesError(message, self.path, _locate(self.text, keys), ".".join(keys))

    def layer(self, data: dict, prefix: list[str], top: bool = False) -> Layer:
        layer = Layer()
        allowed = SECTIONS | ({"preset", "libraries", "shows"} if top else set())
        for key in data:
            if key not in allowed:
                self.error(f"unknown setting {key!r}" + (f" in [{'.'.join(prefix)}]" if prefix else ""),
                           prefix + [key])
        for key, value in self._table(data, "checks", prefix).items():
            if key not in CHECKS and key not in FAMILIES:
                self.error(f"unknown check {key!r}", prefix + ["checks", key])
            if value not in LEVELS:
                self.error(f"check {key}: priority must be one of {', '.join(LEVELS)}, not {value!r}",
                           prefix + ["checks", key])
            layer.checks[key] = value
        for key, value in self._table(data, "tolerances", prefix).items():
            if key not in TOLERANCES:
                self.error(f"unknown tolerance {key!r}", prefix + ["tolerances", key])
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                self.error(f"tolerance {key}: must be a number of 0 or more", prefix + ["tolerances", key])
            layer.tolerances[key] = value
        for section, registry, target in (("equivalent", EQUIVALENCES, layer.equivalent),
                                          ("summary", SUMMARIES, layer.summary),
                                          ("groups", GROUP_SETTINGS, layer.groups)):
            for key, value in self._table(data, section, prefix).items():
                setting = registry.get(key)
                if setting is None:
                    self.error(f"unknown {section} setting {key!r}", prefix + [section, key])
                if setting.choices:
                    if value not in setting.choices:
                        self.error(f"{section}.{key}: must be one of {', '.join(setting.choices)}",
                                   prefix + [section, key])
                elif not isinstance(value, bool):
                    self.error(f"{section}.{key}: must be true or false", prefix + [section, key])
                target[key] = value
        require = data.get("require", [])
        if isinstance(require, dict):
            require = [require]
        if not isinstance(require, list):
            self.error("require must be a table or a list of tables", prefix + ["require"])
        for item in require:
            layer.require.append(self.requirement(item, prefix + ["require"]))
        if "ignore" in data:
            if not isinstance(data["ignore"], bool):
                self.error("ignore must be true or false", prefix + ["ignore"])
            layer.ignore = data["ignore"]
        if "reason" in data:
            layer.reason = str(data["reason"])
        return layer

    def _table(self, data: dict, name: str, prefix: list[str]) -> dict:
        value = data.get(name, {})
        if not isinstance(value, dict):
            self.error(f"{name} must be a table", prefix + [name])
        return value

    def requirement(self, item: object, keys: list[str]) -> Requirement:
        if not isinstance(item, dict):
            self.error("each require entry must be a table", keys)
        unknown = set(item) - {"audio", "subtitle", "when", "priority", "untagged"}
        if unknown:
            k = sorted(unknown)[0]
            self.error(f"unknown require setting {k!r}", keys + [k])
        tracks = [t for t in ("audio", "subtitle") if t in item]
        if len(tracks) != 1:
            self.error("a require entry needs exactly one of audio = \"LANG\" or subtitle = \"LANG\"", keys)
        track = tracks[0]
        err = lambda m, k=track: self.error(m, keys + [k])  # noqa: E731
        language = _language(item[track], err)
        when = str(item.get("when", "always")).strip()
        match = re.fullmatch(r"(no-audio|audio):(.+)", when)
        if when != "always" and not match:
            self.error(f"require when: use always, no-audio:LANG or audio:LANG, not {when!r}", keys + ["when"])
        if match:
            when = f"{match.group(1)}:{_language(match.group(2), lambda m: self.error(m, keys + ['when']))}"
        priority = item.get("priority", "high")
        if priority not in LEVELS:
            self.error(f"require priority must be one of {', '.join(LEVELS)}", keys + ["priority"])
        untagged = item.get("untagged")
        if untagged is not None:
            untagged = _language(untagged, lambda m: self.error(m, keys + ["untagged"]))
        elif match:
            untagged = when.split(":", 1)[1]  # untagged audio counts as the condition's language
        elif track == "audio":
            untagged = language  # an untagged track is most likely the required language
        return Requirement(track, language, when, priority, untagged)


def parse_rules(text: str, path: str | None = None) -> RuleSet:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise RulesError(str(exc), path) from exc
    parser = _Parser(text, path)
    preset = data.get("preset", DEFAULT_PRESET)
    if preset not in PRESETS:
        parser.error(f"unknown preset {preset!r}; use strict or standard", ["preset"])
    rules = RuleSet(preset=preset, source=path)
    rules.global_ = parser.layer({k: v for k, v in data.items() if k not in ("libraries", "shows")}, [], top=True)
    for section, target in (("libraries", rules.libraries), ("shows", rules.shows)):
        table = data.get(section, {})
        if not isinstance(table, dict):
            parser.error(f"{section} must be a table", [section])
        for name, body in table.items():
            if section == "libraries" and not os.path.isabs(os.path.expanduser(name)):
                parser.error(f"library {name!r}: use the full folder path, such as \"/media/anime\"",
                             [section, name])
            if not isinstance(body, dict):
                parser.error(f"{section} {name!r}: expected a table of settings", [section, name])
            target[name] = parser.layer(body, [section, name])
    return rules


def load_rules(path: str | Path, preset: str | None = None) -> RuleSet:
    """Read a rules file. ``preset`` (for example from ``--preset``) replaces the file's preset."""
    path = Path(path).expanduser()
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RulesError(f"cannot read {path}: {exc}") from exc
    rules = parse_rules(text, str(path))
    if preset is not None:
        if preset not in PRESETS:
            raise RulesError(f"unknown preset {preset!r}; use strict or standard")
        rules.preset = preset
    return rules


def _toml_key(key: str) -> str:
    return key if re.fullmatch(r"[A-Za-z0-9_\-]+", key) else _toml_string(key)


def _toml_string(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def _toml_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(int(value)) if float(value).is_integer() else str(value)
    return _toml_string(str(value))


def _dump_layer(layer: Layer, prefix: str, out: list[str]) -> None:
    head = []
    if layer.ignore is not None:
        head.append(f"ignore = {_toml_value(layer.ignore)}")
    if layer.reason:
        head.append(f"reason = {_toml_string(layer.reason)}")
    if head:
        if prefix:
            out += ["", f"[{prefix}]"]
        out += head
    for name, values in (("checks", layer.checks), ("tolerances", layer.tolerances),
                         ("equivalent", layer.equivalent), ("summary", layer.summary), ("groups", layer.groups)):
        if values:
            out += ["", f"[{prefix + '.' if prefix else ''}{name}]"]
            out += [f"{_toml_key(k)} = {_toml_value(v)}" for k, v in values.items()]
    for req in layer.require:
        out += ["", f"[[{prefix + '.' if prefix else ''}require]]", f"{req.track} = {_toml_string(req.language)}"]
        if req.when != "always":
            out.append(f"when = {_toml_string(req.when)}")
        out.append(f"priority = {_toml_string(req.priority)}")
        if req.untagged:
            out.append(f"untagged = {_toml_string(req.untagged)}")


def dump_rules(rules: RuleSet) -> str:
    """The rule set as rules.toml text. Comments in an edited file are not kept."""
    out = ["# Continuity Ledger audit rules", f"preset = {_toml_string(rules.preset)}"]
    _dump_layer(rules.global_, "", out)
    for section, table in (("libraries", rules.libraries), ("shows", rules.shows)):
        for name, layer in table.items():
            if not layer.empty:
                _dump_layer(layer, f"{section}.{_toml_key(name)}", out)
    return "\n".join(out) + "\n"


# --------------------------------------------------------------------------- applying rules to a group

_SPECIALS = re.compile(r"^(specials?|season[ ._-]*0+|s0+)$", re.IGNORECASE)


def _extras_names() -> frozenset[str]:
    from continuity_ledger.application.scan import EXTRAS_DIRS
    return frozenset(n.casefold() for n in EXTRAS_DIRS)


def group_kind(group) -> str | None:
    """"specials", "extras" or None for an ordinary group."""
    if group.how == "season" and _SPECIALS.match(group.season.strip()):
        return "specials"
    folder = group.key.replace("\\", "/").rsplit("/", 1)[-1].casefold()
    if group.how in ("season", "folder") and folder in _extras_names():
        return "extras"
    return None


def _main_audio(media, untagged: str | None) -> set[str]:
    out = set()
    for s in media.streams_of("audio"):
        if s.role in ("main",):
            out.add(untagged if s.language == "und" and untagged else s.language)
    return out


def _has_subtitle(media, language: str) -> bool:
    return any(s.language == language and s.role in ("main", "sdh") for s in media.streams_of("subtitle"))


def check_requirements(audit, rules: EffectiveRules) -> None:
    """Add a difference for each file that does not meet a ``[[require]]`` rule."""
    for media in audit.group.files:
        for req, scope in rules.require:
            audio = _main_audio(media, req.untagged)
            if req.when.startswith("no-audio:") and req.when.split(":", 1)[1] in audio:
                continue
            if req.when.startswith("audio:") and req.when.split(":", 1)[1] not in audio:
                continue
            has = req.language in audio if req.track == "audio" else _has_subtitle(media, req.language)
            if has:
                continue
            audit.differences.append(Difference(
                audit.group.key, media.relative_path, REQUIRED_KIND, f"{req.track} {req.language}",
                _required_text(req),
                "missing", rule=f"require:{req.id}", rule_source=scope, priority=req.priority))


def _required_text(req: Requirement) -> str:
    if req.when == "always":
        return "required"
    lang = req.when.split(":", 1)[1]
    return f"required without {lang} audio" if req.when.startswith("no-audio:") else f"required with {lang} audio"


_RANK = {p: i for i, p in enumerate(PRIORITIES)}


def highest(levels) -> str:
    return min(levels, key=lambda p: _RANK.get(p, len(PRIORITIES)))


def apply_rules(audit, rules: EffectiveRules) -> None:
    """Set each difference's check, priority and deciding scope; drop what the rules turn off.

    Works on one audited group, so a GUI can re-apply rules to a single season."""
    audit.rules = rules
    ignored, reason, scope = rules.ignored
    if ignored:
        audit.ignored = f"ignored ({reason})" if reason else "ignored"
        audit.differences = []
        return
    kind = group_kind(audit.group)
    mode = rules.group_mode(kind) if kind else "compare"
    if mode == "ignore":
        audit.ignored = f"{kind} ignored"
        audit.differences = []
        return

    diffs = audit.differences
    if rules.eq("untagged_as_one"):
        # An untagged track standing in for a tagged one: keep only the "untagged audio instead" line.
        swapped: dict[str, set[str]] = {}
        for d in diffs:
            if d.kind in ("missing_track", "missing_in_show") and d.actual.endswith("audio instead"):
                swapped.setdefault(d.file, set()).add("und" if d.actual.startswith("untagged") else "tagged")
        if swapped:
            def is_swap_extra(d: Difference) -> bool:
                if d.kind != "extra_track" or not d.subject.startswith("audio "):
                    return False
                words = d.subject.split(" ")
                if len(words) != 2:
                    return False
                side = "und" if words[1] == "und" else "tagged"
                return side in swapped.get(d.file, ())
            diffs = [d for d in diffs if not is_swap_extra(d)]

    kept: list[Difference] = []
    for d in diffs:
        check = classify(d)
        if mode == "audio" and check not in AUDIO_CHECKS:
            continue
        if not d.priority:
            level, source = rules.priority(check)
            d.rule, d.rule_source, d.priority = check, source, level
        if d.priority == "off":
            continue
        if d.rule in rules.hidden:
            audit.hidden.append(d)
            continue
        kept.append(d)

    if rules.summarize("releases"):
        kept = _summarize_releases(audit, kept, rules)
    audit.differences = kept


def _summarize_releases(audit, diffs: list[Difference], rules: EffectiveRules) -> list[Difference]:
    by_file: dict[str, list[Difference]] = {}
    for d in diffs:
        if d.rule in RELEASE_CHECKS:
            by_file.setdefault(d.file, []).append(d)
    folded = {f for f, ds in by_file.items() if len(ds) >= 2}
    if not folded:
        return diffs
    out: list[Difference] = []
    done: set[str] = set()
    for d in diffs:
        if d.file not in folded or d.rule not in RELEASE_CHECKS:
            out.append(d)
            continue
        if d.file in done:
            continue
        done.add(d.file)
        parts = sorted(by_file[d.file], key=lambda x: x.subject)
        out.append(Difference(
            audit.group.key, d.file, RELEASE_KIND, "release", "the group's usual release",
            "; ".join(f"{p.subject}: {p.actual}" for p in parts),
            rule=RELEASE_KIND, rule_source=rules.summary["releases"][1],
            priority=highest(p.priority for p in parts), parts=tuple(sorted({p.rule for p in parts}))))
    return out


def release_subjects(diff: Difference) -> list[str]:
    """The subjects folded into a "different release" line."""
    if diff.kind != RELEASE_KIND:
        return [diff.subject]
    return [part.split(": ", 1)[0] for part in diff.actual.split("; ")]
