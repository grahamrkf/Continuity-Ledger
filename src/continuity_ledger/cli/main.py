"""Command-line interface. Everything here is read-only for media."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

from continuity_ledger import __version__
from continuity_ledger.application.audit import AuditOptions, audit_scan
from continuity_ledger.application.preferences import (
    ProfileError, ProfileSet, default_profiles_path, load_profiles, profile_from_prefer,
)
from continuity_ledger.application.rules import (
    CHECKS, DEFAULT_PRESET, EQUIVALENCES, GROUP_SETTINGS, PRESETS, SUMMARIES, TOLERANCES, RuleSet, RulesError,
    default_rules_path, load_rules, preset_rules,
)
from continuity_ledger.application.scan_settings import (
    ScanSettings, ScanSettingsError, library_targets, scan_into_catalog,
)
from continuity_ledger.application.scan import DEFAULT_EXTENSIONS, ScanResult, scan
from continuity_ledger.domain.models import AuditResult
from continuity_ledger.infrastructure import ffprobe
from continuity_ledger.infrastructure.cache import NullCache, ProbeCache, default_cache_path
from continuity_ledger.infrastructure.catalog import Catalog, CatalogError
from continuity_ledger.reports.text import summary_lines, write_catalog_json, write_csv, write_json
from continuity_ledger.cli.progress import Progress


def _add_scan_args(p: argparse.ArgumentParser, root_optional: bool = False) -> None:
    if root_optional:
        p.add_argument("root", type=Path, nargs="?",
                       help="library root, show, season folder, or a single file "
                            "(optional with --catalog: scan re-scans every library in it, audit --offline audits them)")
    else:
        p.add_argument("root", type=Path, help="library root, show, season folder, or a single file")
    p.add_argument("--catalog", type=Path, metavar="PATH",
                   help="library catalog (SQLite) to update with this scan; created if missing")
    p.add_argument("--exclude-dir", action="append", default=None, metavar="NAME",
                   help="skip folders with this name (repeatable). With --catalog, scan options are stored "
                        "for the library and reused by later scans; an option given here updates them")
    p.add_argument("--extensions", default=None,
                   help=f"comma-separated video extensions (default {','.join(sorted(e.lstrip('.') for e in DEFAULT_EXTENSIONS))})")
    p.add_argument("--include-extras", action=argparse.BooleanOptionalAction, default=None,
                   help="also scan extras folders (Featurettes, Trailers, Extras, Other, ...), skipped by default")
    p.add_argument("--no-external-subs", dest="external_subs", action="store_const", const=False, default=None,
                   help="ignore subtitle files next to the videos (Episode.en.srt, ...)")
    p.add_argument("--external-subs", dest="external_subs", action="store_const", const=True,
                   help="include subtitle files next to the videos again (the default)")
    p.add_argument("--min-size", type=float, default=None, metavar="MB", help="ignore smaller files")
    p.add_argument("--limit", type=int, default=None, metavar="N",
                   help="stop after N files (useful for quick tests)")
    p.add_argument("--workers", type=int, default=None, help="parallel ffprobe processes (default 4)")
    p.add_argument("--cache", type=Path, default=None, metavar="PATH",
                   help=f"probe cache file (default {default_cache_path()})")
    p.add_argument("--no-cache", action="store_true", help="do not read or write the probe cache")
    p.add_argument("-q", "--quiet", action="store_true",
                   help="no progress output (otherwise a live line in a terminal, a line every 30 s in a log)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="continuity-ledger",
        description="Find inconsistencies between related video files. Media is only read, never changed.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_audit = sub.add_parser("audit", help="scan, group by show/season, and report differences")
    _add_scan_args(p_audit, root_optional=True)
    p_audit.add_argument("--offline", action="store_true",
                         help="audit from --catalog only, without reading the media")
    p_audit.add_argument("--xlsx", type=Path, metavar="PATH", help="write an XLSX report")
    p_audit.add_argument("--csv", type=Path, metavar="DIR", help="write CSV reports into this folder")
    p_audit.add_argument("--json", type=Path, metavar="PATH", help="write a JSON report")
    p_audit.add_argument("--grouping", choices=["auto", "folder", "root"], default="auto",
                         help="auto: season folders, then folders with 2+ files (default); "
                              "folder: every parent folder; root: one group")
    p_audit.add_argument("--reference", metavar="TEXT",
                         help="use the file whose name contains TEXT as the baseline of its group")
    p_audit.add_argument("--audio-slots", type=int, default=4, help="audio track groups shown per row")
    p_audit.add_argument("--sub-slots", type=int, default=4, help="subtitle track groups shown per row")
    p_audit.add_argument("--tracks", action=argparse.BooleanOptionalAction, default=None,
                         help="include the XLSX Tracks sheet (one row per track); by default only up to "
                              "5,000 files")
    p_audit.add_argument("--no-codecs", action="store_true", help="do not compare codecs and channels")
    p_audit.add_argument("--no-video", action="store_true", help="do not compare video properties")
    p_audit.add_argument("--prefer", metavar="LANGS",
                         help="check audio languages: the first must be present, the rest are secondary "
                              "(e.g. --prefer eng, or --prefer jpn,eng for dual audio anime)")
    p_audit.add_argument("--expect-default", metavar="LANG",
                         help="with --prefer: also report files where LANG is present but not the default audio")
    p_audit.add_argument("--profile", metavar="NAME",
                         help="use this profile from the profiles file for every file")
    p_audit.add_argument("--profiles", type=Path, metavar="PATH",
                         help=f"language profiles file (default {default_profiles_path()}, used if it exists)")
    p_audit.add_argument("--no-profiles", action="store_true",
                         help="ignore language profiles: neutral audit only")
    p_audit.add_argument("--rules", type=Path, metavar="PATH",
                         help=f"audit rules file (default {default_rules_path()}, used if it exists)")
    p_audit.add_argument("--preset", choices=PRESETS,
                         help=f"rules preset: strict reports every difference (as in 0.1), standard leaves out "
                              f"the usual noise (default: the rules file's preset, else {DEFAULT_PRESET})")
    p_audit.add_argument("--allow-output-in-root", action="store_true",
                         help="allow writing reports inside the scanned folder")

    p_scan = sub.add_parser("scan", help="probe files and fill the cache, without a report")
    _add_scan_args(p_scan, root_optional=True)
    p_scan.add_argument("--library", action="append", metavar="NAME",
                        help="with --catalog and no folder: re-scan only this library (name or root; repeatable)")

    p_export = sub.add_parser("export", help="write a catalog's raw file data as JSON (no grouping or flags)")
    p_export.add_argument("--catalog", type=Path, required=True, metavar="PATH", help="library catalog")
    p_export.add_argument("--json", type=Path, required=True, metavar="PATH", help="output file")
    p_export.add_argument("--jsonl", action="store_true", help="one JSON object per line (for very large libraries)")
    p_export.add_argument("--raw", action="store_true", help="include the raw ffprobe output of each file")
    p_export.add_argument("--changed-since", metavar="TIME",
                          help="only files added, changed or gone missing since TIME (ISO date/time, "
                               "or 'last' for the start of the most recent scan)")
    p_export.add_argument("--include-missing", action="store_true", help="include files marked missing")

    p_rules = sub.add_parser("rules", help="list the audit checks, or show the rules that apply to a folder")
    p_rules.add_argument("--show", type=Path, metavar="FOLDER", nargs="?", const=Path("."),
                         help="print the effective rules for FOLDER (a library, show or season folder)")
    p_rules.add_argument("--rules", type=Path, metavar="PATH",
                         help=f"audit rules file (default {default_rules_path()}, used if it exists)")
    p_rules.add_argument("--preset", choices=PRESETS, help="rules preset")
    p_rules.add_argument("--check", action="store_true", help="only validate the rules file")

    sub.add_parser("tools", help="show the external tools that were found")

    p_gui = sub.add_parser("gui", help="open the desktop GUI (needs Qt for Python, PySide6)",
                           description="Open the desktop GUI. Options after 'gui' are the GUI's own; "
                                       "see 'gui --help'.", add_help=False)
    p_gui.add_argument("gui_args", nargs=argparse.REMAINDER)
    return parser


def _scan_changes(args: argparse.Namespace) -> dict:
    """Scan options given on the command line (None = not given, keep the stored value)."""
    ext = args.extensions
    return {
        "exclude_dirs": args.exclude_dir,
        "extensions": [e.strip().lstrip(".") for e in ext.split(",") if e.strip()] if ext else None,
        "include_extras": args.include_extras,
        "external_subs": args.external_subs,
        "min_size_mb": args.min_size,
        "workers": args.workers,
    }


def _run_scan(args: argparse.Namespace, keep_files: bool = True):
    if not ffprobe.ffprobe_path():
        print("Error: ffprobe was not found. Install FFmpeg (it includes ffprobe).", file=sys.stderr)
        raise SystemExit(2)
    root = args.root.expanduser()
    if not root.exists():
        print(f"Error: {root} does not exist.", file=sys.stderr)
        raise SystemExit(2)
    progress = Progress(args.quiet)
    if args.catalog:
        try:
            done = scan_into_catalog(args.catalog, root, _scan_changes(args), progress.probe, progress.listing,
                                     cache_path=args.cache, no_cache=args.no_cache, limit=args.limit,
                                     keep_files=keep_files)
        except (CatalogError, ScanSettingsError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            raise SystemExit(2)
        result, counts = done.result, done.counts
        if not args.quiet:
            print(f"Catalog {args.catalog}: {counts['added']} added, {counts['changed']} changed, "
                  f"{counts['missing']} now missing, {counts['unchanged']} unchanged.", file=sys.stderr)
    else:
        settings = ScanSettings().updated(_scan_changes(args))
        cache = NullCache() if args.no_cache else ProbeCache(args.cache)
        try:
            result = scan(root, settings.options(args.limit), cache, progress.probe, keep_files=keep_files,
                          listing=progress.listing)
        finally:
            cache.close()
    if not args.quiet:
        print(f"Scanned {result.seen} files ({result.probed} probed, {result.cached} from cache, "
              f"{len(result.unreadable)} unreadable).", file=sys.stderr)
        if result.retried:
            print(f"{result.retried} files needed a second ffprobe attempt.", file=sys.stderr)
        if result.skipped_extras:
            shown = ", ".join(result.skipped_extras[:5]) + (" ..." if len(result.skipped_extras) > 5 else "")
            print(f"Skipped {len(result.skipped_extras)} extras folders ({shown}). "
                  "Use --include-extras to scan them.", file=sys.stderr)
    return result


def _inside(path: Path, root: Path) -> bool:
    try:
        path.expanduser().resolve().relative_to(root.expanduser().resolve())
        return True
    except ValueError:
        return False


def _profiles(args: argparse.Namespace) -> ProfileSet | None:
    """Language profiles for this run, or None for the neutral audit."""
    if args.no_profiles:
        return None
    if args.prefer:
        return ProfileSet(forced=profile_from_prefer(args.prefer, args.expect_default))
    path = args.profiles or default_profiles_path()
    if not path.exists():
        if args.profiles or args.profile:
            raise ProfileError(f"profiles file {path} does not exist")
        return None
    profiles = load_profiles(path)
    if args.profile:
        if args.profile not in profiles.profiles:
            raise ProfileError(f"no profile named {args.profile!r} in {path}")
        profiles.forced = profiles.profiles[args.profile]
    return profiles


def _rules(args: argparse.Namespace) -> RuleSet:
    """Audit rules for this run: --rules, else the default rules file if it exists, else a preset."""
    path = args.rules or default_rules_path()
    if path.exists():
        return load_rules(path, args.preset)
    if args.rules:
        raise RulesError(f"rules file {path} does not exist")
    return preset_rules(args.preset or DEFAULT_PRESET)


def cmd_audit(args: argparse.Namespace) -> int:
    try:
        profiles = _profiles(args)
        rules = _rules(args)
    except (ProfileError, RulesError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    outputs = [p for p in (args.xlsx, args.csv, args.json) if p is not None]
    options = AuditOptions(
        grouping=args.grouping, reference=args.reference,
        compare_codecs=not args.no_codecs, compare_video=not args.no_video, profiles=profiles, rules=rules,
    )
    if args.offline:
        if not args.catalog:
            print("Error: --offline needs --catalog PATH.", file=sys.stderr)
            return 2
        try:
            result = _offline_audit(args, options)
        except CatalogError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        return _write_reports(args, result, outputs)
    if args.root is None:
        print("Error: give the folder to audit (or use --offline with --catalog).", file=sys.stderr)
        return 2
    scan_dir = args.root if args.root.is_dir() else args.root.parent
    if not args.allow_output_in_root:
        for out in outputs:
            if _inside(out, scan_dir):
                print(f"Error: {out} is inside the scanned folder. Reports describe your library and "
                      "should not be written next to the media. Choose another location, or pass "
                      "--allow-output-in-root.", file=sys.stderr)
                return 2
    scanned = _run_scan(args)
    Progress(args.quiet).step(f"Auditing {len(scanned.readable)} files")
    return _write_reports(args, audit_scan(scanned, options), outputs)


def _offline_audit(args: argparse.Namespace, options: AuditOptions) -> AuditResult:
    """Audit libraries (or a part of one) from the catalog, without touching the media."""
    catalog = Catalog(args.catalog, create=False)
    try:
        if args.root is not None:
            found = catalog.find(args.root)
            if found is None:
                raise CatalogError(f"{args.root} is not in the catalog. Libraries: "
                                   + ", ".join(r["root"] for r in catalog.libraries()))
            parts = [found]
        else:
            parts = [(r["id"], r["root"], "") for r in catalog.libraries()]
        if not parts:
            raise CatalogError("the catalog has no libraries yet; run scan --catalog first")
        results = []
        for lib_id, root, scope in parts:
            Progress(args.quiet).step(f"Reading {os.path.join(root, *scope.split('/')) if scope else root}"
                                      " from the catalog and auditing")
            files = catalog.media_files(lib_id, scope)
            if args.limit:
                files = files[: args.limit]
            scan_root = os.path.join(root, *scope.split("/")) if scope else root
            results.append(audit_scan(ScanResult(root=scan_root, files=files), options))
    finally:
        catalog.close()
    if not args.quiet:
        total = sum(len(g.group.files) for r in results for g in r.groups)
        print(f"Read {total} files from catalog {args.catalog} (no media accessed).", file=sys.stderr)
    merged = AuditResult(
        root=results[0].root if len(results) == 1 else str(args.catalog),
        groups=[g for r in results for g in r.groups],
        unreadable=[m for r in results for m in r.unreadable],
        meta={**results[0].meta, "catalog": str(args.catalog), "offline": True,
              "libraries": [r.root for r in results]},
    )
    if len(results) > 1:
        merged.meta["profiles"] = sorted({p for r in results for p in r.meta.get("profiles", [])})
    return merged


def _write_reports(args: argparse.Namespace, result: AuditResult, outputs: list[Path]) -> int:
    result.meta["generated"] = datetime.now().isoformat(timespec="seconds")
    for line in summary_lines(result):
        print(line)
    progress = Progress(args.quiet)
    if args.xlsx:
        try:
            from continuity_ledger.reports.xlsx import write_xlsx
        except ImportError:
            print("Error: the XLSX report needs openpyxl (sudo apt install python3-openpyxl, or use the "
                  "release .pyz, which includes it). CSV and JSON reports work without it.", file=sys.stderr)
            return 2
        progress.step("Writing the XLSX report")
        print(f"XLSX report: {write_xlsx(result, args.xlsx, args.audio_slots, args.sub_slots, args.tracks)}")
    if args.csv:
        progress.step("Writing the CSV reports")
        paths = write_csv(result, args.csv, args.audio_slots, args.sub_slots)
        print(f"CSV reports: {', '.join(str(p) for p in paths)}")
    if args.json:
        progress.step("Writing the JSON report")
        print(f"JSON report: {write_json(result, args.json)}")
    if not outputs:
        print("No report written. Add --xlsx, --csv or --json to save one.")
    return 0


def cmd_scan(args: argparse.Namespace) -> int:
    if args.root is None:
        if not args.catalog:
            print("Error: give the folder to scan, or --catalog PATH to re-scan its libraries.", file=sys.stderr)
            return 2
        try:
            roots = library_targets(args.catalog, args.library)
        except (CatalogError, ScanSettingsError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        for root in roots:
            if not args.quiet:
                print(f"Re-scanning {root}", file=sys.stderr)
            args.root = Path(root)
            result = _run_scan(args, keep_files=False)
            for media in result.unreadable:
                print(f"unreadable: {media.relative_path}: {media.probe_error}")
        return 0
    if args.library:
        print("Error: --library is for re-scanning a catalog's libraries; leave out the folder.", file=sys.stderr)
        return 2
    result = _run_scan(args, keep_files=False)  # only the catalog/cache need the data
    for media in result.unreadable:
        print(f"unreadable: {media.relative_path}: {media.probe_error}")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    try:
        catalog = Catalog(args.catalog, create=False)
    except CatalogError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    try:
        since = catalog.last_scan_start() if args.changed_since == "last" else args.changed_since
        count = write_catalog_json(catalog, args.json, jsonl=args.jsonl, raw=args.raw, changed_since=since,
                                   include_missing=args.include_missing or bool(since))
    finally:
        catalog.close()
    print(f"Exported {count} files to {args.json}")
    return 0


def cmd_rules(args: argparse.Namespace) -> int:
    try:
        rules = _rules(args)
    except RulesError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    if args.check:
        print(f"{rules.source or 'no rules file'}: OK (preset {rules.preset})")
        return 0
    if args.show is not None:
        folder = args.show.expanduser().absolute()
        show = _show_name(folder)
        print(f"Rules for {folder}" + (f" (show or folder name {show!r})" if show else "")
              + (f", from {rules.source}" if rules.source else ", no rules file") + ":")
        for line in rules.effective(str(folder), show).lines():
            print(line)
        return 0
    print(f"Checks (priority under strict / standard). Rules file: {rules.source or 'none'}, "
          f"preset {rules.preset}.")
    for check in CHECKS.values():
        print(f"  {check.id:28} {check.strict:8} {check.standard:8} {check.label}")
    for title, registry in (("tolerances", TOLERANCES), ("equivalent", EQUIVALENCES), ("summary", SUMMARIES),
                            ("groups", GROUP_SETTINGS)):
        print(f"[{title}] (strict / standard)")
        for setting in registry.values():
            print(f"  {setting.name:34} {str(setting.strict):8} {str(setting.standard):14} {setting.label}")
    return 0


def _show_name(folder: Path) -> str | None:
    """The show folder name for a show or season folder."""
    from continuity_ledger.application.group import SEASON_PATTERN
    if SEASON_PATTERN.match(folder.name):
        return folder.parent.name
    return folder.name or None


def cmd_tools(_: argparse.Namespace) -> int:
    rows = [
        ("ffprobe", ffprobe.ffprobe_path(), ffprobe.ffprobe_version(), "required"),
        ("mkvmerge", shutil.which("mkvmerge"), None, "editing (later)"),
        ("mkvpropedit", shutil.which("mkvpropedit"), None, "editing (later)"),
        ("mediainfo", shutil.which("mediainfo"), None, "optional"),
    ]
    for name, path, version, role in rows:
        status = path or "not found"
        extra = f" (version {version})" if version else ""
        print(f"{name:12} {role:16} {status}{extra}")
    return 0 if rows[0][1] else 1


def cmd_gui(gui_args: list[str]) -> int:
    try:
        from continuity_ledger.gui.app import main as gui_main
    except ImportError as exc:
        print(f"Error: the GUI needs Qt for Python (PySide6), which was not found ({exc}).\n"
              "Install it, for example:\n"
              "  python3 -m venv ~/.venvs/ledger-gui && ~/.venvs/ledger-gui/bin/pip install PySide6-Essentials\n"
              "  ~/.venvs/ledger-gui/bin/python3 continuity-ledger.pyz gui\n"
              "or download the AppImage or Windows zip, which include Qt.", file=sys.stderr)
        return 1
    return gui_main(gui_args)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == ["gui"]:  # everything after 'gui' belongs to the GUI's own parser
        return cmd_gui(argv[1:])
    args = build_parser().parse_args(argv)
    handlers = {"audit": cmd_audit, "scan": cmd_scan, "export": cmd_export, "rules": cmd_rules,
                "tools": cmd_tools}
    try:
        return handlers[args.command](args)
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
