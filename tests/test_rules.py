"""Audit rules: presets, scopes, equivalences, requirements and summaries. Invented titles only."""

from __future__ import annotations

import pytest

from continuity_ledger.application.audit import AuditOptions, audit_group, audit_scan
from continuity_ledger.application.issues import build_issues
from continuity_ledger.application.rules import (
    CHECKS, FAMILIES, RuleSet, RulesError, dump_rules, parse_rules, preset_rules,
)
from continuity_ledger.application.scan import ScanResult
from continuity_ledger.cli.main import main
from continuity_ledger.domain.models import MediaGroup, Stream
from tests.conftest import audio, media, sub

SHOW = "Example Show (2020)"
STANDARD = AuditOptions(rules=preset_rules("standard"))


def group_of(*files, season="Season 01", show=SHOW):
    return MediaGroup(key=f"{show}/{season}", show=show, season=season, how="season", files=list(files))


def ep(n, tracks, folder=f"{SHOW}/Season 01"):
    return media(f"Example Show - S01E{n:02d}.mkv", tracks, folder=folder)


def found(audit):
    return sorted((d.file.rsplit("/", 1)[-1], d.rule, d.priority) for d in audit.differences)


def opts(text: str) -> AuditOptions:
    return AuditOptions(rules=parse_rules(text, "rules.toml"))


# ------------------------------------------------------------------ registry and strict preset


def test_every_check_has_a_family_and_valid_levels():
    for check in CHECKS.values():
        assert check.id in FAMILIES[check.family]
        assert check.strict in ("critical", "high", "medium", "low", "off")
        assert check.standard in ("critical", "high", "medium", "low", "off")


def test_strict_is_the_default_and_keeps_every_difference():
    files = [ep(n, [audio("eng", channels=6), sub("eng")]) for n in (1, 2, 3)]
    files[2].streams[1].channels = 2
    files[2].streams[1].channel_layout = "stereo"
    files[1].streams[0].bit_depth = 10
    audit = audit_group(group_of(*files), AuditOptions())
    assert found(audit) == [("Example Show - S01E02.mkv", "video_bit_depth", "medium"),
                            ("Example Show - S01E03.mkv", "channels_fewer", "high")]
    assert {d.rule_source for d in audit.differences} == {"preset:strict"}


# ------------------------------------------------------------------ priorities and scopes


def test_channel_drop_can_be_demoted_for_a_library_and_turned_off_for_a_show():
    def files(show=SHOW):
        out = [media(f"E{n}.mkv", [audio("eng", channels=6)], folder=f"{show}/Season 01") for n in (1, 2, 3)]
        out[2].streams[1].channels = 2
        return out

    text = """
        preset = "standard"
        [libraries."/x".checks]
        channels_differs = "low"
        [shows."Other Show (2001)".checks]
        channels_fewer = "off"
    """
    audit = audit_group(group_of(*files()), opts(text))
    [d] = audit.differences
    assert (d.rule, d.priority, d.rule_source) == ("channels_fewer", "low", "library:/x")
    other = "Other Show (2001)"
    assert audit_group(group_of(*files(other), show=other), opts(text)).differences == []


def test_specific_check_beats_its_family_in_the_same_scope():
    rules = parse_rules('[checks]\nchannels_differs = "off"\nchannels_fewer = "medium"\n')
    eff = rules.effective("/x/a.mkv", SHOW)
    assert eff.priority("channels_fewer") == ("medium", "global")
    assert eff.priority("channels_more")[0] == "off"


def test_longest_library_prefix_wins_and_show_ids_are_optional():
    rules = parse_rules("""
        [libraries."/media".checks]
        audio_codec = "low"
        [libraries."/media/anime".checks]
        audio_codec = "off"
        [shows."Example Show".checks]
        audio_order = "high"
    """)
    eff = rules.effective("/media/anime/Example Show [tvdb-123]/Season 01/a.mkv", "Example Show [tvdb-123]")
    assert eff.priority("audio_codec") == ("off", "library:/media/anime")
    assert eff.priority("audio_order") == ("high", "show:Example Show")
    assert rules.effective("/media/animation/a.mkv").priority("audio_codec") == ("low", "library:/media")


