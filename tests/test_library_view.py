"""Qt-free catalog viewing: read-only access, headers at each level, issues. Invented titles only."""

import hashlib
from pathlib import Path

import pytest

from continuity_ledger.application.library_view import LibraryView, default_rules
from continuity_ledger.demo import write_demo_catalog
from continuity_ledger.infrastructure.catalog import CatalogError


@pytest.fixture
def demo(tmp_path: Path) -> Path:
    return write_demo_catalog(tmp_path / "demo.sqlite")


def trees(path: Path, preset: str = "standard"):
    view = LibraryView(path)
    try:
        return {info.name: view.audit_library(info, default_rules(preset, path.parent / "none.toml"))
                for info in view.libraries()}
    finally:
        view.close()


def test_viewing_never_changes_the_catalog(demo: Path):
    before = hashlib.sha256(demo.read_bytes()).hexdigest()
    trees(demo)
    assert hashlib.sha256(demo.read_bytes()).hexdigest() == before
    assert not list(demo.parent.glob("demo.sqlite-*"))  # no journal or WAL left behind


def test_read_only_refuses_a_missing_or_foreign_file(tmp_path: Path):
    with pytest.raises(CatalogError):
        LibraryView(tmp_path / "nothing.sqlite")
    other = tmp_path / "other.sqlite"
    other.write_bytes(b"not a database at all, just some bytes" * 10)
    with pytest.raises(CatalogError):
        LibraryView(other)


def test_libraries_and_counts(demo: Path):
    view = LibraryView(demo)
    infos = {i.name: i for i in view.libraries()}
    view.close()
    assert set(infos) == {"anime", "cartoons", "movies", "shows"}
    assert infos["shows"].unreadable == 1
    assert not infos["anime"].reachable  # the demo media does not exist


def test_headers_hold_shared_values(demo: Path):
    anime = trees(demo)["anime"]
    show = next(s for s in anime.shows if s.title == "Starfall Academy (2019)")
    season1, season2 = show.groups
    # Every episode of the show shares the video and the Japanese track: the show header has them.
    assert show.shared["video:Video:1"].startswith("1080p")
    assert any(k.startswith("audio:jpn") for k in show.shared)
    # The English dub differs within season 1, so it is not shared there, but it is in season 2.
    eng = next(c.key for c in season1.columns if c.kind == "audio" and c.title == "eng")
    assert eng not in season1.shared
    assert any(c.title == "eng" and c.key in season2.shared for c in season2.columns if c.kind == "audio")
    missing = [r.episode for r in season1.rows if r.cells[eng].marked]
    assert missing == ["S01E07 - Episode 7", "S01E11 - Episode 11", "S01E12 - Episode 12"]


def test_issue_levels_follow_the_rules(demo: Path):
    standard, strict = trees(demo, "standard"), trees(demo, "strict")
    assert standard["cartoons"].counts == {"high": 2}  # 5.1 to stereo, and a much shorter episode
    assert standard["shows"].counts.get("critical") == 1  # the unreadable file
    # The commentary track is noise under standard but reported under strict.
    assert sum(strict["shows"].counts.values()) > sum(standard["shows"].counts.values())
    short = next(r for s in standard["cartoons"].shows for g in s.groups for r in g.rows if r.level
                 and r.cells["duration"].marked)
    assert short.episode.startswith("S02E06")
    issue = next(i for i in standard["cartoons"].shows[0].groups[0].issues)
    assert issue.rule and issue.rule_source


def test_split_season_shows_as_one_season_with_both_folders(demo: Path):
    anime = trees(demo)["anime"]
    lantern = next(s for s in anime.shows if s.title.startswith("Lantern Road"))
    assert [(g.title, len(g.rows)) for g in lantern.groups] == [("Season 1 + Season 01", 12)]
    kinds = {i.kind: i.count for i in lantern.groups[0].issues}
    assert kinds == {"season_split": 4, "name_pattern": 4}
