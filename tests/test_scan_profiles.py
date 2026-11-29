"""Scan profiles shared by the CLI and GUI. Invented titles only."""

from pathlib import Path

import pytest

from continuity_ledger.application.scan_profiles import (
    ScanProfile, ScanProfileError, dump_scan_profiles, load_scan_profiles, parse_scan_profiles, run_profile,
    save_scan_profiles,
)
from continuity_ledger.cli.main import main
from tests.conftest import needs_ffmpeg


def test_round_trip_and_defaults(tmp_path: Path):
    profiles = {"anime": ScanProfile("anime", ["/media/anime"], "~/ledger/library.sqlite", exclude_dirs=["@eaDir"],
                                     min_size_mb=50, workers=2),
                "two words": ScanProfile("two words", ["/a", "/b"], "/c.sqlite", external_subs=False)}
    path = save_scan_profiles(profiles, tmp_path / "scans.toml")
    loaded = load_scan_profiles(path)
    assert loaded == profiles
    text = dump_scan_profiles(profiles)
    assert "extensions" not in text  # defaults are left out
    assert loaded["anime"].options().min_size_mb == 50 and not loaded["anime"].options().skip_extras is False


@pytest.mark.parametrize("text, message", [
    ("[profiles.a]\nfolders = ['/x']\nworkers = 'four'", "workers should be int"),
    ("[profiles.a]\nfolders = ['/x']\nfolder = ['/y']", "unknown key 'folder'"),
    ("[profiles.a]\ncatalog = '/c'", "has no folders"),
    ("[profile.a]\nfolders = ['/x']", "unknown section"),
])
def test_mistakes_are_errors(text, message):
    with pytest.raises(ScanProfileError, match=message):
        parse_scan_profiles(text)


def test_missing_default_file_means_no_profiles(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert load_scan_profiles() == {}
    with pytest.raises(ScanProfileError):
        load_scan_profiles(tmp_path / "nope.toml")


@needs_ffmpeg
def test_profile_scan_fills_the_catalog_and_cancel_keeps_files(example_season: Path, tmp_path: Path):
    catalog = tmp_path / "lib.sqlite"
    profile = ScanProfile("demo", [str(example_season)], str(catalog), use_cache=False)
    seen = []
    results = run_profile(profile, progress=lambda f, d, t, n: seen.append(d))
    assert results[0].counts["added"] == 5 and seen[-1] == 5
    # A cancelled re-scan stops early and marks nothing missing.
    results = run_profile(profile, cancel=lambda: True)
    assert results[0].cancelled and results[0].counts["missing"] == 0


@needs_ffmpeg
def test_cli_scan_profile(example_season: Path, tmp_path: Path, capsys):
    catalog = tmp_path / "lib.sqlite"
    path = save_scan_profiles({"demo": ScanProfile("demo", [str(example_season)], str(catalog))},
                              tmp_path / "scans.toml")
    assert main(["scan", "--profile", "demo", "--scan-profiles", str(path), "--no-cache"]) == 0
    assert "5 added" in capsys.readouterr().err
    assert main(["scan", "--profile", "other", "--scan-profiles", str(path)]) == 2