# ------------------------------------------------------------------ validation and writing


@pytest.mark.parametrize("text, line, words", [
    ('preset = "standard"\n[checks]\nchanels_differs = "low"\n', 3, "unknown check"),
    ('[checks]\naudio_codec = "loud"\n', 2, "priority must be"),
    ('[tolerances]\n\nresolution_pct = "ten"\n', 3, "number"),
    ('[equivalent]\nsubtitle_codec = "same"\n', 2, "must be one of"),
    ('[[require]]\nsubtitle = "english"\nwhen = "no-audio:eng"\n', 2, "unknown language"),
    ('[[require]]\nsubtitle = "eng"\nwhen = "sometimes"\n', 3, "require when"),
    ('[shows."Example Show (2020)"]\nignore = "yes"\n', 2, "ignore must be"),
    ('[shows]\n"Example Show (2020)" = { ignor = true }\n', 2, "unknown setting"),
    ('colour = "blue"\n', 1, "unknown setting"),
    ('preset = "relaxed"\n', 1, "unknown preset"),
])
def test_rules_file_errors_name_the_line(text, line, words):
    with pytest.raises(RulesError) as info:
        parse_rules(text, "rules.toml")
    assert info.value.line == line
    assert words in str(info.value)
    assert str(info.value).startswith(f"rules.toml:{line}: ")


def test_dump_and_parse_round_trip():
    text = """
        preset = "standard"
        [checks]
        file_size = "medium"
        [tolerances]
        resolution_pct = 5
        [equivalent]
        channels_when_same_language = true
        [groups]
        specials = "audio"
        [[require]]
        subtitle = "eng"
        when = "no-audio:eng"
        priority = "high"
        [libraries."/media/anime".checks]
        channels_differs = "low"
        [shows."Example Show (2020)"]
        ignore = true
        reason = "only a damaged release exists"
    """
    rules = parse_rules(text)
    again = parse_rules(dump_rules(rules))
    assert again == rules


def test_with_override_and_with_ignored_return_copies():
    base = preset_rules("standard")
    changed = base.with_override("show:Example Show (2020)", "channels_fewer", "low")
    assert base.shows == {}
    assert changed.effective("/x", SHOW).priority("channels_fewer") == ("low", "show:Example Show (2020)")
    ignored = changed.with_ignored(SHOW, reason="bad source")
    assert ignored.effective("/x", SHOW).ignored == (True, "bad source", "show:Example Show (2020)")
    with pytest.raises(RulesError):
        base.with_override("global", "no_such_check", "low")


# ------------------------------------------------------------------ standard preset equivalences


def test_sdh_and_external_subtitles_count_as_the_language():
    plain = [ep(n, [audio("eng"), sub("eng")]) for n in (1, 2, 3)]
    sdh = ep(4, [audio("eng"), sub("eng", title="SDH")])
    ext = ep(5, [audio("eng")])
    ext.streams.append(Stream(index=9, type="subtitle", codec="subrip", language="eng", external=True))
    strict = audit_group(group_of(*plain, sdh, ext), AuditOptions())
    assert {d.rule for d in strict.differences} >= {"missing_subtitle", "extra_subtitle"}
    standard = audit_group(group_of(*plain, sdh, ext), STANDARD)
    assert standard.differences == []


def test_commentary_does_not_count_and_does_not_break_the_baseline():
    files = [ep(n, [audio("eng"), audio("eng", title="Director's Commentary")]) for n in (1, 2)]
    files += [ep(n, [audio("eng")]) for n in (3, 4, 5)]
    assert audit_group(group_of(*files), STANDARD).differences == []
    assert audit_group(group_of(*files), AuditOptions()).differences


def test_untagged_audio_is_one_low_finding():
    files = [ep(n, [audio("eng", default=True)]) for n in (1, 2, 3)] + [ep(4, [audio("und", default=True)])]
    strict = audit_group(group_of(*files), AuditOptions())
    assert len(strict.differences) == 3  # missing eng, extra und, different default
    [d] = audit_group(group_of(*files), STANDARD).differences
    assert (d.rule, d.priority, d.actual) == ("audio_untagged", "low", "untagged audio instead")


