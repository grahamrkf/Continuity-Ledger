"""Library catalog: a portable SQLite snapshot of scanned files, with no grouping or flags.

The catalog holds, per library root, every scanned file's size, modification time,
status (present, missing, unreadable), first/last seen times, the raw ffprobe output
and any external subtitle files found next to it. Paths are stored relative to the
library root, so the file can be copied to another computer and audited or opened
by a GUI there without access to the media.

Raw probe output is kept and parsed again when the catalog is read, so improvements
to parsing apply to old catalogs without re-scanning. The parsed tracks are also
stored (``streams``) for tools that read the database directly.

A re-scan updates only what it covers: scanning a subfolder of a library refreshes
that part and leaves the rest as it was. Files that are no longer found are marked
``missing`` rather than deleted. The catalog describes the user's library and is
personal data: keep it out of repositories and away from the media folders.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import quote

from continuity_ledger.domain.models import MediaFile, Stream
from continuity_ledger.infrastructure import ffprobe

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS libraries (
    id INTEGER PRIMARY KEY, root TEXT NOT NULL UNIQUE, name TEXT NOT NULL, added TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY,
    library_id INTEGER NOT NULL REFERENCES libraries(id),
    relative_path TEXT NOT NULL,
    size INTEGER NOT NULL, mtime REAL NOT NULL,
    status TEXT NOT NULL,                -- present, missing, unreadable
    first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, last_changed TEXT NOT NULL,
    probe_error TEXT, tool_version TEXT,
    probe TEXT,                          -- raw ffprobe JSON
    sidecars TEXT,                       -- external subtitle streams, JSON list
    streams TEXT,                        -- parsed streams at scan time, JSON list
    UNIQUE (library_id, relative_path));
CREATE INDEX IF NOT EXISTS files_changed ON files (last_changed);
CREATE TABLE IF NOT EXISTS library_settings (
    library_id INTEGER PRIMARY KEY REFERENCES libraries(id),
    settings TEXT NOT NULL,              -- scan settings used for this library, JSON
    updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS scans (
    id INTEGER PRIMARY KEY, library_id INTEGER NOT NULL REFERENCES libraries(id),
    scope TEXT NOT NULL, started TEXT NOT NULL, finished TEXT NOT NULL,
    seen INTEGER NOT NULL, added INTEGER NOT NULL, changed INTEGER NOT NULL,
    missing INTEGER NOT NULL, unreadable INTEGER NOT NULL);
"""


class CatalogError(ValueError):
    pass


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _norm(path: str | os.PathLike[str]) -> str:
    return os.path.normpath(os.path.abspath(os.path.expanduser(str(path))))


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def readonly_uri(path: str | os.PathLike[str], windows: bool = os.name == "nt") -> str:
    """SQLite URI that opens ``path`` read-only. SQLite refuses a host in a ``file:`` URI, so a
    Windows network path (\\\\server\\share\\library.sqlite) becomes file:////server/share/…,
    which SQLite passes on to Windows as \\\\server\\share\\…"""
    text = os.fspath(path)
    if windows:
        text = text.replace("\\", "/")
        if not text.startswith("/"):
            text = "/" + text  # C:/Users/… becomes /C:/Users/…
    return "file://" + quote(text, safe="/:") + "?mode=ro"


