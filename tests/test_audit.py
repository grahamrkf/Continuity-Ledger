from continuity_ledger.application.audit import AuditOptions, audit_group, clear_majority
from continuity_ledger.domain.models import MediaGroup
from tests.conftest import audio, media, sub


def group_of(*files):
    return MediaGroup(key="Example Show (2020)/Season 01", show="Example Show (2020)",
                      season="Season 01", how="season", files=list(files))


def dual(name, **kw):
    return media(name, [audio("jpn", default=True), audio("eng"), sub("eng", default=True)], **kw)


def kinds(audit, name):
    return sorted(d.kind for d in audit.differences if d.file.endswith(name))


def test_clear_majority():
    assert clear_majority(["a", "a", "b"]) == "a"
    assert clear_majority(["a", "b"]) is None
    assert clear_majority(["a", "b", "c", "a"]) == "a"
    assert clear_majority([]) is None


def test_single_audio_episode_is_flagged_as_missing_track():
    single = media("e3.mkv", [audio("jpn", default=True), sub("eng", default=True)])
    audit = audit_group(group_of(dual("e1.mkv"), dual("e2.mkv"), single, dual("e4.mkv")), AuditOptions())
    assert audit.baseline_source == "majority"
    assert kinds(audit, "e3.mkv") == ["missing_track"]
    assert [d.subject for d in audit.differences] == ["audio eng"]
    for name in ("e1.mkv", "e2.mkv", "e4.mkv"):
        assert kinds(audit, name) == []


def test_codec_difference_does_not_split_track_identity():
    other = media("e3.mkv", [audio("jpn", default=True, codec="flac"), audio("eng"), sub("eng", default=True)])
    audit = audit_group(group_of(dual("e1.mkv"), dual("e2.mkv"), other), AuditOptions())
    assert len(audit.track_groups["audio"]) == 2
    assert kinds(audit, "e3.mkv") == ["codec_differs"]


def test_default_difference_is_a_fact_not_a_judgement():
    flipped = media("e3.mkv", [audio("jpn"), audio("eng", default=True), sub("eng", default=True)])
    audit = audit_group(group_of(dual("e1.mkv"), dual("e2.mkv"), flipped), AuditOptions())
    [d] = audit.differences
    assert (d.kind, d.subject, d.baseline, d.actual) == ("default_differs", "audio default", "jpn", "eng")


def test_und_is_an_ordinary_language():
    files = [media(f"e{i}.mkv", [audio("und", default=True)]) for i in range(3)]
    audit = audit_group(group_of(*files), AuditOptions())
    assert audit.differences == []
    assert audit.track_groups["audio"][0].language == "und"


def test_order_difference():
    swapped = media("e3.mkv", [audio("eng"), audio("jpn", default=True), sub("eng", default=True)])
    audit = audit_group(group_of(dual("e1.mkv"), dual("e2.mkv"), swapped), AuditOptions())
    assert kinds(audit, "e3.mkv") == ["order_differs"]


def test_tie_gives_no_baseline_and_no_presence_differences():
    single = media("e2.mkv", [audio("jpn", default=True), sub("eng", default=True)])
    audit = audit_group(group_of(dual("e1.mkv"), single), AuditOptions())
    assert audit.baseline_source == "none"
    assert audit.differences == []
    assert len(audit.layouts) == 2


def test_reference_file_overrides_majority():
    singles = [media(f"e{i}.mkv", [audio("jpn", default=True), sub("eng", default=True)]) for i in range(1, 4)]
    audit = audit_group(group_of(*singles, dual("e9.mkv")), AuditOptions(reference="e9"))
    assert audit.baseline_source == "reference"
    assert {d.file.rsplit('/', 1)[-1] for d in audit.differences} == {"e1.mkv", "e2.mkv", "e3.mkv"}


def test_commentary_and_signs_are_separate_track_groups():
    full = media("e1.mkv", [audio("eng", default=True), audio("eng", title="Director Commentary"),
                            sub("eng", title="Signs & Songs"), sub("eng", default=True)])
    audit = audit_group(group_of(full), AuditOptions())
    assert [g.label for g in audit.track_groups["audio"]] == ["eng", "eng commentary"]
    assert sorted(g.label for g in audit.track_groups["subtitle"]) == ["eng", "eng signs"]
    assert audit.baseline_source == "single"


def test_video_resolution_outlier():
    low = dual("e3.mkv")
    low.streams[0].width, low.streams[0].height = 1280, 720
    audit = audit_group(group_of(dual("e1.mkv"), dual("e2.mkv"), low), AuditOptions())
    assert [(d.kind, d.subject, d.actual) for d in audit.differences] == [
        ("video_differs", "video resolution", "1280x720")]