def test_resolution_within_tolerance_and_subtitle_format_family():
    files = []
    for n, (width, codec) in enumerate([(720, "ass"), (720, "ass"), (704, "subrip"), (720, "ass")], 1):
        f = ep(n, [audio("eng"), sub("eng")])
        f.streams[0].width, f.streams[0].height = width, 480
        f.streams[2].codec = codec
        files.append(f)
    strict = audit_group(group_of(*files), AuditOptions())
    assert {d.rule for d in strict.differences} == {"video_resolution", "subtitle_codec"}
    assert audit_group(group_of(*files), STANDARD).differences == []
    files[2].streams[0].width, files[2].streams[0].height = 1280, 720
    files[2].streams[2].codec = "hdmv_pgs_subtitle"
    # Two release differences in one file: folded into one line.
    [d] = audit_group(group_of(*files), STANDARD).differences
    assert d.kind == "release_differs"
    assert d.actual == "subtitle eng codec: hdmv_pgs_subtitle; video resolution: 1280x720 (720p)"
    assert d.priority == "medium"


def test_audio_codec_and_layout_variants_with_the_same_channel_count():
    files = [ep(n, [audio("eng", codec="eac3", channels=6)]) for n in (1, 2, 3)]
    for f in files:
        f.streams[1].channel_layout = "5.1(side)"
    files[2].streams[1].codec, files[2].streams[1].channel_layout = "ac3", "5.1"
    assert {d.rule for d in audit_group(group_of(*files), AuditOptions()).differences} == {
        "audio_codec", "channels_fewer"}
    assert audit_group(group_of(*files), STANDARD).differences == []


def test_ignoring_channels_entirely():
    files = [ep(n, [audio("eng", channels=6)]) for n in (1, 2, 3)]
    files[2].streams[1].channels = 2
    text = 'preset = "standard"\n[equivalent]\nchannels_when_same_language = true\n'
    assert audit_group(group_of(*files), opts(text)).differences == []


# ------------------------------------------------------------------ requirements, sizes, ignoring


def test_english_subtitle_required_only_without_english_audio():
    text = '[[require]]\nsubtitle = "eng"\nwhen = "no-audio:eng"\npriority = "high"\n'
    files = [media("A (2001).mkv", [audio("eng")], folder="A (2001)"),
             media("B (2002).mkv", [audio("fre")], folder="B (2002)"),
             media("C (2003).mkv", [audio("fre"), sub("eng", title="SDH")], folder="C (2003)"),
             media("D (2004).mkv", [audio("fre"), sub("eng", forced=True)], folder="D (2004)")]
    result = audit_scan(ScanResult(root="/x/movies", files=files), opts(text))
    flagged = sorted(d.file for a in result.groups for d in a.differences)
    assert flagged == ["B (2002)/B (2002).mkv", "D (2004)/D (2004).mkv"]
    d = next(d for a in result.groups for d in a.differences)
    assert (d.kind, d.rule, d.baseline, d.priority) == (
        "required_missing", "require:subtitle=eng when no-audio:eng", "required without eng audio", "high")


def test_unusual_file_size_per_minute():
    files = [ep(n, [audio("eng")]) for n in (1, 2, 3, 4)]
    for f in files:
        f.duration, f.size = 1200, 600 * 1024 * 1024
    files[3].size = 100 * 1024 * 1024
    assert audit_group(group_of(*files), AuditOptions()).differences == []  # off in strict
    [d] = audit_group(group_of(*files), STANDARD).differences
    assert (d.rule, d.priority, d.actual) == ("file_size", "low", "5.0 MB per minute")


def test_a_show_known_to_be_bad_reports_nothing():
    files = [ep(n, [audio("eng")]) for n in (1, 2, 3)] + [ep(4, [audio("fre")])]
    text = f'[shows."{SHOW}"]\nignore = true\nreason = "no better release exists"\n'
    audit = audit_group(group_of(*files), opts(text))
    assert audit.differences == []
    assert audit.ignored == "ignored (no better release exists)"


