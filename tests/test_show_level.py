"""Show-wide dub coverage, track-presence baselines, ordering and display details. Invented titles only."""

from pathlib import Path

from continuity_ledger.application.audit import AuditOptions, audit_group, audit_scan
from continuity_ledger.application.group import group_files
from continuity_ledger.application.issues import build_issues
from continuity_ledger.application.match_tracks import assign_file
from continuity_ledger.application.scan import ScanOptions, ScanResult, discover
from continuity_ledger.domain.models import MediaGroup, Stream
from continuity_ledger.infrastructure.ffprobe import infer_signs
from continuity_ledger.reports.tables import episode_range
from tests.conftest import audio, media, sub

SHOW = "Example Show (2020)"


def ep(season, n, dub=True):
    tracks = [audio("jpn", default=True)] + ([audio("eng")] if dub else []) + [sub("eng", default=True)]
    return media(f"Example Show - S{season:02d}E{n:02d}.mkv", tracks, folder=f"{SHOW}/Season {season:02d}")


def audit(files):
    scan = ScanResult(root=f"/library/{SHOW}", files=files)
    return audit_scan(scan)


def test_episodes_sort_naturally():
    files = [ep(1, n) for n in (106, 15, 2)]
    files = [media(f"Example Show - S01E{n}.mkv", f.streams, folder=f"{SHOW}/Season 01") for n, f in
             zip((106, 15, 2), files)]
    [group] = group_files(files, SHOW)
    assert [m.name for m in group.files] == ["Example Show - S01E2.mkv", "Example Show - S01E15.mkv",
                                             "Example Show - S01E106.mkv"]


def test_dub_lag_across_seasons_is_low_and_not_reported_backwards():
    # Seasons 1-2 dubbed; season 3 mixed with no common layout; season 4 not dubbed at all.
    files = [ep(1, n) for n in range(1, 11)] + [ep(2, n) for n in range(1, 11)]
    files[4] = ep(1, 5, dub=False)  # an isolated gap: high
    files += [ep(3, n, dub=n <= 2) for n in range(1, 7)] + [ep(4, n, dub=False) for n in range(1, 6)]
    issues = build_issues(audit(files))
    by = [(i.priority, i.kind, i.season, i.count) for i in issues]
    assert ("high", "missing_in_show", "Season 01", 1) in by
    assert ("low", "missing_in_show", "Season 03", 4) in by
    assert ("low", "missing_in_show", "Season 04", 5) in by
    assert not any(i.kind == "extra_track" and i.subject == "audio eng" for i in issues)
    assert all("dub may not exist" in i.note for i in issues if i.priority == "low" and i.kind == "missing_in_show")


def test_presence_baseline_when_no_layout_majority():
    def f(n, tracks):
        return media(f"e{n}.mkv", tracks)
    files = [
        f(1, [audio("jpn"), sub("eng"), sub("eng", forced=True)]),
        f(2, [audio("jpn"), sub("eng"), sub("spa")]),
        f(3, [audio("jpn"), sub("eng"), sub("fre")]),
        f(4, [audio("jpn")]),
    ]
    group = MediaGroup(key="x/Season 01", show="x", season="Season 01", how="folder", files=files)
    result = audit_group(group, AuditOptions())
    assert result.baseline_source == "tracks"
    kinds = {(d.kind, d.subject, d.file.rsplit("/", 1)[-1]) for d in result.differences}
    assert ("missing_track", "subtitle eng", "e4.mkv") in kinds
    assert ("extra_track", "subtitle spa", "e2.mkv") in kinds


def test_full_subtitle_with_fewer_lines_is_not_signs():
    formatted = Stream(index=2, type="subtitle", codec="ass", language="eng", frames=1650)
    plain = Stream(index=3, type="subtitle", codec="ass", language="eng", frames=300)
    infer_signs([formatted, plain], duration=1440)
    assert plain.role == "main"


def test_external_subtitle_has_its_own_identity():
    embedded = sub("eng")
    external = sub("eng")
    external.external = True
    keys = list(assign_file(media("e1.mkv", [embedded, external])))
    assert keys == ["subtitle:eng:main:1", "subtitle:eng:main+ext:1"]


