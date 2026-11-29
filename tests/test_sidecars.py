from pathlib import Path

from continuity_ledger.infrastructure.sidecars import find_sidecars


def test_sidecar_naming(tmp_path: Path):
    video = tmp_path / "Example Show - S01E01.mkv"
    names = [
        "Example Show - S01E01.mkv", "Example Show - S01E01.en.srt", "Example Show - S01E01.eng.forced.srt",
        "Example Show - S01E01.English.sdh.ass", "Example Show - S01E01.srt", "Example Show - S01E01.nfo",
        "Example Show - S01E010.en.srt", "Example Show - S01E01.ja.Signs.ass",
    ]
    (tmp_path / "Example Show - S01E01.en.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nHi\n\n" * 3)
    streams = find_sidecars(video, names)
    got = [(s.language, s.role, s.codec) for s in streams]
    assert got == [
        ("eng", "sdh", "ass"), ("eng", "main", "srt"), ("eng", "forced", "srt"),
        ("jpn", "signs", "ass"), ("und", "main", "srt"),
    ]
    assert all(s.external for s in streams)
    assert streams[1].frames == 3