def test_specials_can_be_ignored_or_limited_to_audio():
    folder = f"{SHOW}/Specials"
    files = [ep(n, [audio("jpn"), audio("eng"), sub("eng")], folder=folder) for n in (1, 2, 3)]
    files.append(ep(4, [audio("jpn")], folder=folder))
    group = group_of(*files, season="Specials")
    assert audit_group(group, STANDARD).differences == []
    audio_only = audit_group(group, opts('[groups]\nspecials = "audio"\n'))
    assert {d.rule for d in audio_only.differences} == {"missing_audio"}
    assert {d.rule for d in audit_group(group, AuditOptions()).differences} == {"missing_audio",
                                                                                "missing_subtitle"}


def test_extras_folders_are_ignored_in_standard():
    folder = f"{SHOW}/Featurettes"
    files = [ep(n, [audio("eng")], folder=folder) for n in (1, 2, 3)] + [ep(4, [audio("fre")], folder=folder)]
    group = MediaGroup(key=folder, show=SHOW, season="", how="folder", files=files)
    assert audit_group(group, STANDARD).differences == []
    assert audit_group(group, AuditOptions()).differences


# ------------------------------------------------------------------ issues


def test_groups_where_most_files_differ_become_one_issue():
    files = [ep(n, [audio("eng"), sub(lang)]) for n, lang in enumerate(["eng", "fre", "ger", "spa", "ita"], 1)]
    for i, f in enumerate(files):
        f.streams[0].codec = ["h264", "hevc", "mpeg4", "av1", "vp9"][i]
    text = 'preset = "standard"\n[checks]\nextra_subtitle = "low"\nmissing_subtitle = "low"\n'
    result = audit_scan(ScanResult(root=f"/x/{SHOW}", files=files), opts(text))
    issues = build_issues(result)
    assert [i.kind for i in issues] == ["group_varies"]
    assert issues[0].count == 5 and issues[0].rule == "group_varies"


def test_recent_episodes_without_the_dub_follow_the_rules():
    files = [ep(n, [audio("jpn"), audio("eng")]) for n in range(1, 6)] + [ep(n, [audio("jpn")]) for n in (6, 7)]
    strict = build_issues(audit_scan(ScanResult(root=f"/x/{SHOW}", files=files)))
    assert [(i.rule, i.priority) for i in strict] == [("dub_not_yet", "low")]
    standard = build_issues(audit_scan(ScanResult(root=f"/x/{SHOW}", files=files), STANDARD))
    assert standard == []


# ------------------------------------------------------------------ CLI


def test_cli_rules_check_show_and_list(tmp_path, capsys):
    path = tmp_path / "rules.toml"
    path.write_text('preset = "standard"\n[libraries."/media/anime".checks]\nchannels_differs = "low"\n')
    assert main(["rules", "--rules", str(path), "--check"]) == 0
    assert "OK (preset standard)" in capsys.readouterr().out
    assert main(["rules", "--rules", str(path), "--show", "/media/anime/Example Show (2020)/Season 01"]) == 0
    out = capsys.readouterr().out
    assert "folder name 'Example Show (2020)'" in out
    assert "channels_fewer               low      [library:/media/anime]" in out
    assert main(["rules", "--preset", "strict", "--rules", str(tmp_path / "none.toml")]) == 2
    assert main(["rules", "--preset", "strict"]) == 0
    assert "channels_fewer" in capsys.readouterr().out
    path.write_text('[checks]\nchanels = "low"\n')
    assert main(["rules", "--rules", str(path), "--check"]) == 2
    assert f"{path}:2: unknown check 'chanels'" in capsys.readouterr().err


def test_rule_fields_are_in_the_json_report(tmp_path):
    import json
    from continuity_ledger.reports.text import write_json
    files = [ep(n, [audio("eng", channels=6)]) for n in (1, 2, 3)]
    files[2].streams[1].channels = 2
    result = audit_scan(ScanResult(root=f"/x/{SHOW}", files=files), STANDARD)
    data = json.loads(write_json(result, tmp_path / "a.json").read_text())
    [d] = data["groups"][0]["differences"]
    assert (d["rule"], d["rule_source"], d["priority"]) == ("channels_fewer", "preset:standard", "high")
    assert data["options"]["rules"]["preset"] == "standard"


def test_ruleset_default_is_strict():
    assert RuleSet().preset == "strict"