def test_short_segments_are_not_truncated_files():
    files = [media(f"e{n}.mkv", [audio("jpn")]) for n in range(10)]
    for n, f in enumerate(files):
        f.duration = [480, 180, 300, 480, 120, 480, 240, 480, 300, 480][n]
    group = MediaGroup(key="x/Season 01", show="x", season="Season 01", how="season", files=files)
    assert not [d for d in audit_group(group, AuditOptions()).differences if d.kind == "duration_short"]
    group.season = "Specials"
    for f in files:
        f.duration = 1400
    files[3].duration = 200
    assert not [d for d in audit_group(group, AuditOptions()).differences if d.kind == "duration_short"]


def test_extras_folder_names_are_content_unless_beside_videos(tmp_path: Path):
    (tmp_path / "Shorts").mkdir()
    (tmp_path / "Shorts" / "A Short.mkv").write_bytes(b"x")
    movie = tmp_path / "Example Movie (2001)"
    (movie / "Featurettes").mkdir(parents=True)
    (movie / "Example Movie (2001).mkv").write_bytes(b"x")
    (movie / "Featurettes" / "Making Of.mkv").write_bytes(b"x")
    skipped: list[str] = []
    names = sorted(p.name for p in discover(tmp_path, ScanOptions(), skipped))
    assert names == ["A Short.mkv", "Example Movie (2001).mkv"]
    assert skipped == ["Example Movie (2001)/Featurettes"]


def test_episode_range_shows_gaps():
    assert episode_range(["S01E01", "S01E02", "S01E03"]) == "S01E01 to S01E03"
    assert episode_range(["S00E28", "S00E29", "S00E31", "S00E32"]) == "S00E28, E29, E31, E32"
    assert episode_range(["S01E59", "S01E60-E61", "S01E62"]) == "S01E59 to S01E62"
    assert episode_range([f"S01E{n:02d}" for n in range(1, 20) if n != 7]) == "S01E01 to S01E19 (18 of 19 episodes)"


def test_untagged_audio_where_the_show_has_english_is_low():
    files = [ep(1, n) for n in range(1, 9)]
    files[3] = media("Example Show - S01E04.mkv", [audio("jpn", default=True), audio("und"), sub("eng")],
                     folder=f"{SHOW}/Season 01")
    issues = [i for i in build_issues(audit(files)) if i.kind == "missing_in_show"]
    assert {(i.priority, i.subject, i.actual) for i in issues} == {("low", "audio eng", "untagged audio instead")}


def test_missing_additional_subtitle_languages_are_medium():
    def f(n, extra):
        return media(f"e{n}.mkv", [audio("jpn"), sub("eng")] + [sub(x) for x in extra])
    files = [f(1, ["ger", "spa"]), f(2, ["ger"]), f(3, ["ger", "ita"]), f(4, ["fre"])]
    group = MediaGroup(key="x/Season 01", show="x", season="Season 01", how="folder", files=files)
    from continuity_ledger.domain.models import AuditResult
    issues = build_issues(AuditResult(root="/x", groups=[audit_group(group, AuditOptions())]))
    assert {(i.priority, i.subject) for i in issues if i.kind == "missing_track"} == {("medium", "subtitle ger")}


def test_norwegian_bokmal_tag_matches_norwegian_title():
    files = [media(f"e{i}.mkv", [audio("jpn"), sub("nob", title="Norwegian")]) for i in range(3)]
    group = MediaGroup(key="x/Season 01", show="x", season="Season 01", how="season", files=files)
    assert not [d for d in audit_group(group, AuditOptions()).differences if d.kind == "language_title_conflict"]


def test_range_ends_on_a_single_episode():
    assert episode_range(["S05E16", "S05E17-E19"]) == "S05E16 to S05E19"


def test_untagged_vs_tagged_audio_in_a_season_is_low():
    files = [media(f"e{i}.mkv", [audio("und")]) for i in range(4)] + [media("e9.mkv", [audio("eng")])]
    group = MediaGroup(key="x/Shorts 1930", show="x", season="", how="folder", files=files)
    from continuity_ledger.domain.models import AuditResult
    issues = build_issues(AuditResult(root="/x", groups=[audit_group(group, AuditOptions())]))
    assert {(i.priority, i.kind, i.actual) for i in issues} >= {("low", "missing_track", "tagged audio instead")}
    assert not [i for i in issues if i.priority == "high"]
