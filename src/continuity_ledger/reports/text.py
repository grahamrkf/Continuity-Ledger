"""CSV and JSON writers, and the short terminal summary."""

from __future__ import annotations

import csv
import json
from dataclasses import asdict
from pathlib import Path

from continuity_ledger import __version__
from continuity_ledger.application.match_tracks import ALGORITHM_VERSION
from continuity_ledger.domain.models import AuditResult
from continuity_ledger.reports import tables

JSON_SCHEMA_VERSION = 1


def write_csv(result: AuditResult, directory: str | Path, audio_slots: int = 4, sub_slots: int = 4) -> list[Path]:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    written = []
    for name, table in (
        ("files.csv", tables.files_table(result, audio_slots, sub_slots)),
        ("issues.csv", tables.issues_table(result)),
        ("summary.csv", tables.summary_table(result)),
        ("tracks.csv", tables.tracks_table(result)),
    ):
        path = directory / name
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow([c.header for c in table.columns])
            writer.writerows(table.rows)
        written.append(path)
    return written


def _group_json(audit) -> dict:
    return {
        "key": audit.group.key,
        "library": audit.group.library,
        "show": audit.group.show,
        "season": audit.group.season,
        "grouped_by": audit.group.how,
        "baseline": {"source": audit.baseline_source, "layout": audit.baseline_layout},
        "ignored": audit.ignored or None,
        "layouts": [{"layout": text, "files": count} for text, count in audit.layouts.items()],
        "track_groups": [
            {"id": tg.id, "type": tg.type, "language": tg.language, "role": tg.role,
             "ordinal": tg.ordinal, "label": tg.label}
            for kind in audit.track_groups for tg in audit.track_groups[kind]
        ],
        "files": [
            {
                "relative_path": m.relative_path,
                "size": m.size,
                "mtime": m.mtime,
                "container": m.container,
                "duration": m.duration,
                "bitrate": m.bitrate,
                "streams": [asdict(s) for s in m.streams],
                "track_groups": {k: s.index for k, s in audit.assignments[m.relative_path].items()},
                "language_status": audit.language_status.get(m.relative_path),
                "profile": audit.profiles.get(m.relative_path),
            }
            for m in audit.group.files
        ],
        "differences": [asdict(d) for d in audit.differences],
    }


def _header_json(result: AuditResult) -> dict:
    return {
        "schema_version": JSON_SCHEMA_VERSION,
        "tool": {"name": "continuity-ledger", "version": __version__,
                 "matching_algorithm": ALGORITHM_VERSION},
        "scan_root": result.root,
        "options": result.meta,
    }


def to_json(result: AuditResult) -> dict:
    return {**_header_json(result), "groups": [_group_json(a) for a in result.groups],
            "unreadable": [{"relative_path": m.relative_path, "error": m.probe_error} for m in result.unreadable]}


def write_json(result: AuditResult, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Written group by group so a large library never needs the whole document in memory.
    header = json.dumps(_header_json(result), indent=1, ensure_ascii=False)
    with path.open("w", encoding="utf-8") as out:
        out.write(header[:-2] + ',\n "groups": [\n')
        for i, audit in enumerate(result.groups):
            out.write((",\n" if i else "") + json.dumps(_group_json(audit), ensure_ascii=False))
        unreadable = [{"relative_path": m.relative_path, "error": m.probe_error} for m in result.unreadable]
        out.write('\n ],\n "unreadable": ' + json.dumps(unreadable, ensure_ascii=False) + "\n}\n")
    return path


def summary_lines(result: AuditResult, limit: int = 20) -> list[str]:
    files = sum(len(a.group.files) for a in result.groups)
    flagged_groups = [a for a in result.groups if a.differences]
    flagged_files = sum(len({d.file for d in a.differences}) for a in result.groups)
    lines = [
        f"{files} files in {len(result.groups)} groups; "
        f"{flagged_files} files differ from their group in {len(flagged_groups)} groups; "
        f"{len(result.unreadable)} unreadable.",
    ]
    rules = result.meta.get("rules") or {}
    if rules:
        ignored = sum(1 for a in result.groups if a.ignored)
        lines.append(f"Rules: preset {rules.get('preset')}" + (f" from {rules['file']}" if rules.get("file") else "")
                     + (f"; {ignored} groups ignored by the rules" if ignored else "") + ".")
    ranked = sorted(flagged_groups, key=lambda a: -len({d.file for d in a.differences}))
    for audit in ranked[:limit]:
        count = len({d.file for d in audit.differences})
        lines.append(f"  {audit.group.key}: {count} of {len(audit.group.files)} files differ")
    if len(ranked) > limit:
        lines.append(f"  ... and {len(ranked) - limit} more groups")
    return lines


CATALOG_SCHEMA_VERSION = 1


def _catalog_file(row, raw: bool) -> dict:
    from continuity_ledger.infrastructure.catalog import media_from_row
    media = media_from_row(row) if row["status"] != "missing" else None
    item = {
        "library": row["library_root"],
        "relative_path": row["relative_path"],
        "status": row["status"],
        "size": row["size"],
        "mtime": row["mtime"],
        "first_seen": row["first_seen"],
        "last_seen": row["last_seen"],
        "last_changed": row["last_changed"],
        "probe_error": row["probe_error"],
        "container": media.container if media else None,
        "duration": media.duration if media else None,
        "bitrate": media.bitrate if media else None,
        "streams": [asdict(s) for s in media.streams] if media else [],
    }
    if raw:
        item["probe"] = json.loads(row["probe"]) if row["probe"] else None
    return item


def write_catalog_json(catalog, path: str | Path, jsonl: bool = False, raw: bool = False,
                       changed_since: str | None = None, include_missing: bool = False) -> int:
    """Raw file data from a catalog: no grouping, baselines or flags. Returns the file count."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    header = {
        "schema": "continuity-ledger-catalog", "schema_version": CATALOG_SCHEMA_VERSION,
        "tool": {"name": "continuity-ledger", "version": __version__},
        "changed_since": changed_since,
        "libraries": [{"root": r["root"], "name": r["name"], "added": r["added"]} for r in catalog.libraries()],
    }
    rows = catalog.rows(include_missing=include_missing, changed_since=changed_since)
    count = 0
    with path.open("w", encoding="utf-8") as out:
        if jsonl:
            out.write(json.dumps({"header": header}, ensure_ascii=False) + "\n")
            for row in rows:
                out.write(json.dumps(_catalog_file(row, raw), ensure_ascii=False) + "\n")
                count += 1
        else:
            files = [_catalog_file(row, raw) for row in rows]
            count = len(files)
            json.dump({**header, "files": files}, out, ensure_ascii=False, indent=1)
    return count