# ------------------------------------------------------------------ tuning from a real-library trial


def test_resolution_class_change_within_a_class_is_minor():
    files = [ep(n, [audio("eng")]) for n in (1, 2, 3)]
    files[2].streams[0].width, files[2].streams[0].height = 1440, 1080
    [d] = audit_group(group_of(*files), STANDARD).differences
    assert (d.rule, d.priority) == ("video_resolution_minor", "low")
    [d] = audit_group(group_of(*files), AuditOptions()).differences
    assert (d.rule, d.priority) == ("video_resolution", "medium")


def test_channel_drops_on_a_dub_and_to_mono_rank_lower():
    files = [ep(n, [audio("jpn", default=True, channels=6), audio("eng", channels=6)]) for n in (1, 2, 3)]
    files[2].streams[2].channels = 2
    [d] = audit_group(group_of(*files), STANDARD).differences
    assert (d.rule, d.priority) == ("channels_fewer_dub", "low")
    files[2].streams[1].channels = 2
    assert sorted((d.rule, d.priority) for d in audit_group(group_of(*files), STANDARD).differences) == [
        ("channels_fewer", "high"), ("channels_fewer_dub", "low")]
    mono = [ep(n, [audio("eng", channels=2)]) for n in (1, 2, 3)]
    mono[2].streams[1].channels = 1
    [d] = audit_group(group_of(*mono), STANDARD).differences
    assert (d.rule, d.priority) == ("channels_mono", "medium")
    assert audit_group(group_of(*mono), AuditOptions()).differences[0].priority == "high"


def test_forced_or_signs_subtitle_does_not_replace_a_full_one():
    files = [ep(n, [audio("jpn"), sub("eng")]) for n in (1, 2, 3)] + [ep(4, [audio("jpn"), sub("eng", forced=True)])]
    rules = {d.rule for d in audit_group(group_of(*files), STANDARD).differences}
    assert "missing_subtitle" in rules


def test_signs_title_conflict_is_low():
    files = [ep(n, [audio("jpn"), sub("jpn", title="English Signs & Songs")]) for n in (1, 2, 3)]
    assert {(d.rule, d.priority) for d in audit_group(group_of(*files), STANDARD).differences} == {
        ("language_title_conflict_signs", "low")}


def _show(seasons):
    files = []
    for season, (count, langs) in enumerate(seasons, 1):
        folder = f"{SHOW}/Season {season:02d}"
        for n in range(1, count + 1):
            tracks = [audio(lang) for lang in langs(n)]
            files.append(media(f"Example Show - S{season:02d}E{n:02d}.mkv", tracks, folder=folder))
    return audit_scan(ScanResult(root=f"/x/{SHOW}", files=files), STANDARD)


def test_a_one_episode_season_keeps_its_show_wide_finding():
    result = _show([(4, lambda n: ["jpn", "eng"]), (1, lambda n: ["jpn"]), (4, lambda n: ["jpn", "eng"])])
    rules = [(d.rule, d.priority) for a in result.groups for d in a.differences]
    assert rules == [("missing_audio_show", "high")]


def test_a_language_only_part_of_the_show_has_is_medium():
    # eng in 9 of 13 episodes (69%), missing in the middle season: medium; jpn everywhere.
    result = _show([(5, lambda n: ["jpn", "eng"]), (4, lambda n: ["jpn"]), (4, lambda n: ["jpn", "eng"])])
    found_rules = {(d.rule, d.priority) for a in result.groups for d in a.differences}
    assert ("missing_audio_show_partial", "medium") in found_rules


def test_latest_episodes_follow_episode_numbers_not_name_order():
    folder = f"{SHOW}/Season 01"
    names = ["Example Show (2020) - S01E01.mkv", "Example Show (2020) - S01E02.mkv",
             "Example Show - S01E03.mkv", "Example Show - S01E04.mkv", "Example Show - S01E05.mkv"]
    # The first two episodes lack the dub; by name they sort last, but they are not the latest.
    files = [media(n, [audio("jpn")] if i < 2 else [audio("jpn"), audio("eng")], folder=folder)
             for i, n in enumerate(names)]
    group = MediaGroup(key=folder, show=SHOW, season="Season 01", how="season",
                       files=sorted(files, key=lambda m: m.name, reverse=True))
    audit = audit_group(group, STANDARD)
    from continuity_ledger.application.issues import _issues_for_group
    issues = _issues_for_group(audit)
    # The names also change pattern (the year is dropped), a separate low finding.
    assert [(i.rule, i.priority) for i in issues if i.rule != "name_pattern"] == [("missing_audio", "high")]


