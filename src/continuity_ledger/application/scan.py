"""Discover video files under a root and probe them. Read-only."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from continuity_ledger.domain.models import MediaFile
from continuity_ledger.infrastructure import ffprobe
from continuity_ledger.infrastructure.cache import NullCache, ProbeCache
from continuity_ledger.infrastructure.sidecars import find_sidecars

DEFAULT_EXTENSIONS = frozenset({
    ".mkv", ".mp4", ".m4v", ".avi", ".mov", ".wmv", ".ts", ".m2ts",
    ".mpg", ".mpeg", ".webm", ".flv", ".ogv", ".3gp", ".vob",
})


# Extras folders used by Jellyfin, Plex and Emby. Skipped unless --include-extras is given.
EXTRAS_DIRS = frozenset({
    "extras", "featurettes", "trailers", "behind the scenes", "deleted scenes", "interviews",
    "scenes", "shorts", "other", "others", "samples", "sample", "clips", "backdrops", "theme-music",
})


@dataclass
class ScanOptions:
    extensions: frozenset[str] = DEFAULT_EXTENSIONS
    exclude_dirs: frozenset[str] = EXTRAS_DIRS  # folder names, compared case-insensitively
    min_size_mb: float = 0
    workers: int = 4
    limit: int | None = None  # stop after this many files (for quick tests)
    sidecars: bool = True  # include external subtitle files next to each video


@dataclass
class ScanResult:
    root: str
    files: list[MediaFile] = field(default_factory=list)
    cached: int = 0
    probed: int = 0

    @property
    def readable(self) -> list[MediaFile]:
        return [f for f in self.files if f.probe_error is None]

    @property
    def unreadable(self) -> list[MediaFile]:
        return [f for f in self.files if f.probe_error is not None]


def discover(root: Path, options: ScanOptions) -> list[Path]:
    """List candidate files, sorted, skipping hidden and excluded folders."""
    excluded = {name.casefold() for name in options.exclude_dirs}
    extensions = {ext.casefold() for ext in options.extensions}
    min_bytes = options.min_size_mb * 1024 * 1024
    found: list[Path] = []
    if root.is_file():
        return [root]
    for directory, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames if not d.startswith(".") and d.casefold() not in excluded
        )
        for filename in sorted(filenames):
            if filename.startswith("."):
                continue
            path = Path(directory) / filename
            if path.suffix.casefold() not in extensions:
                continue
            try:
                if min_bytes and path.stat().st_size < min_bytes:
                    continue
            except OSError:
                continue
            found.append(path)
            if options.limit and len(found) >= options.limit:
                return found
    return found


def scan(
    root: str | os.PathLike[str],
    options: ScanOptions | None = None,
    cache: ProbeCache | NullCache | None = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> ScanResult:
    options = options or ScanOptions()
    cache = cache or NullCache()
    root_path = Path(root).expanduser().resolve()
    base = root_path.parent if root_path.is_file() else root_path
    paths = discover(root_path, options)
    result = ScanResult(root=str(root_path))
    version = ffprobe.ffprobe_version()
    listings: dict[Path, list[str]] = {}
    if options.sidecars:
        for folder in {p.parent for p in paths}:
            try:
                listings[folder] = os.listdir(folder)
            except OSError:
                listings[folder] = []

    def probe_one(path: Path) -> tuple[MediaFile, bool]:
        try:
            stat = path.stat()
        except OSError as exc:
            media = MediaFile(str(path), str(path.relative_to(base)), 0, 0.0, probe_error=str(exc))
            return media, False
        media = MediaFile(str(path), str(path.relative_to(base)), stat.st_size, stat.st_mtime)
        data = cache.get(str(path), stat.st_size, stat.st_mtime)
        from_cache = data is not None
        if data is None:
            try:
                data = ffprobe.run_ffprobe(str(path))
            except ffprobe.ProbeError as exc:
                media.probe_error = str(exc)
                return media, False
            cache.put(str(path), stat.st_size, stat.st_mtime, version, data)
        media = ffprobe.parse_probe(data, media)
        if options.sidecars:
            media.streams.extend(find_sidecars(path, listings.get(path.parent, [])))
            ffprobe.infer_signs(media.streams)
        return media, from_cache

    with ThreadPoolExecutor(max_workers=max(1, options.workers)) as pool:
        for done, (media, from_cache) in enumerate(pool.map(probe_one, paths), 1):
            result.files.append(media)
            if from_cache:
                result.cached += 1
            elif media.probe_error is None:
                result.probed += 1
            if progress:
                progress(done, len(paths), media.relative_path)
            if done % 200 == 0:
                cache.commit()
    cache.commit()
    return result