class Catalog:
    def __init__(self, path: str | os.PathLike[str], create: bool = True, readonly: bool = False):
        """``readonly`` opens an existing catalog without ever writing to it (SQLite ``mode=ro``),
        for viewers such as the GUI, so a copied catalog is never changed by looking at it."""
        self.path = Path(path).expanduser()
        if (readonly or not create) and not self.path.exists():
            raise CatalogError(f"catalog {self.path} does not exist")
        self.readonly = readonly
        self._lock = threading.Lock()
        if readonly:
            uri = readonly_uri(self.path.resolve())
            try:
                self._db = sqlite3.connect(uri, uri=True, check_same_thread=False)
                self._db.row_factory = sqlite3.Row
                row = self._db.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
            except sqlite3.DatabaseError as exc:
                raise CatalogError(f"{self.path} is not a Continuity Ledger catalog ({exc})") from None
            if row is None:
                raise CatalogError(f"{self.path} is not a Continuity Ledger catalog (no schema version)")
            version = row[0]
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._db = sqlite3.connect(str(self.path), check_same_thread=False)
            self._db.row_factory = sqlite3.Row
            self._db.executescript(SCHEMA)
            self._db.execute("INSERT OR IGNORE INTO meta (key, value) VALUES ('schema_version', ?)",
                             (str(SCHEMA_VERSION),))
            version = self._db.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0]
        if int(version) > SCHEMA_VERSION:
            raise CatalogError(f"{self.path} was written by a newer version (schema {version})")
        if not readonly:
            self._db.commit()
        self._library: tuple[int, str] | None = None  # (id, root) of the library being scanned
        self._probes: dict[str, tuple[str | None, dict[str, Any]]] = {}
        self._index: dict[str, sqlite3.Row] = {}  # relative path -> file row (without probe data)

    # ----- libraries -------------------------------------------------------------

    def libraries(self) -> list[sqlite3.Row]:
        return self._db.execute("SELECT * FROM libraries ORDER BY root").fetchall()

    def find(self, target: str | os.PathLike[str]) -> tuple[int, str, str] | None:
        """(library id, root, scope) for a path inside a known library, or None."""
        path = _norm(target)
        best = None
        for row in self.libraries():
            if _inside(path, row["root"]) and (best is None or len(row["root"]) > len(best[1])):
                scope = os.path.relpath(path, row["root"]).replace(os.sep, "/")
                best = (row["id"], row["root"], "" if scope == "." else scope)
        return best

    def open_library(self, target: str | os.PathLike[str]) -> tuple[int, str, str]:
        """Library and scope for a scan of ``target``; a new library when it is in none."""
        path = str(Path(target).expanduser().resolve())
        found = self.find(path)
        if found is None:
            inner = [r for r in self.libraries() if _inside(r["root"], path)]
            with self._lock:
                cur = self._db.execute("INSERT INTO libraries (root, name, added) VALUES (?, ?, ?)",
                                       (path, os.path.basename(path) or path, now()))
                lib_id = cur.lastrowid
                # Libraries inside the new one (an earlier scan of one show, say) become part of it.
                for child in inner:
                    prefix = os.path.relpath(child["root"], path).replace(os.sep, "/")
                    self._db.execute(
                        "UPDATE files SET library_id = ?, relative_path = ? || '/' || relative_path"
                        " WHERE library_id = ?", (lib_id, prefix, child["id"]))
                    self._db.execute(
                        "UPDATE scans SET library_id = ?, scope = CASE scope WHEN '' THEN ? ELSE ? || '/' || scope END"
                        " WHERE library_id = ?", (lib_id, prefix, prefix, child["id"]))
                    self._db.execute("DELETE FROM library_settings WHERE library_id = ?", (child["id"],))
                    self._db.execute("DELETE FROM libraries WHERE id = ?", (child["id"],))
                self._db.commit()
            found = (lib_id, path, "")
        self._library = (found[0], found[1])
        self._index = {row["relative_path"]: row for row in self._db.execute(
            "SELECT id, relative_path, size, mtime, status, sidecars, last_changed FROM files"
            " WHERE library_id = ?", (found[0],))}
        return found

    # ----- scan settings per library ---------------------------------------------

    def scan_settings(self, library_id: int) -> dict[str, Any] | None:
        """The scan settings stored for a library, or None (also for catalogs from before 0.2)."""
        try:
            row = self._db.execute("SELECT settings FROM library_settings WHERE library_id = ?",
                                   (library_id,)).fetchone()
        except sqlite3.OperationalError:  # an older catalog opened read-only has no such table
            return None
        return json.loads(row[0]) if row else None

    def set_scan_settings(self, library_id: int, settings: dict[str, Any]) -> None:
        with self._lock:
            self._db.execute("INSERT INTO library_settings (library_id, settings, updated) VALUES (?, ?, ?)"
                             " ON CONFLICT(library_id) DO UPDATE SET settings = excluded.settings,"
                             " updated = excluded.updated", (library_id, json.dumps(settings, sort_keys=True), now()))
            self._db.commit()

    # ----- probe cache protocol, used by scan() ----------------------------------

    def _rel(self, path: str) -> str:
        return os.path.relpath(path, self._library[1]).replace(os.sep, "/")

    def get(self, path: str, size: int, mtime: float) -> dict[str, Any] | None:
        if self._library is None:
            return None
        row = self._index.get(self._rel(path))
        if row is None or row["size"] != size or abs(row["mtime"] - mtime) > 1e-6:
            return None
        with self._lock:
            found = self._db.execute("SELECT probe, tool_version FROM files WHERE id = ?", (row["id"],)).fetchone()
        if found is None or found["probe"] is None:
            return None
        try:
            data = json.loads(found["probe"])
        except json.JSONDecodeError:
            return None
        with self._lock:
            self._probes[path] = (found["tool_version"], data)
        return data

    def put(self, path: str, size: int, mtime: float, tool_version: str | None, data: dict[str, Any]) -> None:
        with self._lock:
            self._probes[path] = (tool_version, data)

    def commit(self) -> None:
        pass  # written in record_scan

    def close(self) -> None:
        with self._lock:
            self._db.commit()
            self._db.close()

    # ----- recording a scan -------------------------------------------------------

    def begin_scan(self) -> None:
        if self._library is None:
            raise CatalogError("open_library() must be called before scanning")
        self._stamp = now()
        self._counts = {"seen": 0, "added": 0, "changed": 0, "missing": 0, "unreadable": 0, "unchanged": 0}
        self._seen: set[str] = set()
        self._pending = 0

    def record_file(self, media: MediaFile) -> None:
        """Store one scanned file as soon as it is probed, then forget its raw probe data,
        so a scan of any size keeps memory flat and an interrupted scan keeps its progress."""
        lib_id, _ = self._library
        stamp, counts = self._stamp, self._counts
        rel = self._rel(media.path)
        self._seen.add(rel)
        counts["seen"] += 1
        status = "unreadable" if media.probe_error else "present"
        counts["unreadable"] += status == "unreadable"
        sidecars = _dump([asdict(s) for s in media.streams if s.external])
        with self._lock:
            version, data = self._probes.pop(media.path, (None, None))
            old = self._index.get(rel)
            if old is None:
                counts["added"] += 1
                self._db.execute(
                    "INSERT INTO files (library_id, relative_path, size, mtime, status, first_seen,"
                    " last_seen, last_changed, probe_error, tool_version, probe, sidecars, streams)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (lib_id, rel, media.size, media.mtime, status, stamp, stamp, stamp, media.probe_error,
                     version, _dump(data), sidecars, _dump([asdict(s) for s in media.streams])))
            else:
                changed = (old["size"] != media.size or abs(old["mtime"] - media.mtime) > 1e-6
                           or old["status"] != status or (old["sidecars"] or "[]") != sidecars)
                if not changed:
                    counts["unchanged"] += 1
                    self._db.execute("UPDATE files SET last_seen = ? WHERE id = ?", (stamp, old["id"]))
                else:
                    counts["changed"] += 1
                    self._db.execute(
                        "UPDATE files SET size = ?, mtime = ?, status = ?, last_seen = ?, last_changed = ?,"
                        " probe_error = ?, tool_version = COALESCE(?, tool_version),"
                        " probe = COALESCE(?, probe), sidecars = ?, streams = ? WHERE id = ?",
                        (media.size, media.mtime, status, stamp, stamp, media.probe_error, version,
                         _dump(data) if data is not None else None, sidecars,
                         _dump([asdict(s) for s in media.streams]), old["id"]))
            self._pending += 1
            if self._pending >= 200:
                self._db.commit()
                self._pending = 0

    def finish_scan(self, scope: str, started: str, mark_missing: bool = True) -> dict:
        """Mark files in the scanned folder that were not seen as missing, and log the scan."""
        lib_id, _ = self._library
        stamp, counts = self._stamp, self._counts
        with self._lock:
            if mark_missing:
                rows = self._db.execute(
                    "SELECT id, relative_path FROM files WHERE library_id = ? AND status != 'missing'",
                    (lib_id,)).fetchall()
                for row in rows:
                    rel = row["relative_path"]
                    in_scope = not scope or rel == scope or rel.startswith(scope + "/")
                    if in_scope and rel not in self._seen:
                        counts["missing"] += 1
                        self._db.execute("UPDATE files SET status = 'missing', last_changed = ? WHERE id = ?",
                                         (stamp, row["id"]))
            self._db.execute(
                "INSERT INTO scans (library_id, scope, started, finished, seen, added, changed, missing,"
                " unreadable) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (lib_id, scope, started, now(), counts["seen"], counts["added"], counts["changed"],
                 counts["missing"], counts["unreadable"]))
            self._db.commit()
            self._probes.clear()
        return counts

    def record_scan(self, files: list[MediaFile], scope: str, started: str, mark_missing: bool = True) -> dict:
        """Store all files of one scan at once (convenience for callers that already have them)."""
        self.begin_scan()
        for media in files:
            self.record_file(media)
        return self.finish_scan(scope, started, mark_missing)

    # ----- reading ------------------------------------------------------------------

    def last_scan_start(self) -> str | None:
        row = self._db.execute("SELECT MAX(started) FROM scans").fetchone()
        return row[0] if row else None

    def rows(self, library_id: int | None = None, scope: str = "", include_missing: bool = False,
             changed_since: str | None = None) -> Iterator[sqlite3.Row]:
        sql = ("SELECT f.*, l.root AS library_root, l.name AS library_name FROM files f"
               " JOIN libraries l ON l.id = f.library_id WHERE 1 = 1")
        args: list[Any] = []
        if library_id is not None:
            sql += " AND f.library_id = ?"
            args.append(library_id)
        if scope:
            sql += " AND (f.relative_path = ? OR f.relative_path LIKE ? ESCAPE '\\')"
            args += [scope, _like_prefix(scope) + "/%"]
        if not include_missing:
            sql += " AND f.status != 'missing'"
        if changed_since:
            sql += " AND f.last_changed >= ?"
            args.append(changed_since)
        sql += " ORDER BY l.root, f.relative_path"
        yield from self._db.execute(sql, args)

    def media_files(self, library_id: int, scope: str = "") -> list[MediaFile]:
        """Files of a library (or part of it) as MediaFiles, parsed from the stored probe output.
        ``relative_path`` is relative to the scope folder, as a scan of that folder would give."""
        out = []
        for row in self.rows(library_id, scope):
            media = media_from_row(row)
            if scope:
                media.relative_path = row["relative_path"][len(scope) + 1:] if row["relative_path"] != scope \
                    else os.path.basename(row["relative_path"])
            out.append(media)
        return out


