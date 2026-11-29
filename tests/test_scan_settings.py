"""Scan settings stored per library in the catalog, so a re-scan needs only the catalog. Invented titles only."""

import sqlite3
from pathlib import Path

import pytest

from continuity_ledger.application.scan_settings import (
    ScanSettings, ScanSettingsError, library_targets, scan_into_catalog,
)
from continuity_ledger.cli.main import main
from continuity_ledger.infrastructure.catalog import Catalog
from tests.conftest import make_mkv, needs_ffmpeg


def stored(catalog: Path) -> dict:
    with sqlite3.connect(catalog) as db:
        return {root: s for root, s in db.execute(
            "SELECT l.name, s.settings FROM library_settings s JOIN libraries l ON l.id = s.library_id")}


def test_settings_round_trip_and_changes():
    s = ScanSettings().updated({"exclude_dirs": ["@eaDir"], "workers": None, "min_size_mb": 50.0})
    assert s.exclude_dirs == ["@eaDir"] and s.workers == 4 and s.min_size_mb == 50
    assert ScanSettings.from_dict({**s.to_dict(), "from_a_newer_version": 1}) == s
    with pytest.raises(ScanSettingsError):
        s.updated({"exclude_dir": ["x"]})


def test_old_catalogs_have_no_settings(tmp_path: Path):
    path = tmp_path / "old.sqlite"
    Catalog(path).close()
    with sqlite3.connect(path) as db:
        db.execute("DROP TABLE library_settings")
    assert Catalog(path, readonly=True).scan_settings(1) is None


@needs_ffmpeg
def test_catalog_remembers_settings_and_rescans_alone(example_season: Path, tmp_path: Path, capsys):
    catalog = tmp_path / "lib.sqlite"
    extras = example_season / "Example Show (2020)" / "Featurettes"
    make_mkv(extras / "Behind the Scenes.mkv", [{"lang": "eng"}], [])
    assert main(["scan", str(example_season), "--catalog", str(catalog), "--no-cache", "--exclude-dir", "Unused",
                 "--include-extras", "-q"]) == 0
    assert '"include_extras": true' in stored(catalog)["library"]
    with sqlite3.connect(catalog) as db:
        assert db.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 6
    # A re-scan given only the catalog uses the stored settings (extras included, nothing gone missing).
    assert main(["scan", "--catalog", str(catalog), "--no-cache"]) == 0
    err = capsys.readouterr().err
    assert "Re-scanning" in err and "0 now missing, 6 unchanged" in err
    # An option given for a later scan updates the stored settings.
    assert main(["scan", "--catalog", str(catalog), "--no-include-extras", "--no-cache", "-q"]) == 0
    assert '"include_extras": false' in stored(catalog)["library"]


@needs_ffmpeg
def test_library_filter_and_scanning_a_show(example_season: Path, tmp_path: Path):
    catalog = tmp_path / "lib.sqlite"
    other = tmp_path / "cartoons"
    make_mkv(other / "Other Show (2001)" / "Season 01" / "Other Show - S01E01.mkv", [{"lang": "eng"}], [])
    scan_into_catalog(catalog, example_season, {"min_size_mb": 0.0}, no_cache=True)
    scan_into_catalog(catalog, other, no_cache=True)
    assert library_targets(catalog) == sorted([str(example_season.resolve()), str(other.resolve())])
    assert library_targets(catalog, ["cartoons"]) == [str(other.resolve())]
    with pytest.raises(ScanSettingsError, match="no library 'anime'"):
        library_targets(catalog, ["anime"])
    # A show folder inside a library uses that library's settings.
    done = scan_into_catalog(catalog, example_season / "Example Show (2020)", no_cache=True)
    assert done.library == str(example_season.resolve()) and done.counts["unchanged"] == 5
    assert main(["scan", "--catalog", str(catalog), "--library", "nothing"]) == 2


@needs_ffmpeg
def test_cancel_keeps_files_and_marks_nothing_missing(example_season: Path, tmp_path: Path):
    catalog = tmp_path / "lib.sqlite"
    scan_into_catalog(catalog, example_season, no_cache=True)
    done = scan_into_catalog(catalog, example_season, no_cache=True, cancel=lambda: True)
    assert done.result.cancelled and done.counts["missing"] == 0
