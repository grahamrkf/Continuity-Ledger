# Changelog

## 0.2.0

Audit rules and the desktop GUI, with release files that need nothing installed. Still read-only: nothing in this release changes media files.

- **Release files for the GUI.** A Linux **AppImage** (`continuity-ledger-gui-0.2.0-x86_64.AppImage`) and a portable **Windows zip** (`continuity-ledger-gui-0.2.0-windows-x64.zip`, no installer), each with Python, Qt and ffprobe (FFmpeg, LGPL build) included, so nothing needs installing. Both also hold the full CLI: run the AppImage with a CLI command (`… .AppImage scan /media/anime --catalog …`, or through a symlink named `continuity-ledger`), or use `continuity-ledger.exe` from the zip. The AppImage runs headless, so it also suits a server. Each release workflow run builds them on AlmaLinux 9 and Windows and checks them on Debian 12, Ubuntu 22.04, Fedora and Windows.
- **`continuity-ledger gui`** opens the GUI from the `.pyz` or a pip install when Qt for Python is installed, and says how to get it when not. The `.pyz` itself still needs only Python and ffprobe.
- **Bundled ffprobe first.** A packaged build uses its own ffprobe; `CONTINUITY_LEDGER_FFPROBE=PATH` picks another one anywhere. `tools` shows which one is used.
- GUI: **File → Reload catalog** (Ctrl+Shift+R) reads the catalog again, for a catalog that a scan on the server has updated; `--version`; `--self-test` (loads the demo catalog without a window, for checking a build); an application icon.
- Catalogs on Windows network paths (`\\server\share\library.sqlite`) open read-only in the GUI.
- README: downloads, and how to scan on the server with the CLI while the GUI on a desktop reads its catalog.
- **Desktop GUI.** `continuity-ledger-gui [CATALOG]` (or `python -m continuity_ledger.gui`) opens a catalog read-only: libraries, shows and seasons with their highest priority; files under show and season headers that hold the shared values, so rows show only what differs; issues grouped by priority; track details; rules preset and rules file. Needs PySide6 (`pip install continuity-ledger[gui]`) unless run from the AppImage or Windows zip. `--demo` opens a demo catalog with invented shows.
- **Scan settings stored in the catalog.** Each library remembers its scan settings; `scan --catalog PATH` with no folder re-scans every library with them (`--library NAME` to pick some), and an option given for a scan updates them. Old catalogs gain the table on their next scan and stay readable by 0.1.
- **Scanning from the GUI**: libraries and their scan settings, add a library, scan one or all with progress and Cancel, right-click to re-scan a show or season.
- GUI: higher-contrast scroll bars in the light and dark themes; show names with "&" display correctly in menus; right-click collapse and expand in the file list (this season, all seasons of a show, everything to shows or seasons) and the library tree (all shows of a library). View menu: Collapse to shows (Ctrl+Shift+C), Collapse to seasons (Ctrl+Shift+S), Expand all (Ctrl+Shift+E).
- **Hide checks for now** in the GUI, kept apart from changing rules: hidden checks are left out of the window until shown again or the program closes, nothing is saved, and what is hidden is counted in the status bar and the issues list. The right-click menu puts *Hide for now* first and the saving actions under *Change rule (saves to rules.toml)*. The rules editor's Apply is now *Try without saving*, with a bar (Save / Revert) while unsaved rules are in use, and closing it asks before changes are lost.
- **Rules editor** in the GUI, and right-click on an issue to turn its check off, lower or raise it for a show, library or everywhere. Saves `rules.toml` (the previous file is kept as `rules.toml.bak`).
- Catalogs can be opened read-only (`Catalog(path, readonly=True)`); viewing never writes to them.
- **Audit rules.** A `rules.toml` sets each check's priority (critical, high, medium, low or off) globally, per library folder and per show, plus tolerances, equivalences, conditional language requirements (`[[require]]`), summaries, and how Specials and extras folders are treated. Shows known to be bad can be ignored. `--rules PATH`, `--preset strict|standard`, and a new `rules` command (`--show FOLDER`, `--check`). See `rules.example.toml`.
- **Standard preset, now the default.** Leaves out the usual noise and folds several release differences of one file into one line. `--preset strict` keeps the 0.1 behaviour.
- **File naming checks**: `season_split` (one season in two folders, such as `Season 1` and `Season 01`, now audited as one season) and `name_pattern` (a file named differently from the rest of its season). Both low; turn them off or raise them like any other check. The demo catalog has an example.
- New checks: unusual file size per minute (low in standard) and conditional requirements.
- The JSON report names the check and the scope that set each finding's priority (`rule`, `rule_source`, `priority`).

## 0.1.0 (first release)

Read-only audit of video libraries. Nothing in this release changes media files.

- **Scan** a library, show, season or single file with ffprobe. Probe results are cached, so unchanged files are not probed again. Extras folders next to main content are skipped; subtitle files next to a video are included as external tracks. A file that fails is tried once more before it is reported as unreadable.
- **Group** files by show and season from the folder layout, in natural episode order.
- **Audit** each season against its most common track layout (or a `--reference` file), or track by track when there is no common layout. Reports missing and extra tracks, track order, default tracks, codecs, audio channels, video properties, much shorter files and language tag/title disagreements. Audio languages are also checked across the whole show, so a dub that stops partway through is found; the show's latest undubbed episodes are ranked low.
- **Priorities** (critical, high, medium, low), with consecutive episodes merged into one issue.
- **Signs/songs vs full subtitles**, from track titles and event counts.
- **Language profiles** (optional): `--prefer jpn,eng`, `--expect-default`, or a `profiles.toml` with per-library profiles and per-show exceptions. Labels each file dual, Japanese only, English only, and flags files lacking the preferred language.
- **Reports**: a readable XLSX (fixed widths, one cell per track, colour and `≠` markers, Issues sorted by priority), CSV, and a full JSON report. Large reports are written row by row; the Tracks sheet is left out above 5,000 files unless `--tracks` is given.
- **Catalog**: `--catalog PATH` keeps a portable SQLite snapshot of scanned files. Re-scans update only what changed or the folder you scan; missing files are marked, not deleted. `audit --offline` works from the catalog without the media, and `export` writes the raw data as JSON or JSON Lines.
- **Progress** output with rate and time left in a terminal, and a periodic line in logs.
- Portable single-file release (`.pyz`) for Python 3.11+, with openpyxl included.
