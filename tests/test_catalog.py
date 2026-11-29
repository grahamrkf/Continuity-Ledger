"""Library catalog: incremental scans, missing files, offline audits and export. Invented titles only."""

import json
import shutil
import sqlite3
from pathlib import Path

from continuity_ledger.cli.main import main
from tests.conftest import make_mkv, needs_ffmpeg

SEASON = Path("Example Show (2020)") / "Season 01"


def statuses(catalog: Path) -> dict[str, str]:
    with sqlite3.connect(catalog) as db:
        return {Path(r).name: s for r, s in db.execute("SELECT relative_path, status FROM files")}


@needs_ffmpeg
def test_scan_updates_catalog_incrementally(example_season: Path, tmp_path: Path, capsys):
    catalog = tmp_path / "library.sqlite"
    assert main(["scan", str(example_season), "--catalog", str(catalog), "--no-cache"]) == 0
    assert "5 added" in capsys.readouterr().err
    assert set(statuses(catalog).values()) == {"present"}

    (example_season / SEASON / "Example Show - S01E05.mkv").unlink()
    make_mkv(example_season / SEASON / "Example Show - S01E06.mkv", [{"lang": "jpn"}], [])
    assert main(["scan", str(example_season), "--catalog", str(catalog), "--no-cache"]) == 0
    err = capsys.readouterr().err
    assert "1 added, 0 changed, 1 now missing, 4 unchanged" in err
    assert "(0 probed" not in err and "1 probed" in err  # only the new file was probed
    assert statuses(catalog)["Example Show - S01E05.mkv"] == "missing"


@needs_ffmpeg
def test_scanning_a_subfolder_leaves_the_rest(example_season: Path, tmp_path: Path, capsys):
    catalog = tmp_path / "library.sqlite"
    make_mkv(example_season / "Other Show (2021)" / "Season 01" / "Other Show - S01E01.mkv", [{"lang": "eng"}], [])
    main(["scan", str(example_season), "--catalog", str(catalog), "--no-cache", "-q"])
    shutil.rmtree(example_season / "Other Show (2021)")
    main(["scan", str(example_season / SEASON), "--catalog", str(catalog), "--no-cache"])
    assert "0 added, 0 changed, 0 now missing, 5 unchanged" in capsys.readouterr().err
    assert statuses(catalog)["Other Show - S01E01.mkv"] == "present"  # outside the re-scanned folder


@needs_ffmpeg
def test_offline_audit_matches_online_and_needs_no_media(example_season: Path, tmp_path: Path):
    catalog = tmp_path / "library.sqlite"
    main(["audit", str(example_season), "--catalog", str(catalog), "--json", str(tmp_path / "online.json"),
          "--no-cache", "-q"])
    moved = tmp_path / "gone"
    example_season.rename(moved)  # the media is no longer reachable
    assert main(["audit", "--catalog", str(catalog), "--offline", "--json", str(tmp_path / "offline.json"),
                 "-q"]) == 0
    online = json.loads((tmp_path / "online.json").read_text())
    offline = json.loads((tmp_path / "offline.json").read_text())
    assert [d for g in online["groups"] for d in g["differences"]] == \
           [d for g in offline["groups"] for d in g["differences"]]
    assert offline["options"]["offline"] is True


@needs_ffmpeg
def test_export_is_unflagged_raw_data(example_season: Path, tmp_path: Path):
    catalog = tmp_path / "library.sqlite"
    main(["scan", str(example_season), "--catalog", str(catalog), "--no-cache", "-q"])
    out = tmp_path / "all.json"
    assert main(["export", "--catalog", str(catalog), "--json", str(out), "--raw"]) == 0
    data = json.loads(out.read_text())
    assert data["schema"] == "continuity-ledger-catalog" and len(data["files"]) == 5
    first = data["files"][0]
    assert {"relative_path", "status", "streams", "probe"} <= set(first) and "differences" not in first
    assert first["relative_path"].startswith("Example Show (2020)/Season 01/")
    lines = tmp_path / "all.jsonl"
    main(["export", "--catalog", str(catalog), "--json", str(lines), "--jsonl", "--changed-since", "last"])
    rows = lines.read_text().splitlines()
    assert json.loads(rows[0])["header"]["changed_since"] and len(rows) == 6


def test_offline_without_catalog_file_is_an_error(tmp_path: Path):
    assert main(["audit", "--catalog", str(tmp_path / "none.sqlite"), "--offline", "-q"]) == 2


@needs_ffmpeg
def test_scanning_a_parent_folder_absorbs_an_earlier_show_scan(example_season: Path, tmp_path: Path, capsys):
    catalog = tmp_path / "library.sqlite"
    main(["scan", str(example_season / "Example Show (2020)"), "--catalog", str(catalog), "--no-cache", "-q"])
    main(["scan", str(example_season), "--catalog", str(catalog), "--no-cache"])
    assert "0 added, 0 changed, 0 now missing, 5 unchanged" in capsys.readouterr().err
    with sqlite3.connect(catalog) as db:
        assert db.execute("SELECT COUNT(*) FROM libraries").fetchone()[0] == 1
        paths = [r for (r,) in db.execute("SELECT relative_path FROM files")]
    assert all(p.startswith("Example Show (2020)/Season 01/") for p in paths)


def test_readonly_uri_for_local_and_windows_paths():
    from continuity_ledger.infrastructure.catalog import readonly_uri

    assert readonly_uri("/home/me/my ledger/library.sqlite", windows=False) == \
        "file:///home/me/my%20ledger/library.sqlite?mode=ro"
    assert readonly_uri("/srv/a?b#c.sqlite", windows=False) == "file:///srv/a%3Fb%23c.sqlite?mode=ro"
    assert readonly_uri("C:\\Users\\me\\library.sqlite", windows=True) == \
        "file:///C:/Users/me/library.sqlite?mode=ro"
    # A network share: SQLite allows no host in the URI, so the path keeps its two leading slashes.
    assert readonly_uri("\\\\server\\media\\library.sqlite", windows=True) == \
        "file:////server/media/library.sqlite?mode=ro"
