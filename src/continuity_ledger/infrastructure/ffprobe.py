"""FFprobe adapter: run ffprobe and normalize its JSON into domain objects."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from continuity_ledger.domain.languages import language_from_title, normalize_language
from continuity_ledger.domain.models import MediaFile, Stream

FFPROBE_ARGS = ["-v", "error", "-show_format", "-show_streams", "-of", "json"]
HDR_TRANSFERS = {"smpte2084": "HDR10/PQ", "arib-std-b67": "HLG"}


class ProbeError(Exception):
    pass


def bundled_tool_dirs() -> list[Path]:
    """Folders a packaged build (AppImage, Windows zip) ships its own tools in, searched before PATH."""
    if not getattr(sys, "frozen", False):
        return []
    exe_dir = Path(sys.executable).resolve().parent
    dirs = [exe_dir / "tools", exe_dir]
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        dirs.insert(0, Path(bundle) / "tools")
    return dirs


def ffprobe_path() -> str | None:
    """ffprobe to use: $CONTINUITY_LEDGER_FFPROBE, then the one a packaged build includes, then PATH."""
    override = os.environ.get("CONTINUITY_LEDGER_FFPROBE")
    if override:
        return override if os.path.isfile(override) else shutil.which(override)
    name = "ffprobe.exe" if os.name == "nt" else "ffprobe"
    for folder in bundled_tool_dirs():
        candidate = folder / name
        if candidate.is_file():
            return str(candidate)
    return shutil.which("ffprobe")


def ffprobe_version() -> str | None:
    exe = ffprobe_path()
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "-version"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    first = out.splitlines()[0] if out else ""
    match = re.search(r"version (\S+)", first)
    return match.group(1) if match else first or None


def run_ffprobe(path: str, timeout: float = 120) -> dict[str, Any]:
    """Return ffprobe's JSON for one file. Arguments are passed as a list, never through a shell."""
    exe = ffprobe_path()
    if not exe:
        raise ProbeError("ffprobe was not found on PATH")
    try:
        result = subprocess.run(
            [exe, *FFPROBE_ARGS, path], capture_output=True, text=True, timeout=timeout
        )
    except subprocess.TimeoutExpired as exc:
        raise ProbeError(f"ffprobe timed out after {timeout:.0f}s") from exc
    except OSError as exc:
        raise ProbeError(str(exc)) from exc
    if result.returncode != 0:
        lines = (result.stderr or "").strip().splitlines()
        raise ProbeError(lines[-1] if lines else f"ffprobe exited with code {result.returncode}")
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ProbeError(f"ffprobe returned invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ProbeError("ffprobe returned an unexpected structure")
    return data


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _tag(tags: dict[str, Any], *names: str) -> str | None:
    lowered = {str(k).lower(): v for k, v in tags.items()}
    for name in names:
        value = lowered.get(name.lower())
        if value not in (None, ""):
            return str(value)
    return None


_SIGNS = re.compile(r"\b(signs?|songs?|s&s)\b", re.IGNORECASE)
_SDH = re.compile(r"\b(sdh|cc|hearing[ -]?impaired)\b", re.IGNORECASE)
_COMMENTARY = re.compile(r"\bcommentary\b", re.IGNORECASE)
_DESCRIPTIVE = re.compile(r"\b(audio description|descriptive|described)\b", re.IGNORECASE)
_FORCED = re.compile(r"\bforced\b", re.IGNORECASE)


def _role(stream: Stream) -> str:
    """Purpose of a track, from dispositions first and the title second."""
    title = stream.title or ""
    if stream.commentary or _COMMENTARY.search(title):
        return "commentary"
    if stream.type == "audio":
        if stream.visual_impaired or _DESCRIPTIVE.search(title):
            return "descriptive"
        return "main"
    if stream.type == "subtitle":
        if stream.forced or _FORCED.search(title):
            return "forced"
        if _SIGNS.search(title):
            return "signs"
        if stream.hearing_impaired or _SDH.search(title):
            return "sdh"
    return "main"


def _bit_depth(raw: dict[str, Any]) -> int | None:
    depth = _int(raw.get("bits_per_raw_sample"))
    if depth:
        return depth
    match = re.search(r"(\d+)(le|be)$", str(raw.get("pix_fmt") or ""))
    if match:
        return int(match.group(1))
    if raw.get("pix_fmt"):
        return 8
    return None


def _hdr(raw: dict[str, Any]) -> str | None:
    side = " ".join(str(x.get("side_data_type", "")) for x in raw.get("side_data_list") or [])
    if "DOVI" in side.upper() or "dolby vision" in side.lower():
        return "Dolby Vision"
    transfer = str(raw.get("color_transfer") or "").lower()
    if transfer in HDR_TRANSFERS:
        return HDR_TRANSFERS[transfer]
    return "SDR" if raw.get("codec_type") == "video" else None


def parse_stream(raw: dict[str, Any]) -> Stream:
    tags = raw.get("tags") or {}
    disposition = raw.get("disposition") or {}
    raw_language = _tag(tags, "language")
    stream = Stream(
        index=_int(raw.get("index")) or 0,
        type=str(raw.get("codec_type") or "unknown"),
        codec=raw.get("codec_name"),
        language=normalize_language(raw_language),
        raw_language=raw_language,
        title=_tag(tags, "title"),
        channels=_int(raw.get("channels")),
        channel_layout=raw.get("channel_layout"),
        width=_int(raw.get("width")),
        height=_int(raw.get("height")),
        default=bool(disposition.get("default")),
        forced=bool(disposition.get("forced")),
        commentary=bool(disposition.get("comment")),
        hearing_impaired=bool(disposition.get("hearing_impaired")),
        visual_impaired=bool(disposition.get("visual_impaired")),
    )
    if stream.type == "video":
        stream.bit_depth = _bit_depth(raw)
        stream.hdr = _hdr(raw)
    if stream.language == "und":
        guessed = language_from_title(stream.title)
        if guessed:
            stream.language = guessed
            stream.language_source = "title"
    stream.frames = _frames(tags) or _int(raw.get("nb_frames"))
    stream.role = _role(stream)
    if stream.role != "main" and stream.title and not (stream.commentary or stream.forced or stream.hearing_impaired
                                                       or stream.visual_impaired):
        stream.role_source = "title"
    return stream


def _frames(tags: dict[str, Any]) -> int | None:
    """Event count from MKVToolNix statistics tags (NUMBER_OF_FRAMES, NUMBER_OF_FRAMES-eng, ...)."""
    for key, value in tags.items():
        if str(key).upper().startswith("NUMBER_OF_FRAMES"):
            return _int(value)
    return None


SIGNS_RATIO = 0.35  # a same-language subtitle with under 35% of the events of the largest is signs/songs
SIGNS_MAX_EVENTS = 150  # ... but only if it is also small in absolute terms
SIGNS_EVENTS_PER_MINUTE = 3  # long files (films) may have a few more sign events


def signs_limit(duration: float | None) -> int:
    """Most events a signs/songs track is expected to have for a file of this length."""
    minutes = (duration or 0) / 60
    return max(SIGNS_MAX_EVENTS, int(minutes * SIGNS_EVENTS_PER_MINUTE))


def infer_signs(streams: list[Stream], duration: float | None = None) -> None:
    """Among untitled same-language subtitle tracks, mark a much smaller one as signs/songs.

    Both conditions must hold: under SIGNS_RATIO of the largest track, and no more events
    than a signs track usually has (a full subtitle with fewer lines than a heavily
    formatted one is still a full subtitle)."""
    limit = signs_limit(duration)
    by_language: dict[str, list[Stream]] = {}
    for s in streams:
        if s.type == "subtitle" and s.role == "main":
            by_language.setdefault(s.language, []).append(s)
    for tracks in by_language.values():
        if len(tracks) < 2 or any(t.frames is None for t in tracks):
            continue
        largest = max(t.frames or 0 for t in tracks)
        if largest < 50:
            continue
        for t in tracks:
            if (t.frames or 0) < largest * SIGNS_RATIO and (t.frames or 0) <= limit:
                t.role = "signs"
                t.role_source = "size"


def parse_probe(data: dict[str, Any], media: MediaFile) -> MediaFile:
    """Fill a MediaFile from ffprobe JSON."""
    fmt = data.get("format") or {}
    media.container = fmt.get("format_name")
    media.duration = _float(fmt.get("duration"))
    media.bitrate = _int(fmt.get("bit_rate"))
    media.streams = [parse_stream(s) for s in data.get("streams") or [] if isinstance(s, dict)]
    infer_signs(media.streams, media.duration)
    return media
