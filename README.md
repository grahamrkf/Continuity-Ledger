# Continuity Ledger

**A focused tool for spotting inconsistencies between video files and managing their tracks.**

Continuity Ledger scans a media library, groups episodes by show and season, and shows at a glance which files differ from the rest of their group: a single-audio episode in a dual-audio season, a different default track, a missing subtitle, a different resolution. It also compares any set of files you choose, such as several versions of one movie.

It works directly on folders and does not need Jellyfin, Plex, Emby, Sonarr, Radarr, Docker, or a remote service.

## Highlights

- Scan a library root, a show, or a season. Scanning is read-only.
- Automatic grouping by show and season from the folder layout, with manual overrides and user-chosen comparison sets.
- Equivalent audio and subtitle tracks are aligned across files even when codecs differ; missing tracks leave visible gaps.
- Neutral consistency audit: each group is compared against its most common track layout, or a reference file you pick. Differences are reported as facts, not judged against language preferences.
- Easy-to-read reports: fixed-width XLSX with one value per cell, an Issues sheet listing every difference, plus CSV and JSON.
- Deliberate track edits (language, title, default/forced/commentary/hearing-impaired flags, order, add, extract, remove) where the container and tools support them. Nothing is re-encoded.
- Every edit is reviewed before execution, written to a temporary output, validated, and recorded.
- CLI first; a desktop GUI follows on the same core.

## What it is not

Continuity Ledger is not a media-server replacement, library manager, downloader, transcoder, subtitle editor, or renamer. It does not set language policies or search for replacement releases; those belong to [Ledgarr](https://github.com/grahamrkf/ledgarr), which is planned to build on Continuity Ledger's engine.

## Privacy

Scan results and reports describe your library. Continuity Ledger writes them only where you choose and never uploads them. Do not commit reports or scans of real libraries to this repository; tests and examples use invented titles.

## Proposed stack

Python core, Typer CLI, openpyxl reports, SQLite probe cache and sessions, FFprobe, MKVToolNix, optional MediaInfo and FFmpeg (stream copy only), and a PySide6 desktop GUI later. See [Software Design](SOFTWARE_DESIGN.md) and [Technical Design](TECHNICAL_DESIGN.md).

## Status

Design stage. Linux is the first supported platform.
