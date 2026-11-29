"""Domain objects. Plain dataclasses with no I/O and no GUI types."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Stream:
    """One stream (track) inside a media file, normalized from probe output."""

    index: int  # stream index in the container
    type: str  # "video", "audio", "subtitle", or other ffprobe codec_type
    codec: str | None = None
    language: str = "und"  # normalized; "und" when missing or undetermined
    raw_language: str | None = None
    title: str | None = None
    channels: int | None = None
    channel_layout: str | None = None
    width: int | None = None
    height: int | None = None
    bit_depth: int | None = None
    hdr: str | None = None
    default: bool = False
    forced: bool = False
    commentary: bool = False
    hearing_impaired: bool = False
    visual_impaired: bool = False
    role: str = "main"  # derived: main, commentary, descriptive, forced, sdh, signs
    role_source: str = "flags"  # flags, title, or size (signs guessed from a much smaller event count)
    language_source: str = "tag"  # tag, or title when an untagged track's title names a language
    frames: int | None = None  # subtitle events / packets, from muxer statistics tags when present
    external: bool = False  # a separate file next to the video (e.g. "Episode.en.srt")
    external_path: str | None = None

    @property
    def flags(self) -> str:
        """Short, accessible flag text, e.g. 'D F' (default, forced)."""
        parts = []
        if self.default:
            parts.append("D")
        if self.forced:
            parts.append("F")
        if self.commentary:
            parts.append("C")
        if self.hearing_impaired:
            parts.append("HI")
        if self.visual_impaired:
            parts.append("VI")
        if self.external:
            parts.append("EXT")
        return " ".join(parts)


@dataclass
class MediaFile:
    path: str  # absolute path as scanned
    relative_path: str  # relative to the scan root
    size: int
    mtime: float
    container: str | None = None
    duration: float | None = None
    bitrate: int | None = None
    streams: list[Stream] = field(default_factory=list)
    probe_error: str | None = None

    @property
    def name(self) -> str:
        return self.relative_path.replace("\\", "/").rsplit("/", 1)[-1]

    def streams_of(self, kind: str) -> list[Stream]:
        return [s for s in self.streams if s.type == kind]

    @property
    def video(self) -> Stream | None:
        videos = [s for s in self.streams_of("video") if s.codec not in IMAGE_CODECS]
        return videos[0] if videos else None


# Cover art is reported by ffprobe as a video stream; ignore it for video properties.
IMAGE_CODECS = {"mjpeg", "png", "bmp", "gif", "webp"}


@dataclass
class MediaGroup:
    """Files audited together: a season, a folder, or a whole scan root."""

    key: str  # stable identifier, e.g. "Example Show (2020)/Season 01"
    show: str
    season: str
    how: str  # "season", "folder", "root", "manual"
    files: list[MediaFile] = field(default_factory=list)
    library: str = ""  # the scanned folder (or catalog library root) the group comes from
    folders: list[str] = field(default_factory=list)  # group keys merged into this one (a split season)


@dataclass
class TrackGroup:
    """Streams believed to serve the same purpose across the files of one group."""

    id: str  # e.g. "audio:jpn:main:1"
    type: str
    language: str
    role: str
    ordinal: int  # 1 for the first track with this language and role in a file, 2 for the second...
    position: float = 0.0  # typical position, used for display order

    @property
    def label(self) -> str:
        role = self.role.replace("main+ext", "ext").replace("+ext", " ext")
        role = "" if role == "main" else f" {role}"
        ordinal = "" if self.ordinal == 1 else f" #{self.ordinal}"
        return f"{self.language}{role}{ordinal}"


@dataclass
class Difference:
    """One fact about how a file differs from its group's baseline."""

    group: str
    file: str  # relative path
    kind: str  # missing_track, extra_track, default_differs, order_differs, ...
    subject: str  # what differs, e.g. "audio eng" or "video resolution"
    baseline: str
    actual: str
    # Set by the audit rules: the check this belongs to, the scope that set its priority
    # (preset:standard, global, library:/path, show:Name), and the priority.
    rule: str = ""
    rule_source: str = ""
    priority: str = ""
    parts: tuple = ()  # for a "different release" line: the checks folded into it


@dataclass
class GroupAudit:
    group: MediaGroup
    track_groups: dict[str, list[TrackGroup]]  # by type, in display order
    assignments: dict[str, dict[str, Stream]]  # file relative_path -> track group id -> stream
    layouts: dict[str, int]  # layout text -> file count
    baseline_source: str  # "majority", "reference", "none", "single"
    baseline_layout: str | None
    differences: list[Difference] = field(default_factory=list)
    # Only with a language profile: file -> status ("dual", "jpn only", ...) and profile name.
    language_status: dict[str, str] = field(default_factory=dict)
    profiles: dict[str, str] = field(default_factory=dict)
    rules: Any = None  # the EffectiveRules applied to this group
    ignored: str = ""  # why nothing is reported for this group (a show marked bad, Specials ignored)
    hidden: list[Difference] = field(default_factory=list)  # findings of checks hidden for now (GUI only)

    def differences_for(self, relative_path: str) -> list[Difference]:
        return [d for d in self.differences if d.file == relative_path]


@dataclass
class AuditResult:
    root: str
    groups: list[GroupAudit]
    unreadable: list[MediaFile] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)