def media_from_row(row: sqlite3.Row) -> MediaFile:
    rel = row["relative_path"]
    media = MediaFile(os.path.join(row["library_root"], *rel.split("/")), rel, row["size"], row["mtime"],
                      probe_error=row["probe_error"] if row["status"] == "unreadable" else None)
    if row["probe"] and media.probe_error is None:
        ffprobe.parse_probe(json.loads(row["probe"]), media)
        for data in json.loads(row["sidecars"] or "[]"):
            media.streams.append(Stream(**data))
        ffprobe.infer_signs(media.streams, media.duration)
    elif media.probe_error is None:
        media.probe_error = "no probe data in catalog"
    return media


def _dump(value: Any) -> str | None:
    return None if value is None else json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _like_prefix(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class ChainCache:
    """Look up probes in the catalog first, then the shared probe cache; store in both."""

    def __init__(self, catalog: Catalog, cache):
        self.catalog, self.cache = catalog, cache

    def get(self, path: str, size: int, mtime: float):
        data = self.catalog.get(path, size, mtime)
        if data is None:
            data = self.cache.get(path, size, mtime)
            if data is not None:
                self.catalog.put(path, size, mtime, None, data)
        return data

    def put(self, path: str, size: int, mtime: float, tool_version, data) -> None:
        self.catalog.put(path, size, mtime, tool_version, data)
        self.cache.put(path, size, mtime, tool_version, data)

    def commit(self) -> None:
        self.cache.commit()

    def close(self) -> None:
        self.cache.close()