def test_require_counts_untagged_audio_as_the_condition_language():
    rules = parse_rules('[[require]]\nsubtitle = "eng"\nwhen = "no-audio:eng"\n')
    assert rules.global_.require[0].untagged == "eng"
    files = [media("A (2001).mkv", [audio("und")], folder="A (2001)")]
    result = audit_scan(ScanResult(root="/x/movies", files=files), AuditOptions(rules=rules))
    assert [d for a in result.groups for d in a.differences] == []


def test_relative_library_folder_is_an_error():
    with pytest.raises(RulesError, match="full folder path"):
        parse_rules('[libraries."media/anime".checks]\naudio_codec = "low"\n')


def test_missing_third_language_is_medium_but_the_dual_audio_dub_stays_high():
    langs = ["eng", "fre", "ger"]
    files = [ep(n, [audio(lang, default=lang == "eng") for lang in langs]) for n in (1, 2, 3, 4)]
    files[2].streams = [s for s in files[2].streams if s.language != "ger"]
    files[3].streams = [s for s in files[3].streams if s.language != "fre"]
    got = sorted((d.file[-7:], d.rule, d.priority) for d in audit_group(group_of(*files), STANDARD).differences)
    assert got == [("E03.mkv", "missing_audio_additional", "medium"), ("E04.mkv", "missing_audio", "high")]


def test_untagged_main_track_and_tagged_track_are_both_main():
    files = [ep(n, [audio("und", default=True)]) for n in (1, 2, 3)] + [ep(n, [audio("eng")]) for n in (4, 5)]
    files += [ep(6, [audio("eng", channels=1)])]
    for f in files[3:]:
        f.streams[1].channels = f.streams[1].channels or 2
    rules = {d.rule for d in audit_group(group_of(*files), STANDARD).differences}
    assert "channels_fewer_dub" not in rules


def test_1280x960_counts_as_1080p_class():
    from continuity_ledger.application.audit import resolution_tier
    assert resolution_tier("1280x960") == "1080p"
    assert resolution_tier("1280x720") == "720p"
    assert resolution_tier("720x480") == "SD"


def test_audio_requirement_counts_untagged_as_the_required_language():
    rules = parse_rules('[[require]]\naudio = "eng"\npriority = "medium"\n')
    assert rules.global_.require[0].untagged == "eng"


def test_hidden_checks_are_kept_apart_and_never_saved():
    files = []
    for n, (width, codec) in enumerate([(720, "ass"), (720, "ass"), (1280, "hdmv_pgs_subtitle"), (720, "ass")], 1):
        f = ep(n, [audio("eng"), sub("eng")])
        f.streams[0].width, f.streams[0].height = width, 480 if width == 720 else 720
        f.streams[2].codec = codec
        files.append(f)
    [line] = audit_group(group_of(*files), STANDARD).differences
    assert line.kind == "release_differs" and line.parts == ("subtitle_codec", "video_resolution")
    # Hiding one folded check: the other is reported on its own, the hidden one is kept apart.
    hidden = STANDARD.rules.with_hidden({f"show:{SHOW}": {"subtitle_codec"}})
    audit = audit_group(group_of(*files), AuditOptions(rules=hidden))
    assert [d.rule for d in audit.differences] == ["video_resolution"]
    assert [d.rule for d in audit.hidden] == ["subtitle_codec"]
    # Another show is not affected, and hidden checks are not part of the rules file.
    other = audit_group(MediaGroup(key="Other/Season 01", show="Other", season="Season 01", how="season",
                                   files=files), AuditOptions(rules=hidden))
    assert [d.kind for d in other.differences] == ["release_differs"]
    assert "subtitle_codec" not in dump_rules(hidden) and STANDARD.rules.hidden == {}
