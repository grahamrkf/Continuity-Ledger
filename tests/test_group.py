from continuity_ledger.application.group import group_files
from tests.conftest import media


def test_season_folders_form_groups():
    files = [
        media("e1.mkv", [], "Show A (2001)/Season 01"),
        media("e2.mkv", [], "Show A (2001)/Season 01"),
        media("e1.mkv", [], "Show A (2001)/Season 02"),
        media("e1.mkv", [], "Show B/S01"),
    ]
    groups = {g.key: g for g in group_files(files, "anime")}
    assert set(groups) == {"Show A (2001)/Season 01", "Show A (2001)/Season 02", "Show B/S01"}
    assert groups["Show A (2001)/Season 01"].show == "Show A (2001)"
    assert groups["Show A (2001)/Season 01"].season == "Season 01"
    assert len(groups["Show A (2001)/Season 01"].files) == 2


def test_single_movies_become_inventory_group_and_multi_file_folders_group():
    files = [
        media("Movie One.mkv", [], "Movie One (1999)"),
        media("Movie Two.mkv", [], "Movie Two (2003)"),
        media("ep1.mkv", [], "Loose Show"),
        media("ep2.mkv", [], "Loose Show"),
    ]
    groups = {g.key: g for g in group_files(files, "movies")}
    assert groups["movies (single files)"].how == "singles"
    assert len(groups["movies (single files)"].files) == 2
    assert groups["Loose Show"].how == "folder"


def test_root_mode():
    files = [media("a.mkv", [], "x"), media("b.mkv", [], "y/Season 01")]
    groups = group_files(files, "lib", "root")
    assert len(groups) == 1 and len(groups[0].files) == 2


def test_scanning_a_season_folder_directly_keeps_show_and_season():
    files = [media("e1.mkv", [], ""), media("e2.mkv", [], "")]
    for f in files:
        f.relative_path = f.relative_path.lstrip("/")
    [group] = group_files(files, "Season 01", root_parent="Example Show (2015)")
    assert (group.key, group.show, group.season, group.how) == (
        "Example Show (2015)/Season 01", "Example Show (2015)", "Season 01", "season")


def test_display_show_drops_id_tags():
    from continuity_ledger.reports.tables import display_show
    assert display_show("Example Show (2015) [tvdb-289886]") == "Example Show (2015)"
    assert display_show("Example Movie (1999) {tmdb-42}") == "Example Movie (1999)"
    assert display_show("Plain") == "Plain"


def test_scanning_a_show_folder_keeps_show_in_key():
    files = [media("e1.mkv", [], "Season 21"), media("e2.mkv", [], "Season 21")]
    [group] = group_files(files, "Example Show (1999) [tvdb-1]")
    assert group.key == "Example Show (1999) [tvdb-1]/Season 21"
    assert group.show == "Example Show (1999) [tvdb-1]"
