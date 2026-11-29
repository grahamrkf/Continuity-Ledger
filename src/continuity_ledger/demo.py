"""A small demo catalog with invented shows, for trying the GUI and for tests.

Every title here is made up. The files do not exist; the catalog holds synthetic
ffprobe output, so it opens offline exactly like a catalog copied from a real library.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from continuity_ledger.infrastructure.catalog import SCHEMA, SCHEMA_VERSION

STAMP = "2026-01-10T12:00:00+00:00"
LATER = "2026-01-17T12:00:00+00:00"


def _video(width: int = 1920, height: int = 1080, codec: str = "hevc", pix: str = "yuv420p10le") -> dict:
    return {"codec_type": "video", "codec_name": codec, "width": width, "height": height, "pix_fmt": pix,
            "color_transfer": "bt709"}


def _audio(lang: str, default: bool = False, channels: int = 2, codec: str = "aac", title: str | None = None,
           comment: bool = False) -> dict:
    layout = {1: "mono", 2: "stereo", 6: "5.1"}.get(channels, f"{channels}ch")
    tags = {"language": lang}
    if title:
        tags["title"] = title
    return {"codec_type": "audio", "codec_name": codec, "channels": channels, "channel_layout": layout,
            "tags": tags, "disposition": {"default": int(default), "comment": int(comment)}}


def _sub(lang: str, title: str | None = None, default: bool = False, forced: bool = False,
         codec: str = "ass", frames: int = 300) -> dict:
    tags = {"language": lang, "NUMBER_OF_FRAMES": str(frames)}
    if title:
        tags["title"] = title
    return {"codec_type": "subtitle", "codec_name": codec, "tags": tags,
            "disposition": {"default": int(default), "forced": int(forced)}}


def _probe(streams: list[dict], minutes: float = 24.0) -> dict:
    for i, s in enumerate(streams):
        s["index"] = i
    return {"format": {"format_name": "matroska,webm", "duration": str(minutes * 60), "bit_rate": "3000000"},
            "streams": streams}


def _episodes(show: str, season: int, count: int, make, minutes: float = 24.0, mb: float = 700):
    """(relative path, probe, size) for each episode; ``make(n)`` returns streams or (streams, minutes)."""
    out = []
    for n in range(1, count + 1):
        made = make(n)
        streams, length = made if isinstance(made, tuple) else (made, minutes)
        name = f"{show.rsplit(' (', 1)[0]} - S{season:02d}E{n:02d} - Episode {n} [WEB-1080p].mkv"
        size = int(mb * 1024 * 1024 * length / minutes)
        out.append((f"{show}/Season {season:02d}/{name}", _probe(streams, length), size))
    return out


def _anime() -> list:
    show = "Starfall Academy (2019)"

    def s1(n):
        audio = [_audio("jpn", True), _audio("eng")]
        if n == 7 or n >= 11:
            audio = [_audio("jpn", True)]  # E07 lacks the dub; E11-E12 are not dubbed yet
        return [_video(), *audio, _sub("eng", "Signs & Songs", frames=40), _sub("eng", "Full", True, frames=320)]

    def s2(n):
        return [_video(), _audio("jpn", True), _audio("eng"), _sub("eng", "Full", True, frames=310)]

    bakery = "Moonlit Bakery (2021)"

    def b1(n):
        video = _video(1280, 720) if n == 4 else _video()
        audio = [_audio("jpn", n != 5), _audio("eng", n == 5)]
        return [video, *audio, _sub("eng", "Full", True)]

    # One season in two folders: E01-E08 in "Season 1" with the usual names, E09-E12 in
    # "Season 01" still named the way an older release group named them.
    lantern = "Lantern Road (2017)"
    split = []
    for n in range(1, 13):
        streams = _probe([_video(), _audio("jpn", True), _audio("eng"), _sub("eng", "Full", True)])
        if n <= 8:
            split.append((f"{lantern}/Season 1/Lantern Road - S01E{n:02d} - Episode {n} [Bluray-1080p].mkv",
                          streams, 900 * 1024 * 1024))
        else:
            split.append((f"{lantern}/Season 01/[Kumo] Chouchin Michi - {n:02d} (1080p).mkv",
                          streams, 900 * 1024 * 1024))

    return (_episodes(show, 1, 12, s1) + _episodes(show, 2, 6, s2) + _episodes(bakery, 1, 10, b1) + split)


def _cartoons() -> list:
    show = "Pebble & Pip (2015)"

    def s1(n):
        return [_video(codec="h264", pix="yuv420p"), _audio("eng", True, 2 if n == 3 else 6, "eac3"),
                _sub("eng", codec="subrip")]

    def s2(n):
        streams = [_video(codec="h264", pix="yuv420p"), _audio("eng", True, 6, "eac3"), _sub("eng", codec="subrip")]
        return (streams, 8.0) if n == 6 else (streams, 22.0)  # E06 is cut short

    return _episodes(show, 1, 8, s1, 22, 500) + _episodes(show, 2, 8, s2, 22, 500)


def _shows() -> list:
    show = "Harbor Lights (2008)"

    def make(season):
        def inner(n):
            audio = [_audio("eng", True, 6, "ac3")]
            if season == 2 and n == 5:
                audio.append(_audio("eng", channels=2, title="Director's Commentary", comment=True))
            return [_video(codec="h264", pix="yuv420p"), *audio, _sub("eng", codec="subrip"),
                    _sub("eng", "SDH", codec="subrip")]
        return inner

    out = []
    for season in (1, 2, 3):
        out += _episodes(show, season, 10, make(season), 42, 1500)
    return out


def _movies() -> list:
    films = [
        ("The Glass Orchard (1999)", [_video(codec="h264", pix="yuv420p"), _audio("eng", True, 6, "dts")], 112),
        ("Northbound Lantern (2012)", [_video(), _audio("fra", True, 6), _audio("eng", channels=6),
                                       _sub("eng", codec="subrip")], 98),
        ("Copper Kites (2020)", [_video(3840, 2160), _audio("eng", True, 8, "truehd")], 125),
    ]
    return [(f"{title}/{title}.mkv", _probe(streams, minutes), int(minutes * 40 * 1024 * 1024))
            for title, streams, minutes in films]


LIBRARIES = {"anime": _anime, "cartoons": _cartoons, "shows": _shows, "movies": _movies}


def write_demo_catalog(path: str | Path, root: str = "/demo") -> Path:
    """Write the demo catalog to ``path`` (replacing it). Libraries are rooted at ``root``/<name>."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)
    db.execute("INSERT INTO meta (key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
    for name, build in LIBRARIES.items():
        lib = db.execute("INSERT INTO libraries (root, name, added) VALUES (?, ?, ?)",
                         (f"{root}/{name}", name, STAMP)).lastrowid
        files = build()
        for rel, probe, size in files:
            db.execute("INSERT INTO files (library_id, relative_path, size, mtime, status, first_seen, last_seen,"
                       " last_changed, probe, sidecars, streams) VALUES (?, ?, ?, 0, 'present', ?, ?, ?, ?, '[]', '[]')",
                       (lib, rel, size, STAMP, LATER, STAMP, json.dumps(probe)))
        if name == "shows":
            db.execute("INSERT INTO files (library_id, relative_path, size, mtime, status, first_seen, last_seen,"
                       " last_changed, probe_error) VALUES (?, ?, 1024, 0, 'unreadable', ?, ?, ?, ?)",
                       (lib, "Harbor Lights (2008)/Season 03/Harbor Lights - S03E11 - Episode 11.mkv",
                        STAMP, LATER, LATER, "Invalid data found when processing input"))
        db.execute("INSERT INTO scans (library_id, scope, started, finished, seen, added, changed, missing,"
                   " unreadable) VALUES (?, '', ?, ?, ?, ?, 0, 0, 0)", (lib, LATER, LATER, len(files), len(files)))
    db.commit()
    db.close()
    return path
