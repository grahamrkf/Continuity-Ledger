"""Optional language profiles: check files against the languages you prefer.

This is a separate, opt-in layer on top of the neutral audit. Without a profile
nothing here runs and the audit is unchanged. With a profile, every file gets a
language status (for example "dual", "jpn only", "eng only") and files that do
not meet the profile get their own issue rows.

A profile names:

- ``primary``: the audio language every file should have (for anime usually the
  original language, for an English library English).
- ``secondary``: optional extra audio languages (for anime usually the dub).
  Files with the primary and a secondary language are "dual"; files with only a
  secondary language lack the primary one, which is reported as high.
- ``default``: optional; the audio language expected to be the default track.
- ``subtitles``: optional subtitle languages each file should have (reported low).
- ``untagged``: optional; treat untagged (``und``) audio as this language.

Profiles come from a TOML file (``profiles.toml``)::

    [profiles.english]
    primary = "eng"
    default = "eng"
    untagged = "eng"

    [profiles.anime]
    primary = "jpn"
    secondary = ["eng"]

    [libraries]                 # folder prefix -> profile
    "/media/cartoons" = "english"
    "/media/anime" = "anime"

    [shows]                     # show folder name -> profile name and/or field overrides
    "Example Donghua (2020)" = { profile = "anime", primary = "chi" }

or from ``--prefer jpn,eng`` on the command line (primary first, then secondaries).
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path

from continuity_ledger.domain.languages import normalize_language, same_language
from continuity_ledger.domain.models import Difference, GroupAudit, MediaFile

UNTAGGED = "und"
FIELDS = ("primary", "secondary", "default", "subtitles", "untagged")


class ProfileError(ValueError):
    pass


@dataclass(frozen=True)
class Profile:
    name: str
    primary: str
    secondary: tuple[str, ...] = ()
    default: str | None = None
    subtitles: tuple[str, ...] = ()
    untagged: str | None = None

    def describe(self) -> str:
        parts = [self.primary] + list(self.secondary)
        text = f"{self.name}: audio {' + '.join(parts)}"
        if self.default:
            text += f", default {self.default}"
        if self.subtitles:
            text += f", subtitles {', '.join(self.subtitles)}"
        return text


def _codes(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    items = value if isinstance(value, (list, tuple)) else str(value).split(",")
    return tuple(normalize_language(x) for x in items if str(x).strip())


def make_profile(name: str, data: dict) -> Profile:
    unknown = set(data) - set(FIELDS) - {"profile"}
    if unknown:
        raise ProfileError(f"profile {name!r}: unknown setting(s) {', '.join(sorted(unknown))}")
    if not data.get("primary"):
        raise ProfileError(f"profile {name!r} needs a primary language")
    return Profile(
        name=name,
        primary=normalize_language(data["primary"]),
        secondary=_codes(data.get("secondary")),
        default=normalize_language(data["default"]) if data.get("default") else None,
        subtitles=_codes(data.get("subtitles")),
        untagged=normalize_language(data["untagged"]) if data.get("untagged") else None,
    )


def profile_from_prefer(text: str, default: str | None = None) -> Profile:
    """``--prefer jpn,eng``: the first language is primary, the rest are secondary.
    ``default`` (``--expect-default``) also checks which language is the default track."""
    codes = _codes(text)
    if not codes:
        raise ProfileError("--prefer needs at least one language, for example --prefer eng")
    return Profile(name="--prefer", primary=codes[0], secondary=codes[1:],
                   default=normalize_language(default) if default else None)


@dataclass
class ProfileSet:
    """Profiles and the rules that pick one for a file."""

    profiles: dict[str, Profile] = field(default_factory=dict)
    libraries: list[tuple[str, str]] = field(default_factory=list)  # (folder prefix, profile name)
    shows: dict[str, dict] = field(default_factory=dict)  # show folder name -> overrides
    forced: Profile | None = None  # --profile NAME or --prefer: applies to every file

    @property
    def empty(self) -> bool:
        return self.forced is None and not self.libraries and not self.shows

    def for_file(self, media: MediaFile, show: str) -> Profile | None:
        profile = self.forced
        if profile is None:
            path = os.path.normpath(media.path)
            best = ""
            for prefix, name in self.libraries:
                norm = os.path.normpath(os.path.expanduser(prefix))
                if (path == norm or path.startswith(norm.rstrip(os.sep) + os.sep)) and len(norm) > len(best):
                    best, profile = norm, self.profiles[name]
        override = self.shows.get(show) or self.shows.get(_without_ids(show))
        if override:
            base = self.profiles[override["profile"]] if override.get("profile") else profile
            fields = {k: v for k, v in override.items() if k != "profile"}
            if base is None:
                profile = make_profile(show, fields)
            else:
                merged = make_profile(base.name, {**_as_dict(base), **fields})
                profile = replace(merged, name=f"{base.name} ({show})" if fields else base.name)
        return profile


def _as_dict(profile: Profile) -> dict:
    return {k: getattr(profile, k) for k in FIELDS if getattr(profile, k)}


def _without_ids(show: str) -> str:
    import re
    return re.sub(r"\s*[\[{](tvdb|tmdb|imdb)[-=][^\]}]*[\]}]", "", show, flags=re.IGNORECASE).strip()


def default_profiles_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return Path(base) / "continuity-ledger" / "profiles.toml"


def load_profiles(path: Path) -> ProfileSet:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ProfileError(f"cannot read {path}: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ProfileError(f"{path}: {exc}") from exc
    profiles = {name: make_profile(name, body) for name, body in (data.get("profiles") or {}).items()}
    result = ProfileSet(profiles=profiles)
    for prefix, name in (data.get("libraries") or {}).items():
        if name not in profiles:
            raise ProfileError(f"{path}: library {prefix!r} uses unknown profile {name!r}")
        result.libraries.append((prefix, name))
    for show, body in (data.get("shows") or {}).items():
        body = {"profile": body} if isinstance(body, str) else dict(body)
        if body.get("profile") and body["profile"] not in profiles:
            raise ProfileError(f"{path}: show {show!r} uses unknown profile {body['profile']!r}")
        result.shows[show] = body
    return result


def _audio_languages(media: MediaFile, profile: Profile) -> list[str]:
    out = []
    for s in media.streams_of("audio"):
        if s.role != "main":
            continue
        lang = profile.untagged if s.language == "und" and profile.untagged else s.language
        if lang not in out:
            out.append(lang)
    return out


def _has(languages: list[str], code: str) -> bool:
    return any(same_language(x, code) for x in languages)


def language_status(media: MediaFile, profile: Profile) -> str:
    langs = _audio_languages(media, profile)
    has_primary = _has(langs, profile.primary)
    present_secondary = [c for c in profile.secondary if _has(langs, c)]
    if has_primary and present_secondary:
        return "dual" if len(present_secondary) == 1 else "multi"
    if has_primary:
        return f"{profile.primary} only" if profile.secondary else "ok"
    if present_secondary:
        return f"{present_secondary[0]} only"
    if UNTAGGED in langs:
        return "untagged"  # probably the primary language without a tag; not shown as a gap
    return f"no {profile.primary}"


def check_preferences(audit: GroupAudit, profiles: ProfileSet) -> None:
    """Add language statuses and preference differences to an audited group."""
    group = audit.group
    for media in group.files:
        profile = profiles.for_file(media, group.show)
        if profile is None:
            continue
        status = language_status(media, profile)
        audit.language_status[media.relative_path] = status
        audit.profiles[media.relative_path] = profile.name

        def add(kind: str, subject: str, expected: str, actual: str) -> None:
            audit.differences.append(Difference(group.key, media.relative_path, kind, subject, expected, actual))

        langs = _audio_languages(media, profile)
        if not _has(langs, profile.primary):
            if status == "untagged":
                actual = "untagged audio"
            elif status.endswith(" only"):
                actual = status
            else:
                actual = "no audio" if not langs else ", ".join(langs)
            add("pref_missing_audio", f"audio {profile.primary}", f"profile {profile.name}", actual)
        if profile.default:
            defaults = [profile.untagged if s.language == "und" and profile.untagged else s.language
                        for s in media.streams_of("audio") if s.default]
            if _has(langs, profile.default) and not _has(defaults, profile.default):
                add("pref_default", "audio default", profile.default, ", ".join(defaults) or "none")
        subs = [s.language for s in media.streams_of("subtitle") if s.role in ("main", "sdh")]
        for code in profile.subtitles:
            if not _has(subs, code):
                add("pref_missing_subtitle", f"subtitle {code}", f"profile {profile.name}", "missing")
