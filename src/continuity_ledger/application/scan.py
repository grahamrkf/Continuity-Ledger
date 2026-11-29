"""Discover video files under a root and probe them. Read-only."""

from __future__ import annotations

import os
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from continuity_ledger.domain.models import MediaFile
from continuity_ledger.domain.sorting import natural_key
from continuity_ledger.infrastructure import ffprobe
from continuity_ledger.infrastructure.cache import NullCache, ProbeCache
from continuity_ledger.infrastructure.sidecars import find_sidecars

DEFAULT_EXTENSIONS = frozenset({
    ".mkv", ".mp4", ".m4v", ".avi", ".mov", ".wmv", ".ts", ".m2ts",
    ".mpg", ".mpeg", ".webm", ".flv", ".ogv", ".3gp", ".vob",
})


# Extras folders used by Jellyfin, Plex and Emby. Skipped unless --include-extras is given.
# A folder with one of these names is only treated as extras when it sits next to the
# main content (video files or season folders), as those servers expect. A "Shorts"
# folder directly in a library, for example, is content and is scanned.
EXTRAS_DIRS = frozenset({
    "extras", "featurettes", "trailers", "behind the scenes", "deleted scenes", "interviews",
    "scenes", "shorts", "other", "others", "samples", "sample", "clips", "backdrops", "theme-music",
})


@dataclass
class ScanOptions:
    extensions: frozenset[str] = DEFAULT_EXTENSIONS
    exclude_dirs: frozenset[str] = frozenset()  # folder names always skipped, compared case-insensitively
    skip_extras: bool = True  # skip EXTRAS_DIRS folders that sit next to main content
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
    seen: int = 0  # files scanned, including any not kept in ``files``
    retried: int = 0  # files that failed once and were probed again
    skipped_extras: list[str] = field(default_factory=list)  # extras folders left out, relative to the root
    cancelled: bool = False  # stopped early by ``cancel``; files not reached were not looked at

    @property
    def readable(self) -> list[MediaFile]:
        return [f for f in self.files if f.probe_error is None]

    @property
    def unreadable(self) -> list[MediaFile]:
        return [f for f in self.files if f.probe_error is not None]


SEASON_DIR = re.compile(r"^(season[ ._-]*\d+|s\d{1,3}|specials?)$", re.IGNORECASE)


def discover(root: Path, options: ScanOptions, skipped: list[str] | None = None,
             listing: Callable[[int, int], None] | None = None) -> list[Path]:
    """List candidate files in natural order, skipping hidden folders and extras folders that
    sit next to main content. Skipped extras folders are added to ``skipped``."""
    excluded = {name.casefold() for name in options.exclude_dirs}
    extras = {name.casefold() for name in EXTRAS_DIRS} if options.skip_extras else set()
    extensions = {ext.casefold() for ext in options.extensions}
    min_bytes = options.min_size_mb * 1024 * 1024
    found: list[Path] = []
    if root.is_file():
        return [root]
    folders = 0
    for directory, dirnames, filenames in os.walk(root):
        folders += 1
        if listing:
            listing(folders, len(found))
        beside_content = any(
            os.path.splitext(f)[1].casefold() in extensions for f in filenames
        ) or any(SEASON_DIR.match(d) for d in dirnames)
        keep = []
        for d in dirnames:
            if d.startswith(".") or d.casefold() in excluded:
                continue
            if d.casefold() in extras and beside_content:
                if skipped is not None:
                    skipped.append(os.path.relpath(os.path.join(directory, d), root).replace(os.sep, "/"))
                continue
            keep.append(d)
        dirnames[:] = sorted(keep, key=natural_key)
        for filename in sorted(filenames, key=natural_key):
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
    on_file: Callable[[MediaFile], None] | None = None,
    keep_files: bool = True,
    listing: Callable[[int, int], None] | None = None,
    cancel: Callable[[], bool] | None = None,
) -> ScanResult:
    """Probe every file under ``root``. ``on_file`` is called for each file as soon as it is
    done (for example to store it in a catalog). With ``keep_files=False`` only unreadable
    files are kept in the result, so memory stays flat for very large libraries."""
    options = options or ScanOptions()
    cache = cache or NullCache()
    root_path = Path(root).expanduser().resolve()
    base = root_path.parent if root_path.is_file() else root_path
    result = ScanResult(root=str(root_path))
    paths = discover(root_path, options, result.skipped_extras, listing)
    version = ffprobe.ffprobe_version()
    listings: dict[Path, list[str]] = {}
    if options.sidecars:
        for folder in {p.parent for p in paths}:
            try:
                listings[folder] = os.listdir(folder)
            except OSError:
                listings[folder] = []

    retried: list[str] = []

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
            except ffprobe.ProbeError:
                # Network mounts and busy disks fail now and then; try once more.
                retried.append(str(path))
                try:
                    data = ffprobe.run_ffprobe(str(path))
                except ffprobe.ProbeError as exc:
                    media.probe_error = str(exc)
                    return media, False
            cache.put(str(path), stat.st_size, stat.st_mtime, version, data)
        media = ffprobe.parse_probe(data, media)
        if options.sidecars:
            media.streams.extend(find_sidecars(path, listings.get(path.parent, [])))
            ffprobe.infer_signs(media.streams, media.duration)
        return media, from_cache

    with ThreadPoolExecutor(max_workers=max(1, options.workers)) as pool:
        for done, (media, from_cache) in enumerate(pool.map(probe_one, paths), 1):
            if cancel is not None and cancel():
                result.cancelled = True
                pool.shutdown(wait=True, cancel_futures=True)
                break
            if on_file is not None:
                on_file(media)
            if keep_files or media.probe_error is not None:
                result.files.append(media)
            result.seen += 1
            if from_cache:
                result.cached += 1
            elif media.probe_error is None:
                result.probed += 1
            if progress:
                progress(done, len(paths), media.relative_path)
            if done % 200 == 0:
                cache.commit()
    cache.commit()
    result.retried = len(retried)
    return result
