from pathlib import Path

import openpyxl

from continuity_ledger.cli.main import main
from tests.conftest import needs_ffmpeg


@needs_ffmpeg
def test_audit_cli_writes_readable_reports(example_season: Path, tmp_path: Path, capsys):
    out = tmp_path / "reports"
    code = main(["audit", str(example_season), "--xlsx", str(out / "audit.xlsx"), "--csv", str(out / "csv"),
                 "--json", str(out / "audit.json"), "--cache", str(tmp_path / "cache.sqlite"), "-q"])
    assert code == 0
    text = capsys.readouterr().out
    assert "5 files in 1 groups; 2 files differ" in text

    wb = openpyxl.load_workbook(out / "audit.xlsx")
    assert wb.sheetnames == ["Summary", "Files", "Issues", "Tracks", "Legend"]
    assert [c.value for c in wb["Files"][1]][:4] == ["Status", "Episode", "Show", "Season"]
    files = wb["Files"]
    header = [c.value for c in files[1]]
    rows = {r[header.index("Episode")]: dict(zip(header, r)) for r in files.iter_rows(min_row=2, values_only=True)}
    assert set(rows) == {"S01E01", "S01E02", "S01E03", "S01E04", "S01E05"}
    assert rows["S01E03"]["Audio 2"] == "—"
    assert rows["S01E03"]["Status"] == "high 1"
    assert rows["S01E01"]["Status"] == "ok"
    assert rows["S01E01"]["Audio 1"] == "jpn · mp2 · 2.0 · default"
    assert rows["S01E04"]["Audio 2"] == "≠ eng · mp2 · 2.0 · default"
    assert rows["S01E01"]["Subtitle 1"] == "eng · signs · srt"
    assert files.freeze_panes == "C2"
    # Fixed layout: no wrapped cells, fixed row height.
    for row in files.iter_rows(min_row=2):
        assert all(not c.alignment.wrap_text for c in row)
    assert files.sheet_format.defaultRowHeight == 15 and files.sheet_format.customHeight

    assert rows["S01E04"]["Status"] == "low 1"
    issues = list(wb["Issues"].iter_rows(min_row=2, values_only=True))
    assert [(r[0], r[3], r[5]) for r in issues] == [
        ("high", "S01E03", "missing audio track"),
        ("low", "S01E04", "different default"),
    ]
    assert (out / "csv" / "issues.csv").exists()

    # A second run is served from the cache.
    main(["audit", str(example_season), "--cache", str(tmp_path / "cache.sqlite")])
    assert "5 from cache" in capsys.readouterr().err


@needs_ffmpeg
def test_refuses_to_write_reports_inside_the_scanned_folder(example_season: Path, capsys):
    code = main(["audit", str(example_season), "--xlsx", str(example_season / "audit.xlsx"), "--no-cache"])
    assert code == 2
    assert not (example_season / "audit.xlsx").exists()


@needs_ffmpeg
def test_media_is_not_modified(example_season: Path, tmp_path: Path):
    before = {p: (p.stat().st_size, p.stat().st_mtime) for p in example_season.rglob("*.mkv")}
    main(["audit", str(example_season), "--json", str(tmp_path / "a.json"), "--no-cache", "-q"])
    after = {p: (p.stat().st_size, p.stat().st_mtime) for p in example_season.rglob("*.mkv")}
    assert before == after


@needs_ffmpeg
def test_extras_folders_are_skipped_by_default(example_season: Path, tmp_path: Path):
    import json
    from tests.conftest import make_mkv
    make_mkv(example_season / "Example Show (2020)" / "Featurettes" / "Making Of.mkv", [{"lang": "eng"}], [])
    main(["audit", str(example_season), "--json", str(tmp_path / "a.json"), "--no-cache", "-q"])
    data = json.loads((tmp_path / "a.json").read_text())
    assert sum(len(g["files"]) for g in data["groups"]) == 5
    main(["audit", str(example_season), "--json", str(tmp_path / "b.json"), "--no-cache", "-q", "--include-extras"])
    data = json.loads((tmp_path / "b.json").read_text())
    assert sum(len(g["files"]) for g in data["groups"]) == 6


@needs_ffmpeg
def test_prefer_adds_language_column(example_season: Path, tmp_path: Path):
    from openpyxl import load_workbook
    out = tmp_path / "r.xlsx"
    assert main(["audit", str(example_season), "--xlsx", str(out), "--no-cache", "-q", "--prefer", "jpn,eng"]) == 0
    files = load_workbook(out)["Files"]
    header = [c.value for c in files[1]]
    assert header[:3] == ["Status", "Language", "Episode"]
    statuses = {r[1] for r in files.iter_rows(min_row=2, values_only=True)}
    assert statuses <= {"dual", "jpn only"} and statuses
    assert files.freeze_panes == "D2"


@needs_ffmpeg
def test_missing_profiles_file_is_an_error(example_season: Path, tmp_path: Path):
    assert main(["audit", str(example_season), "--no-cache", "-q", "--profiles", str(tmp_path / "none.toml")]) == 2


@needs_ffmpeg
def test_tracks_sheet_can_be_left_out(example_season: Path, tmp_path: Path):
    out = tmp_path / "r.xlsx"
    assert main(["audit", str(example_season), "--xlsx", str(out), "--no-cache", "-q", "--no-tracks",
                 "--json", str(tmp_path / "r.json")]) == 0
    assert "Tracks" not in openpyxl.load_workbook(out).sheetnames
    import json
    assert json.loads((tmp_path / "r.json").read_text())["groups"][0]["library"].endswith("library")


def test_version_matches_pyproject():
    import tomllib
    from continuity_ledger import __version__
    data = tomllib.loads((Path(__file__).resolve().parent.parent / "pyproject.toml").read_text())
    assert data["project"]["version"] == __version__
