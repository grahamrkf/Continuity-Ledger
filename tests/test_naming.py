from continuity_ledger.application.audit import AuditOptions, audit_scan
from continuity_ledger.application.issues import build_issues
from continuity_ledger.application.naming import name_differences, name_pattern
from continuity_ledger.application.rules import parse_rules
from continuity_ledger.application.scan import ScanResult
from continuity_ledger.domain.models import MediaGroup
from tests.conftest import audio, media

SHOW = "Example Show (2020)"


def ep(name, folder=f"{SHOW}/Season 01"):
    return media(name, [audio("jpn", default=True), audio("eng")], folder=folder)


def group(names):
    files = [ep(n) for n in names]
    return MediaGroup(key=f"{SHOW}/Season 01", show=SHOW, season="Season 01", how="season", files=files)


def sonarr(n, tags="[Bluray-1080p]"):
    return f"Example Show (2020) - S01E{n:02d} - Some Title {n} {tags}.mkv"


def test_release_tags_and_titles_are_not_part_of_the_pattern():
    names = [sonarr(1), sonarr(2, "[WEBDL-1080p][EAC3 2.0][x265]"), "Example Show (2020) - S01E03 - Part (1) [HDTV-720p].mkv",
             "Example Show (2020) - S01E04 - Night (Part 2) [Bluray-1080p].mkv"]
    assert len({name_pattern(n) for n in names}) == 1
    assert name_differences(group(names)) == []


def test_a_fansub_name_in_a_sonarr_season_is_reported():
    names = [sonarr(n) for n in range(1, 6)] + ["[Group] Reibun Shou - 06 (1080p) [ABCD1234].mkv"]
    diffs = name_differences(group(names))
    assert [d.file.rsplit("/", 1)[1] for d in diffs] == [names[-1]]
    d = diffs[0]
    assert d.kind == "name_pattern"
    assert "5 of 6 files" in d.baseline
    assert "other text before the episode number" in d.actual and "another episode number style" in d.actual


def test_dotted_scene_names_and_episode_styles():
    assert name_pattern("Example.Show.S01E05.1080p.WEB.h264-GRP.mkv").dotted
    assert name_pattern("Example Show - 1x05 - Title.mkv").marker == "1x01"
    assert name_pattern("Example Show Episode 5.mkv").marker == "E01"
    # "Show 2 - 05": the number after " - " is the episode, not the 2 in the title.
    assert name_pattern("Example Show 2 - 05 [720p].mkv").before == "example show 2"


def test_no_usual_pattern_reports_nothing():
    names = [sonarr(1), "Example.Show.S01E02.mkv", "[G] Example Show - 03.mkv", "Example Show 1x04.mkv"]
    assert name_differences(group(names)) == []


def _scan(files):
    return audit_scan(ScanResult(root="/x", files=files), AuditOptions(rules=parse_rules("preset = 'standard'")))


def test_one_season_in_two_folders_is_audited_as_one():
    files = [ep(sonarr(n), f"{SHOW}/Season 1") for n in range(1, 9)]
    files += [ep(f"Example Show (2020) - S01E{n:02d} - Some Title {n} [Bluray-1080p].mkv", f"{SHOW}/Season 01")
              for n in range(9, 13)]
    result = _scan(files)
    assert len(result.groups) == 1
    g = result.groups[0].group
    assert g.key == f"{SHOW}/Season 1" and g.folders == [f"{SHOW}/Season 1", f"{SHOW}/Season 01"]
    assert [m.name for m in g.files] == [sonarr(n) for n in range(1, 13)]  # episode order
    issues = [i for i in build_issues(result) if i.kind == "season_split"]
    assert len(issues) == 1 and issues[0].count == 4 and issues[0].priority == "low"
    assert issues[0].baseline == "Season 1 (8 files)" and issues[0].actual == "Season 01 (4 files)"


def test_different_seasons_and_shows_are_not_merged():
    files = [ep(sonarr(n), f"{SHOW}/Season 01") for n in range(1, 4)]
    files += [ep(sonarr(n), f"{SHOW}/Season 02") for n in range(1, 4)]
    files += [ep(sonarr(n), "Other Show/Season 1") for n in range(1, 4)]
    result = _scan(files)
    assert len(result.groups) == 3
    assert not [d for a in result.groups for d in a.differences if d.kind == "season_split"]


def test_checks_can_be_turned_off():
    files = [ep(sonarr(n), f"{SHOW}/Season 1") for n in range(1, 5)]
    files += [ep("[G] Other Name - 05.mkv", f"{SHOW}/Season 01")]
    rules = parse_rules("preset = 'standard'\n[checks]\nseason_split = 'off'\nname_pattern = 'off'\n")
    result = audit_scan(ScanResult(root="/x", files=files), AuditOptions(rules=rules))
    assert len(result.groups) == 1  # still audited as one season
    assert result.groups[0].differences == []
