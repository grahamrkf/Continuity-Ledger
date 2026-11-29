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


def to_json(result: AuditResult) -> dict:
    groups = []
    for audit in result.groups:
        groups.append({
            "key": audit.group.key,
            "show": audit.group.show,
            "season": audit.group.season,
            "grouped_by": audit.group.how,
            "baseline": {"source": audit.baseline_source, "layout": audit.baseline_layout},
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
        })
    return {
        "schema_version": JSON_SCHEMA_VERSION,
        "tool": {"name": "continuity-ledger", "version": __version__,
                 "matching_algorithm": ALGORITHM_VERSION},
        "scan_root": result.root,
        "options": result.meta,
        "groups": groups,
        "unreadable": [{"relative_path": m.relative_path, "error": m.probe_error} for m in result.unreadable],
    }


def write_json(result: AuditResult, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(to_json(result), indent=2, ensure_ascii=False), encoding="utf-8")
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
    ranked = sorted(flagged_groups, key=lambda a: -len({d.file for d in a.differences}))
    for audit in ranked[:limit]:
        count = len({d.file for d in audit.differences})
        lines.append(f"  {audit.group.key}: {count} of {len(audit.group.files)} files differ")
    if len(ranked) > limit:
        lines.append(f"  ... and {len(ranked) - limit} more groups")
    return lines
