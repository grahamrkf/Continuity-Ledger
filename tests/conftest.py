"""Shared fixtures. Test media is generated on the fly with FFmpeg test sources.

All show names are invented. Never add files or reports from a real library here.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from continuity_ledger.domain.models import MediaFile, Stream
from continuity_ledger.infrastructure.ffprobe import _role

needs_ffmpeg = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="ffmpeg/ffprobe not installed"
)

SRT = "1\n00:00:00,000 --> 00:00:00,900\nHello\n"


def make_mkv(path: Path, audio: list[dict], subs: list[dict], size: str = "64x64") -> Path:
    """Write a tiny MKV. audio/subs entries: {"lang", "title", "default", "forced", "codec"}."""
    path.parent.mkdir(parents=True, exist_ok=True)
    srt = path.parent / ".fixture.srt"
    srt.write_text(SRT)
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size={size}:rate=5:duration=1"]
    for i, _ in enumerate(audio):
        cmd += ["-f", "lavfi", "-i", f"sine=frequency={300 + 100 * i}:duration=1"]
    for _ in subs:
        cmd += ["-i", str(srt)]
    cmd += ["-map", "0:v"]
    for i in range(len(audio)):
        cmd += ["-map", f"{1 + i}:a"]
    for i in range(len(subs)):
        cmd += ["-map", f"{1 + len(audio) + i}:s"]
    cmd += ["-c:v", "mpeg4", "-c:s", "srt"]
    for i, track in enumerate(audio):
        cmd += [f"-c:a:{i}", track.get("codec", "mp2"), f"-ac:a:{i}", str(track.get("channels", 2))]
    for kind, tracks in (("a", audio), ("s", subs)):
        for i, track in enumerate(tracks):
            cmd += [f"-metadata:s:{kind}:{i}", f"language={track.get('lang', '')}"]
            if track.get("title"):
                cmd += [f"-metadata:s:{kind}:{i}", f"title={track['title']}"]
            flags = [f for f in ("default", "forced") if track.get(f)]
            cmd += [f"-disposition:{kind}:{i}", "+".join(flags) if flags else "0"]
    cmd.append(str(path))
    subprocess.run(cmd, check=True)
    srt.unlink()
    return path


@pytest.fixture
def example_season(tmp_path: Path) -> Path:
    """A season where episode 3 is missing the English dub and episode 4 has a different default."""
    root = tmp_path / "library"
    season = root / "Example Show (2020)" / "Season 01"
    dual = [{"lang": "jpn", "default": True}, {"lang": "eng"}]
    subs = [{"lang": "eng", "title": "Signs & Songs"}, {"lang": "eng", "title": "Full", "default": True}]
    make_mkv(season / "Example Show - S01E01.mkv", dual, subs)
    make_mkv(season / "Example Show - S01E02.mkv", dual, subs)
    make_mkv(season / "Example Show - S01E03.mkv", [{"lang": "jpn", "default": True}], subs)
    make_mkv(season / "Example Show - S01E04.mkv", [{"lang": "jpn"}, {"lang": "eng", "default": True}], subs)
    make_mkv(season / "Example Show - S01E05.mkv", dual, subs)
    return root


def media(name: str, streams: list[Stream], folder: str = "Example Show (2020)/Season 01") -> MediaFile:
    m = MediaFile(path=f"/x/{folder}/{name}", relative_path=f"{folder}/{name}", size=1, mtime=0.0)
    m.streams = [Stream(index=0, type="video", codec="h264", width=1920, height=1080, hdr="SDR", bit_depth=8)]
    for i, s in enumerate(streams, 1):
        s.index = i
        m.streams.append(s)
    return m


def audio(lang: str, default: bool = False, codec: str = "aac", channels: int = 2, title: str | None = None) -> Stream:
    s = Stream(index=0, type="audio", codec=codec, language=lang, channels=channels,
               default=default, title=title)
    s.role = _role(s)
    return s


def sub(lang: str, default: bool = False, title: str | None = None, forced: bool = False) -> Stream:
    s = Stream(index=0, type="subtitle", codec="ass", language=lang, default=default, title=title, forced=forced)
    s.role = _role(s)
    return s
