"""External subtitle files stored next to a video.

Recognises the naming used by Jellyfin, Plex and Emby:
``Episode.srt``, ``Episode.en.srt``, ``Episode.eng.forced.srt``,
``Episode.English.sdh.ass``, ``Episode.en.default.srt``.
Text subtitle files are counted (events) by reading them; nothing is written.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from continuity_ledger.domain.languages import LANGUAGE_NAMES, normalize_language
from continuity_ledger.domain.models import Stream

SUBTITLE_EXTENSIONS = {
    ".srt": "srt", ".ass": "ass", ".ssa": "ssa", ".vtt": "vtt", ".sub": "vobsub",
    ".idx": "vobsub", ".sup": "pgs", ".smi": "sami",
}
_FORCED = {"forced", "foreign"}
_SDH = {"sdh", "cc", "hi"}
_COUNT_LIMIT = 5 * 1024 * 1024  # do not read text subtitle files bigger than this


def _count_events(path: Path, codec: str) -> int | None:
    try:
        if path.stat().st_size > _COUNT_LIMIT:
            return None
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    if codec in ("srt", "vtt"):
        return text.count("-->")
    if codec in ("ass", "ssa"):
        return len(re.findall(r"^Dialogue:", text, re.MULTILINE))
    return None


def find_sidecars(video: Path, siblings: list[str]) -> list[Stream]:
    """Subtitle streams for files in ``siblings`` (names in the video's folder) that belong to ``video``."""
    stem = video.stem
    streams: list[Stream] = []
    for name in sorted(siblings):
        if name == video.name or not name.startswith(stem):
            continue
        ext = os.path.splitext(name)[1].casefold()
        codec = SUBTITLE_EXTENSIONS.get(ext)
        if codec is None or (codec == "vobsub" and ext == ".sub" and any(
                s == name[: -len(ext)] + ".idx" for s in siblings)):
            continue  # unknown type, or the .sub half of an .idx/.sub pair
        middle = name[len(stem): -len(ext)]
        if middle and not middle.startswith("."):
            continue  # "Episode 10.srt" must not attach to "Episode 1.mkv"
        tokens = [t for t in middle.split(".") if t]
        language, forced, sdh, default, extra = "und", False, False, False, []
        for token in tokens:
            low = token.casefold()
            if low in _FORCED:
                forced = True
            elif low in _SDH:
                sdh = True
            elif low == "default":
                default = True
            elif low in LANGUAGE_NAMES:
                language = LANGUAGE_NAMES[low]
            elif len(low) in (2, 3) and low.isalpha() and language == "und":
                language = normalize_language(low)
            elif "-" in low and len(low.split("-")[0]) == 2:
                language = normalize_language(low)
            else:
                extra.append(token)
        stream = Stream(
            index=1000 + len(streams), type="subtitle", codec=codec, language=language,
            raw_language=language if language != "und" else None,
            title=" ".join(extra) or None, default=default, forced=forced, hearing_impaired=sdh,
            external=True, external_path=str(video.parent / name),
        )
        stream.frames = _count_events(video.parent / name, codec)
        stream.role = "forced" if forced else ("sdh" if sdh else "main")
        if stream.title and re.search(r"\b(signs?|songs?)\b", stream.title, re.IGNORECASE):
            stream.role = "signs"
            stream.role_source = "title"
        streams.append(stream)
    return streams
