# Continuity Ledger

**A focused tool for spotting inconsistencies between video files and managing their tracks.**

Continuity Ledger scans a media library, groups episodes by show and season, and shows at a glance which files differ from the rest of their group: a single-audio episode in a dual-audio season, a different default track, a missing subtitle, a different resolution. It also compares any set of files you choose, such as several versions of one movie.

It works directly on folders and does not need Jellyfin, Plex, Emby, Sonarr, Radarr, Docker, or a remote service.

## Highlights

- Scan a library root, a show, or a season. Scanning is read-only.
- Automatic grouping by show and season from the folder layout, with manual overrides and user-chosen comparison sets.
- Equivalent audio and subtitle tracks are aligned across files even when codecs differ; missing tracks leave visible gaps.
- Neutral consistency audit: each group is compared against its most common track layout, or a reference file you pick. Differences are reported as facts, not judged against language preferences unless you set an optional language profile.
- Easy-to-read reports: fixed-width XLSX with one value per cell, an Issues sheet listing every difference, plus CSV and JSON.
- Deliberate track edits (language, title, default/forced/commentary/hearing-impaired flags, order, add, extract, remove) where the container and tools support them. Nothing is re-encoded.
- Every edit is reviewed before execution, written to a temporary output, validated, and recorded.
- CLI first; a desktop GUI follows on the same core.

## What it is not

Continuity Ledger is not a media-server replacement, library manager, downloader, transcoder, subtitle editor, or renamer. Language profiles are optional and only report; it does not search for replacement releases or edit files to match a profile. Those belong to [Ledgarr](https://github.com/grahamrkf/ledgarr), which is planned to build on Continuity Ledger's engine.

## Privacy

Scan results and reports describe your library. Continuity Ledger writes them only where you choose and never uploads them. Do not commit reports or scans of real libraries to this repository; tests and examples use invented titles.

## Proposed stack

Python core, argparse CLI (no extra dependency), openpyxl reports, SQLite probe cache and sessions, FFprobe, MKVToolNix, optional MediaInfo and FFmpeg (stream copy only), and a PySide6 desktop GUI later. See [Software Design](SOFTWARE_DESIGN.md) and [Technical Design](TECHNICAL_DESIGN.md).

## Install

Linux first. On Debian, Ubuntu or Linux Mint:

```bash
sudo apt install ffmpeg python3-openpyxl
git clone https://github.com/grahamrkf/Continuity-Ledger.git
cd Continuity-Ledger
./continuity-ledger tools        # checks that ffprobe was found
```

No virtual environment is needed. Alternatively, `pip install .` installs a `continuity-ledger` command.

## Usage

Audit one show or season first; whole libraries take a while on the first run. Probe results are cached (in `~/.cache/continuity-ledger/`), so re-running on unchanged files is fast.

```bash
# One season, spreadsheet report
./continuity-ledger audit "/media/anime/Example Show (2020)/Season 01" --xlsx ~/reports/example.xlsx

# A whole show, all report formats
./continuity-ledger audit "/media/anime/Example Show (2020)" \
    --xlsx ~/reports/show.xlsx --csv ~/reports/show-csv --json ~/reports/show.json

# Quick test on the first 50 files of a library
./continuity-ledger audit /media/anime --limit 50 --xlsx ~/reports/sample.xlsx

# Use a specific episode as the baseline for its season instead of the majority
./continuity-ledger audit "/media/anime/Example Show (2020)" --reference S01E01 --xlsx ~/reports/show.xlsx
```

Reports are refused if they would be written inside the scanned folder, so library data doesn't end up next to the media.

Extras folders (`Featurettes`, `Trailers`, `Extras`, `Behind The Scenes`, `Other` and similar) are skipped by default when they sit next to a movie or a show's season folders; add `--include-extras` to audit them too. A folder with one of those names directly in a library (for example a collection of shorts) is scanned as normal.

### Language profiles (optional)

By default the audit is neutral. To also check files against the languages you prefer:

```
./continuity-ledger audit /media/anime/Example\ Show --prefer jpn,eng --xlsx ~/reports/show.xlsx
```

The first language must be present; the others are secondary. Add `--expect-default eng` to also flag files where that language is not the default track. Each file gets a Language status (`dual`, `jpn only`, `eng only`, ...) and files lacking the first language are reported as high priority. For per-library settings, an expected default track, expected subtitles and per-show exceptions, copy `profiles.example.toml` to `~/.config/continuity-ledger/profiles.toml`; it is then used automatically (`--no-profiles` turns it off).

### Library catalog and offline use

`--catalog PATH` on `scan` or `audit` keeps a SQLite snapshot of what was scanned: raw file data only, no grouping or flags. Later scans only probe new or changed files, update just the folder you scan, and mark files that disappeared as missing.

```
./continuity-ledger scan /media/anime --catalog ~/ledger/library.sqlite
./continuity-ledger scan "/media/anime/Example Show (2020)" --catalog ~/ledger/library.sqlite   # refresh one show
./continuity-ledger audit --catalog ~/ledger/library.sqlite --offline --xlsx ~/reports/anime.xlsx
./continuity-ledger export --catalog ~/ledger/library.sqlite --json ~/reports/library.json
```

`--offline` needs no access to the media, so a copy of the catalog file is enough on another computer. The catalog describes your library: keep it out of repositories.

### Reading the report

- **Summary:** one row per group (season or folder): how many files differ and in what, the baseline track layout, and any other layouts found.

The spreadsheet is meant for reading. The JSON report has every detail, untruncated, for other tools (and later Ledgarr); the CSV files keep one value per column.
- **Files:** one row per file, with a short episode name (the show name and shared release tags are trimmed). Each audio and subtitle track is one cell, such as `jpn · aac · 2.0 · default`. `Audio 1`, `Audio 2`… are the track groups of that file's own season, so every episode lines up and a missing track shows as `—`. Cells marked `≠` and shaded differ from the season's baseline; the Status column gives the file's highest priority and number of issues (`high 2`), or `ok`. Seasons are banded alternately.
- **Issues:** sorted by priority (critical, high, medium, low). Consecutive episodes with the same difference are one row (`S01E03 to S01E07`; missing episode numbers are listed or counted). Missing audio is also checked across a whole show, so a dub that stops partway through is reported, and the show's most recent undubbed episodes are ranked low with a note.
- **Tracks:** every track of every file, including files with dozens of subtitle tracks. Left out above 5,000 files (it is slow to write and open); `--tracks` adds it back, and the JSON and CSV always have it.
- **Legend:** what the symbols mean.

The baseline is the most common track layout in the group, unless `--reference` names a file. When no layout is clearly most common, each track is compared on its own: a track most files have is expected, a track few files have is extra. Untagged (`und`) tracks are treated like any other language.

## Status

Early development. The read-only audit CLI works; track editing and the desktop GUI come next.
