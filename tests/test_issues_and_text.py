from continuity_ledger.application.audit import AuditOptions, audit_group
from continuity_ledger.application.issues import build_issues
from continuity_ledger.domain.languages import language_from_title
from continuity_ledger.domain.models import AuditResult, MediaGroup, Stream
from continuity_ledger.infrastructure.ffprobe import infer_signs, parse_stream
from continuity_ledger.reports.tables import informative_title, track_text
from tests.conftest import audio, media, sub


def season(files):
    return MediaGroup(key="Example Show (2020)/Season 01", show="Example Show (2020)", season="Season 01",
                      how="season", files=files)


def ep(n, dub=True):
    tracks = [audio("jpn", default=True)] + ([audio("eng")] if dub else []) + [sub("eng", default=True)]
    return media(f"Example Show - S01E{n:02d}.mkv", tracks)


def issues_for(files):
    audit = audit_group(season(files), AuditOptions())
    return build_issues(AuditResult(root="/x", groups=[audit]))


def test_run_of_missing_dub_at_end_of_season_is_one_low_issue():
    files = [ep(n) for n in range(1, 9)] + [ep(n, dub=False) for n in range(9, 13)]
    [issue] = issues_for(files)
    assert (issue.priority, issue.kind, issue.count) == ("low", "missing_track", 4)
    assert "most recent" in issue.note


def test_gap_in_the_middle_stays_high_and_runs_are_split():
    files = [ep(n, dub=n not in (3, 4, 7)) for n in range(1, 11)]
    issues = issues_for(files)
    assert [(i.priority, i.count) for i in issues] == [("high", 2), ("high", 1)]


def test_language_from_title_for_untagged_tracks():
    raw = {"index": 1, "codec_type": "audio", "codec_name": "aac", "channels": 2,
           "tags": {"title": "English"}, "disposition": {"default": 1}}
    s = parse_stream(raw)
    assert (s.language, s.language_source) == ("eng", "title")
    assert track_text(s).startswith('"English" · aac · 2.0')
    assert language_from_title("Japanese (Original)") == "jpn"
    assert language_from_title("Kaerizaki-Fansub") is None


def test_informative_title_only_when_it_adds_something():
    assert informative_title(audio("eng", title="English 5.1")) is None
    assert informative_title(sub("eng", title="English Subs")) is None
    assert informative_title(sub("eng", title="Kaerizaki-Fansub")) == "Kaerizaki-Fansub"
    assert informative_title(audio("jpn", title="English")) == "English"


def test_tag_and_title_disagree_is_reported():
    files = [media(f"e{i}.mkv", [audio("jpn", default=True, title="English" if i == 2 else None)]) for i in range(3)]
    audit = audit_group(season(files), AuditOptions())
    assert [(d.kind, d.file.rsplit("/", 1)[-1]) for d in audit.differences] == [("language_title_conflict", "e2.mkv")]


def test_small_untitled_subtitle_is_signs():
    full = Stream(index=2, type="subtitle", codec="ass", language="eng", frames=400)
    signs = Stream(index=3, type="subtitle", codec="ass", language="eng", frames=40)
    infer_signs([full, signs])
    assert (full.role, signs.role, signs.role_source) == ("main", "signs", "size")


def test_short_file_is_critical():
    files = [ep(n) for n in range(1, 5)]
    for f in files:
        f.duration = 1400.0
    files[2].duration = 300.0
    [issue] = issues_for(files)
    assert (issue.priority, issue.kind) == ("critical", "duration_short")
