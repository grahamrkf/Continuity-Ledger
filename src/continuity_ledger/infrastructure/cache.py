"""SQLite probe cache keyed by path, size and modification time.

The cache describes the user's library, so it lives in the user's data
directory (or a path they choose), never next to the media.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1


def default_cache_path() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return Path(base) / "continuity-ledger" / "probe-cache.sqlite"


class ProbeCache:
    def __init__(self, path: str | os.PathLike[str] | None):
        self.path = Path(path) if path else default_cache_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(self.path), check_same_thread=False)
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS probes ("
            " path TEXT PRIMARY KEY, size INTEGER NOT NULL, mtime REAL NOT NULL,"
            " tool_version TEXT, data TEXT NOT NULL)"
        )
        self._db.execute(
            "INSERT OR IGNORE INTO meta (key, value) VALUES ('schema_version', ?)",
            (str(SCHEMA_VERSION),),
        )
        self._db.commit()

    def get(self, path: str, size: int, mtime: float) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute(
                "SELECT size, mtime, data FROM probes WHERE path = ?", (path,)
            ).fetchone()
        if row is None or row[0] != size or abs(row[1] - mtime) > 1e-6:
            return None
        try:
            return json.loads(row[2])
        except json.JSONDecodeError:
            return None

    def put(self, path: str, size: int, mtime: float, tool_version: str | None, data: dict[str, Any]) -> None:
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO probes (path, size, mtime, tool_version, data)"
                " VALUES (?, ?, ?, ?, ?)",
                (path, size, mtime, tool_version, json.dumps(data, separators=(",", ":"))),
            )

    def commit(self) -> None:
        with self._lock:
            self._db.commit()

    def close(self) -> None:
        self.commit()
        self._db.close()


class NullCache:
    """Used with --no-cache."""

    path = None

    def get(self, *args: Any) -> None:
        return None

    def put(self, *args: Any) -> None:
        pass

    def commit(self) -> None:
        pass

    def close(self) -> None:
        pass
