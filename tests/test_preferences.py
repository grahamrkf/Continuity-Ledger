"""Optional language profiles. Invented titles only."""

from pathlib import Path

import pytest

from continuity_ledger.application.audit import AuditOptions, audit_scan
from continuity_ledger.application.issues import build_issues
from continuity_ledger.application.preferences import (
    ProfileError, ProfileSet, language_status, load_profiles, make_profile, profile_from_prefer,
)
from continuity_ledger.application.scan import ScanResult
from tests.conftest import audio, media, sub

ANIME = make_profile("anime", {"primary": "jpn", "secondary": ["eng"]})
ENGLISH = make_profile("english", {"primary": "eng", "default": "eng", "untagged": "eng"})


def run(files, profiles):
    scan = ScanResult(root="/library/anime/Example Show (2020)", files=files)
    return audit_scan(scan, AuditOptions(profiles=profiles))


def ep(n, tracks):
    return media(f"Example Show - S01E{n:02d}.mkv", tracks)


def test_anime_statuses():
    assert language_status(ep(1, [audio("jpn"), audio("eng")]), ANIME) == "dual"
    assert language_status(ep(1, [audio("jpn")]), ANIME) == "jpn only"
    assert language_status(ep(1, [audio("eng")]), ANIME) == "eng only"
    assert language_status(ep(1, [audio("ger")]), ANIME) == "no jpn"


def test_dub_only_is_high_and_japanese_only_is_not_an_issue():
    files = [ep(1, [audio("jpn"), audio("eng")]), ep(2, [audio("jpn")]), ep(3, [audio("eng")])]
    result = run(files, ProfileSet(forced=ANIME))
    prefs = [i for i in build_issues(result) if i.kind.startswith("pref_")]
    assert [(i.priority, i.actual, i.count) for i in prefs] == [("high", "eng only", 1)]
    assert list(result.groups[0].language_status.values()) == ["dual", "jpn only", "eng only"]


def test_english_profile_checks_presence_and_default():
    files = [ep(1, [audio("eng", default=True)]), ep(2, [audio("jpn", default=True), audio("eng")]),
             ep(3, [audio("jpn", default=True)]), ep(4, [audio("und", default=True)])]
    kinds = {(i.kind, i.priority, i.files[0].rsplit("/", 1)[-1][-10:]) for i in build_issues(run(files, ProfileSet(forced=ENGLISH)))
             if i.kind.startswith("pref_")}
    assert kinds == {("pref_default", "medium", "S01E02.mkv"), ("pref_missing_audio", "high", "S01E03.mkv")}


def test_no_profile_keeps_the_audit_neutral():
    files = [ep(n, [audio("jpn")]) for n in range(1, 4)]
    result = run(files, None)
    assert not result.groups[0].language_status
    assert not [d for d in result.groups[0].differences if d.kind.startswith("pref_")]


def test_profiles_file_libraries_and_show_overrides(tmp_path: Path):
    path = tmp_path / "profiles.toml"
    path.write_text(Path("profiles.example.toml").read_text())
    profiles = load_profiles(path)
    donghua = media("Example Donghua - S01E01.mkv", [audio("chi")], folder="Example Donghua (2020) [tvdb-1]/Season 01")
    donghua.path = "/media/anime/" + donghua.relative_path
    chosen = profiles.for_file(donghua, "Example Donghua (2020) [tvdb-1]")
    assert (chosen.primary, chosen.secondary) == ("chi", ("eng",))
    cartoon = media("x.mkv", [audio("eng")])
    cartoon.path = "/media/cartoons/Example/x.mkv"
    assert profiles.for_file(cartoon, "Example").name == "english"
    other = media("x.mkv", [audio("eng")])
    other.path = "/elsewhere/x.mkv"
    assert profiles.for_file(other, "Example") is None


def test_bad_profiles_are_reported(tmp_path: Path):
    path = tmp_path / "p.toml"
    path.write_text('[profiles.a]\nsecondary = ["eng"]\n')
    with pytest.raises(ProfileError):
        load_profiles(path)
    with pytest.raises(ProfileError):
        profile_from_prefer(" , ")
    assert profile_from_prefer("ja,en").primary == "jpn"


def test_untagged_only_audio_is_low_and_other_language_is_high():
    profile = profile_from_prefer("eng")
    files = [ep(1, [audio("eng")]), ep(2, [audio("und")]), ep(3, [audio("dut")])]
    result = run(files, ProfileSet(forced=profile))
    assert list(result.groups[0].language_status.values()) == ["ok", "untagged", "no eng"]
    prefs = {(i.priority, i.actual) for i in build_issues(result) if i.kind.startswith("pref_")}
    assert prefs == {("low", "untagged audio"), ("high", "dut")}


def test_expect_default_with_prefer():
    profile = profile_from_prefer("jpn,eng", "jpn")
    files = [ep(1, [audio("jpn", default=True), audio("eng")]), ep(2, [audio("jpn"), audio("eng", default=True)])]
    prefs = [i for i in build_issues(run(files, ProfileSet(forced=profile))) if i.kind == "pref_default"]
    assert [(i.priority, i.actual, i.count) for i in prefs] == [("medium", "eng", 1)]
