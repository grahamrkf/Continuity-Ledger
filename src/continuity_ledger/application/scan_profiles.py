"""Scan profiles: named sets of folders and scan settings, shared by the CLI and the GUI.

Profiles live in a TOML file (default ``~/.config/continuity-ledger/scans.toml``)::

    [profiles.anime]
    folders = ["/media/anime"]
    catalog = "~/ledger/library.sqlite"
    exclude_dirs = ["@eaDir"]
    include_extras = false
    external_subs = true
    min_size_mb = 0
    workers = 4

``continuity-ledger scan --profile anime`` runs one; the GUI lists, edits and runs them.
A scan only reads the media; it updates the catalog named by the profile.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Callable

from continuity_ledger.application.scan import DEFAULT_EXTENSIONS, ScanOptions, scan
from continuity_ledger.infrastructure.cache import NullCache, ProbeCache
from continuity_ledger.infrastructure.catalog import Catalog, ChainCache
from continuity_ledger.infrastructure.catalog import now as catalog_now


class ScanProfileError(ValueError):
    pass


@dataclass
class ScanProfile:
    name: str
    folders: list[str] = field(default_factory=list)
    catalog: str = ""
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


_TYPES = {f.name: f.type for f in fields(ScanProfile)}


def default_scan_profiles_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return Path(base) / "continuity-ledger" / "scans.toml"


def parse_scan_profiles(text: str, source: str = "scans.toml") -> dict[str, ScanProfile]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ScanProfileError(f"{source}: {exc}") from None
    unknown = set(data) - {"profiles"}
    if unknown:
        raise ScanProfileError(f"{source}: unknown section {sorted(unknown)[0]!r} (expected [profiles.NAME])")
    out = {}
    for name, values in (data.get("profiles") or {}).items():
        if not isinstance(values, dict):
            raise ScanProfileError(f"{source}: profiles.{name} must be a table")
        profile = ScanProfile(name)
        for key, value in values.items():
            if key not in _TYPES or key == "name":
                raise ScanProfileError(f"{source}: profiles.{name}: unknown key {key!r}")
            expected = type(getattr(profile, key))
            if expected is float and isinstance(value, int) and not isinstance(value, bool):
                value = float(value)
            if not isinstance(value, expected) or (expected is int and isinstance(value, bool)):
                raise ScanProfileError(f"{source}: profiles.{name}.{key} should be {expected.__name__}")
            if expected is list and not all(isinstance(v, str) for v in value):
                raise ScanProfileError(f"{source}: profiles.{name}.{key} should be a list of strings")
            setattr(profile, key, value)
        if not profile.folders:
            raise ScanProfileError(f"{source}: profiles.{name} has no folders")
        out[name] = profile
    return out


def load_scan_profiles(path: str | Path | None = None) -> dict[str, ScanProfile]:
    """Profiles from ``path`` (default file when None). A missing default file means no profiles."""
    target = Path(path) if path else default_scan_profiles_path()
    if not target.exists():
        if path:
            raise ScanProfileError(f"scan profiles file {target} does not exist")
        return {}
    return parse_scan_profiles(target.read_text(encoding="utf-8"), str(target))


def _toml(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml(v) for v in value) + "]"
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _key(name: str) -> str:
    return name if name.replace("-", "").replace("_", "").isalnum() else _toml(name)


def dump_scan_profiles(profiles: dict[str, ScanProfile]) -> str:
    lines = ["# Continuity Ledger scan profiles. Used by the GUI and by `continuity-ledger scan --profile NAME`.", ""]
    default = ScanProfile("")
    for name, profile in profiles.items():
        lines.append(f"[profiles.{_key(name)}]")
        for f in fields(ScanProfile):
            if f.name == "name":
                continue
            value = getattr(profile, f.name)
            if f.name in ("folders", "catalog") or value != getattr(default, f.name):
                lines.append(f"{f.name} = {_toml(value)}")
        lines.append("")
    return "\n".join(lines)


def save_scan_profiles(profiles: dict[str, ScanProfile], path: str | Path | None = None) -> Path:
    target = Path(path) if path else default_scan_profiles_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    text = dump_scan_profiles(profiles)
    parse_scan_profiles(text, str(target))  # never write a file we could not read back
    tmp = target.with_suffix(".toml.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, target)
    return target


@dataclass
class FolderScan:
    folder: str
    counts: dict  # added, changed, missing, unchanged, unreadable, ...
    probed: int
    cached: int
    cancelled: bool
    skipped_extras: list[str]


def run_profile(
    profile: ScanProfile,
    folders: list[str] | None = None,
    catalog_path: str | Path | None = None,
    progress: Callable[[str, int, int, str], None] | None = None,
    listing: Callable[[str, int, int], None] | None = None,
    cancel: Callable[[], bool] | None = None,
    cache_path: str | Path | None = None,
    limit: int | None = None,
) -> list[FolderScan]:
    """Scan the profile's folders (or ``folders``, for example one show) into its catalog.

    ``progress(folder, done, total, file)`` reports each file. A cancelled or limited scan keeps
    what it recorded and never marks files as missing."""
    target = catalog_path or profile.catalog
    if not target:
        raise ScanProfileError(f"profile {profile.name!r} has no catalog")
    options = profile.options(limit)
    results = []
    for folder in folders or profile.folders:
        root = Path(folder).expanduser()
        if not root.exists():
            raise ScanProfileError(f"{root} does not exist or is not reachable here")
        cache = ProbeCache(cache_path) if profile.use_cache else NullCache()
        catalog = Catalog(Path(target).expanduser())
        try:
            _, _, scope = catalog.open_library(root if root.is_dir() else root.parent)
            chain = ChainCache(catalog, cache)
            started = catalog_now()
            catalog.begin_scan()
            result = scan(
                root, options, chain,
                (lambda done, total, name, f=str(root): progress(f, done, total, name)) if progress else None,
                on_file=catalog.record_file, keep_files=False,
                listing=(lambda dirs, files, f=str(root): listing(f, dirs, files)) if listing else None,
                cancel=cancel,
            )
            counts = catalog.finish_scan(scope, started, mark_missing=not (limit or result.cancelled))
        finally:
            cache.close()
            catalog.close()
        results.append(FolderScan(str(root), counts, result.probed, result.cached, result.cancelled,
                                  result.skipped_extras))
        if result.cancelled:
            break
    return results
