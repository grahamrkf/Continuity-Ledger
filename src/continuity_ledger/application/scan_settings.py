"""Scan settings stored per library in the catalog, so a re-scan needs only the catalog.

The first scan of a library stores the settings it used (folders skipped, extras, subtitle
files next to videos, minimum size, file types, parallel reads, probe cache). Later scans of
that library, or of any folder inside it, use them; an option given for a scan updates them.
The CLI (``scan --catalog PATH``) and the GUI share this module.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Callable

from continuity_ledger.application.scan import DEFAULT_EXTENSIONS, ScanOptions, ScanResult, scan
from continuity_ledger.infrastructure.cache import NullCache, ProbeCache
from continuity_ledger.infrastructure.catalog import Catalog, ChainCache
from continuity_ledger.infrastructure.catalog import now as catalog_now


class ScanSettingsError(ValueError):
    pass


@dataclass
class ScanSettings:
    exclude_dirs: list[str] = field(default_factory=list)
    extensions: list[str] = field(default_factory=lambda: sorted(e.lstrip(".") for e in DEFAULT_EXTENSIONS))
    include_extras: bool = False
    external_subs: bool = True
    min_size_mb: float = 0
    workers: int = 4
    use_cache: bool = True

    def options(self, limit: int | None = None) -> ScanOptions:
        return ScanOptions(
            extensions=frozenset("." + e.strip().lstrip(".").casefold() for e in self.extensions if e.strip()),
            exclude_dirs=frozenset(self.exclude_dirs),
            skip_extras=not self.include_extras,
            min_size_mb=self.min_size_mb,
            workers=max(1, self.workers),
            limit=limit,
            sidecars=self.external_subs,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "ScanSettings":
        """Settings from stored data; unknown keys (from a newer version) are ignored."""
        out = cls()
        for f in fields(cls):
            if data and f.name in data:
                setattr(out, f.name, data[f.name])
        return out

    def updated(self, changes: dict[str, Any]) -> "ScanSettings":
        names = {f.name for f in fields(self)}
        bad = set(changes) - names
        if bad:
            raise ScanSettingsError(f"unknown scan setting {sorted(bad)[0]!r}")
        return ScanSettings(**{**self.to_dict(), **{k: v for k, v in changes.items() if v is not None}})


@dataclass
class FolderScan:
    folder: str
    library: str  # library root
    settings: ScanSettings
    counts: dict  # added, changed, missing, unchanged, unreadable, seen
    result: ScanResult


def settings_for(catalog: Catalog, library_id: int, changes: dict[str, Any] | None = None) -> ScanSettings:
    """A library's stored settings with ``changes`` applied; stored when new or changed."""
    stored = catalog.scan_settings(library_id)
    settings = ScanSettings.from_dict(stored).updated(changes or {})
    if stored is None or settings.to_dict() != ScanSettings.from_dict(stored).to_dict():
        catalog.set_scan_settings(library_id, settings.to_dict())
    return settings


def library_targets(catalog_path: str | Path, names: list[str] | None = None) -> list[str]:
    """Roots of the catalog's libraries, all or those matching ``names`` (library name or root)."""
    catalog = Catalog(catalog_path, create=False)
    try:
        rows = catalog.libraries()
    finally:
        catalog.close()
    if not rows:
        raise ScanSettingsError("the catalog has no libraries yet; scan a folder into it first")
    if not names:
        return [r["root"] for r in rows]
    out = []
    for name in names:
        match = [r["root"] for r in rows if name in (r["name"], r["root"], r["root"].rstrip("/"))]
        if not match:
            raise ScanSettingsError(f"no library {name!r} in the catalog (libraries: "
                                    + ", ".join(r["name"] for r in rows) + ")")
        out += [m for m in match if m not in out]
    return out


def scan_into_catalog(
    catalog_path: str | Path,
    folder: str | Path,
    changes: dict[str, Any] | None = None,
    progress: Callable[[int, int, str], None] | None = None,
    listing: Callable[[int, int], None] | None = None,
    cancel: Callable[[], bool] | None = None,
    cache_path: str | Path | None = None,
    no_cache: bool = False,
    limit: int | None = None,
    keep_files: bool = False,
) -> FolderScan:
    """Scan ``folder`` (a library, or a show or season inside one) into the catalog with the
    library's stored settings plus ``changes``. A new folder becomes a new library.
    A cancelled or limited scan keeps what it recorded and marks nothing missing."""
    root = Path(folder).expanduser()
    if not root.exists():
        raise ScanSettingsError(f"{root} does not exist or is not reachable on this computer")
    catalog = Catalog(Path(catalog_path).expanduser())
    cache = None
    try:
        lib_id, lib_root, scope = catalog.open_library(root if root.is_dir() else root.parent)
        settings = settings_for(catalog, lib_id, changes)
        cache = NullCache() if (no_cache or not settings.use_cache) else ProbeCache(cache_path)
        started = catalog_now()
        catalog.begin_scan()
        result = scan(root, settings.options(limit), ChainCache(catalog, cache), progress,
                      on_file=catalog.record_file, keep_files=keep_files, listing=listing, cancel=cancel)
        counts = catalog.finish_scan(scope, started, mark_missing=not (limit or result.cancelled))
    finally:
        if cache is not None:
            cache.close()
        catalog.close()
    return FolderScan(str(root), lib_root, settings, counts, result)
