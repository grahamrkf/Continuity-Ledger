# Continuity Ledger

**Spot the episodes that don't match the rest of their season.**

Continuity Ledger scans a media library, groups episodes by show and season, and shows at a glance which files differ from the rest of their group: a Japanese-only episode in a dual-audio season, a different default track, a missing subtitle, a different resolution, a file that can't be read. It only reads your media; it never changes it.

It works directly on folders and does not need Jellyfin, Plex, Emby, Sonarr, Radarr, Docker, or any online service.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/gui-dark.png">
  <img src="docs/images/gui-light.png" alt="The Continuity Ledger GUI showing a demo anime season where three episodes are missing the English audio track that the rest of the show has" width="100%">
</picture>

<sub>The desktop GUI with its built-in demo catalog (<code>--demo</code>, invented shows): three episodes of a season lack the English audio track the rest of the show has.</sub>

## Downloads

Every [release](https://github.com/grahamrkf/Continuity-Ledger/releases) has these files. Pick one; each holds the full CLI.

| File | What it is | Needs |
| --- | --- | --- |
| `continuity-ledger-gui-0.2.0-x86_64.AppImage` | **Linux**: GUI and CLI in one file, with Qt and ffprobe included | Nothing else. 64-bit Linux with glibc 2.34 or newer (Ubuntu 22.04, Debian 12, Fedora, RHEL 9 or newer) |
| `continuity-ledger-gui-0.2.0-windows-x64.zip` | **Windows**: portable GUI and CLI, with Qt and ffprobe included. Unzip and run; no installer | Nothing else. 64-bit Windows 10 or 11 |
| `continuity-ledger-0.2.0.pyz` | **Any system**: the CLI as one Python file; also opens the GUI if Qt for Python is installed | Python 3.11+ and FFmpeg (ffprobe) |
| `continuity_ledger-0.2.0-py3-none-any.whl` | Python package, for `pipx install` | Python 3.11+ and FFmpeg |

`SHA256SUMS` lists a checksum for each file; check a download with `sha256sum -c SHA256SUMS --ignore-missing`.

The AppImage and the Windows zip use the ffprobe they include, and `continuity-ledger tools` shows which one is in use. To use another ffprobe, set `CONTINUITY_LEDGER_FFPROBE` to its path.

## Quick start

**Linux, with the AppImage** (also fine on a headless server; the CLI never needs a display):

```bash
chmod +x continuity-ledger-gui-0.2.0-x86_64.AppImage
./continuity-ledger-gui-0.2.0-x86_64.AppImage                  # opens the GUI
./continuity-ledger-gui-0.2.0-x86_64.AppImage --demo           # the GUI with invented shows, to try it out
./continuity-ledger-gui-0.2.0-x86_64.AppImage tools            # the CLI: any CLI command works
```

A symlink named `continuity-ledger` always runs the CLI, so it reads like an installed command:

```bash
mkdir -p ~/.local/bin ~/Applications
mv continuity-ledger-gui-0.2.0-x86_64.AppImage ~/Applications/
ln -sf ~/Applications/continuity-ledger-gui-0.2.0-x86_64.AppImage ~/.local/bin/continuity-ledger
continuity-ledger scan /media/anime --catalog ~/ledger/library.sqlite
```

**Windows, with the zip:** unzip it anywhere and run `continuity-ledger-gui.exe`. The command line is `continuity-ledger.exe` in the same folder (`.\continuity-ledger.exe tools` in PowerShell). The programs are not signed, so the first start may show "Windows protected your PC"; choose *More info → Run anyway*.

**Any system, with the `.pyz`:** install FFmpeg (it includes `ffprobe`) and Python 3.11 or newer, then:

```bash
sudo apt install ffmpeg python3        # Debian, Ubuntu, Linux Mint
brew install ffmpeg python             # macOS
winget install Gyan.FFmpeg             # Windows (and Python from python.org or the Microsoft Store)

chmod +x continuity-ledger-0.2.0.pyz
./continuity-ledger-0.2.0.pyz tools    # on Windows: py continuity-ledger-0.2.0.pyz tools
```

Then audit one show or season and open the spreadsheet:

```bash
continuity-ledger audit "/media/anime/Example Show (2020)" --xlsx ~/reports/example-show.xlsx
```

For whole libraries, scan once into a catalog, then audit from it or open it in the GUI as often as you like:

```bash
continuity-ledger scan /media/anime --catalog ~/ledger/library.sqlite
continuity-ledger audit --catalog ~/ledger/library.sqlite --offline --xlsx ~/reports/anime.xlsx
```

The examples write `continuity-ledger` for short; use the name of the file you downloaded, or the symlink above. Linux is what it's tested on most; the Windows build is checked on every release; macOS should work with the `.pyz` but is untested.

## Install

**Release files (recommended).** See [Downloads](#downloads). The AppImage and the Windows zip need nothing installed. The `.pyz` is a single file that runs with any Python 3.11+ and includes its only Python dependency (openpyxl); it needs FFmpeg from your system.

**With pipx.** `pipx install continuity_ledger-0.2.0-py3-none-any.whl` gives you a `continuity-ledger` command; `pipx install "continuity_ledger-0.2.0-py3-none-any.whl[gui]"` also installs Qt and a `continuity-ledger-gui` command.

**From source (for development).**

```bash
sudo apt install ffmpeg python3-openpyxl   # openpyxl is only needed for --xlsx
git clone https://github.com/grahamrkf/Continuity-Ledger.git
cd Continuity-Ledger
./continuity-ledger tools
# the GUI needs Qt for Python (about 100 MB), in its own environment so system Python stays untouched:
python3 -m venv ~/.venvs/ledger-gui && ~/.venvs/ledger-gui/bin/pip install PySide6-Essentials openpyxl
~/.venvs/ledger-gui/bin/python3 continuity-ledger-gui --demo
```

Run the tests with `python3 -m pytest` (needs `python3-pytest`; the GUI tests also need PySide6 and pytest-qt). Build the release files with `python3 tools/build_pyz.py` (the `.pyz`) and `python3 tools/build_bundle.py` (the AppImage on Linux, the zip on Windows; see the script for what it needs). The release workflow builds and tests all of them for every pull request and attaches them to a draft release for a version tag.

The screenshots at the top of this page come from the demo catalog; `QT_SCALE_FACTOR=2 xvfb-run -a -s "-screen 0 3000x1800x24" python3 tools/screenshot_gui.py` renders them again into `docs/images/`.

## Desktop GUI

The GUI opens a catalog (also a copy on another computer, with no media access), audits it with your rules and shows:

- a tree of libraries, shows and seasons, each marked with its highest priority;
- the files under a header for each show and season. A header holds what every file below it shares, so each file row shows only what is different about it (`≠` and shading mark values that differ from the season). **Show all values** fills every cell;
- the issues of what you selected, grouped by priority. Clicking an issue selects its files;
- every track of the selected file, and why it was reported.

Start it from the AppImage or `continuity-ledger-gui.exe` (see [Quick start](#quick-start)), with `continuity-ledger gui` from the `.pyz` or a pipx install (Qt for Python must be installed), or with `continuity-ledger-gui` from a source checkout. Give it a catalog to open (`continuity-ledger-gui ~/ledger/library.sqlite`) or `--demo`; otherwise it opens the last catalog, or use **File → Open catalog**. **File → Reload catalog** (Ctrl+Shift+R) reads the catalog again after a scan elsewhere has updated it.

Viewing never writes to the catalog. The rules preset can be switched in the toolbar. **Rules → Edit rules** shows every check, setting and requirement for everywhere, a library or a show, and saves `rules.toml` (the CLI reads the same file). Two kinds of change are kept apart:

- **Hide for now** (toolbar **Hide checks…**, Ctrl+H, or right-click an issue → *Hide for now*) leaves a check's findings out of the window until you show them again or close the program. Nothing is saved and the CLI never sees it; the status bar and a grey *Hidden for now* line in the issues list say what is hidden, with **Show all** to bring it back.
- **Change rule** (right-click an issue → *Change rule (saves to rules.toml)*, or **Rules → Edit rules**) writes the rules file, which the CLI reads too. In the editor, **Try without saving** uses the changes in the window only; a bar then shows that unsaved rules are in use, with **Save to rules file** and **Revert**, and closing the editor asks before anything is lost.

**Scan → Libraries and scan settings** lists the catalog's libraries with the scan settings each one keeps in the catalog (skipped folders, extras, subtitle files, minimum size, file types, parallel reads), adds new libraries and scans with progress and Cancel; right-click a library, show or season to re-scan just that folder. Scanning needs the media folders on the computer running the GUI. When the media is on a server, let the server scan; see the next section.

## Scanning on the server, viewing on the desktop

When the media lives on a server or NAS, the usual setup is: the **CLI runs on the server**, next to the media, and keeps the catalog up to date; the **GUI runs on your desktop** and opens that catalog. The desktop never needs access to the media, only to the catalog file, and the GUI never changes the catalog by viewing it.

**1. On the server: scan into a catalog.** The AppImage needs nothing installed and works without a display; the `.pyz` works too if the server has Python 3.11+ and FFmpeg. The first scan of a library stores its scan settings in the catalog, so later scans need only the catalog:

```bash
continuity-ledger scan /media/anime --catalog /srv/ledger/library.sqlite      # once per library
continuity-ledger scan /media/shows --catalog /srv/ledger/library.sqlite
continuity-ledger scan --catalog /srv/ledger/library.sqlite -q                # later: re-scan every library
```

Re-scans only probe new or changed files, so they are quick; run them on a schedule, for example nightly with cron (`crontab -e`):

```cron
30 3 * * *  /home/me/.local/bin/continuity-ledger scan --catalog /srv/ledger/library.sqlite -q >> /srv/ledger/scan.log 2>&1
```

In a Docker container or anywhere without FUSE, run the AppImage with `--appimage-extract-and-run` or set `APPIMAGE_EXTRACT_AND_RUN=1`.

**2. Get the catalog to the desktop.** Either way works:

- *Shared folder (always current).* Put the catalog in a folder the desktop can read: an SMB/Samba or NFS share, or SSHFS. On Linux, open it from the mount (`/mnt/server/ledger/library.sqlite`); on Windows, from a mapped drive (`Z:\ledger\library.sqlite`) or the network path (`\\server\ledger\library.sqlite`). Read access is enough. After the server has scanned, use **File → Reload catalog**.
- *Copy (simplest, works anywhere).* Copy the file after each scan, for example by adding `&& rsync -t /srv/ledger/library.sqlite desktop:ledger/` to the cron line, or with `scp server:/srv/ledger/library.sqlite ~/ledger/` from the desktop. The copy can be opened offline, on a laptop, anywhere.

**3. On the desktop: open it in the GUI.** `continuity-ledger-gui /mnt/server/ledger/library.sqlite`, or **File → Open catalog**; it is opened again automatically next time. The libraries keep the server's paths (`/media/anime`), so the GUI shows that their folders are not reachable and turns off scanning from the desktop, with the reason; everything else works.

Things to know:

- **Open the catalog while no scan is writing to it.** SQLite locking is unreliable on network shares, so a catalog opened mid-scan may show a "locked" error or half-finished data. Open or reload it after the scan; a copy avoids the question entirely.
- **Rules live on each computer.** The server's CLI audit uses the server's `~/.config/continuity-ledger/rules.toml`, the GUI uses the desktop's. To use one set of rules on both, keep `rules.toml` next to the catalog, choose it in the GUI with **Rules → Use rules file…**, and pass `--rules` to the server's audits.
- **Scan settings live in the catalog**, so editing them in the GUI's **Scan → Libraries and scan settings** changes what the server's next scan does. Only save them there while the server is not scanning, and only on a shared catalog (changes to a copy stay in the copy).
- Reports can be written on either side: `audit --catalog … --offline` works on the desktop's copy just like on the server.

## Common tasks

```bash
# One season, spreadsheet report
continuity-ledger audit "/media/anime/Example Show (2020)/Season 01" --xlsx ~/reports/season.xlsx

# A whole show, every report format
continuity-ledger audit "/media/anime/Example Show (2020)" \
    --xlsx ~/reports/show.xlsx --csv ~/reports/show-csv --json ~/reports/show.json

# Quick look at the first 50 files of a library
continuity-ledger audit /media/anime --limit 50 --xlsx ~/reports/sample.xlsx

# Use one episode as the baseline for its season instead of the majority
continuity-ledger audit "/media/anime/Example Show (2020)" --reference S01E01 --xlsx ~/reports/show.xlsx

# Also check languages: Japanese must be present, English is the dub
continuity-ledger audit /media/anime --prefer jpn,eng --xlsx ~/reports/anime.xlsx

# Keep a catalog up to date (only new or changed files are probed)
continuity-ledger scan /media/shows --catalog ~/ledger/library.sqlite                       # add a library
continuity-ledger scan --catalog ~/ledger/library.sqlite                                     # re-scan every library
continuity-ledger scan --catalog ~/ledger/library.sqlite --library shows                     # just one library
continuity-ledger scan "/media/shows/Example Show (2020)" --catalog ~/ledger/library.sqlite   # just one show
continuity-ledger scan --catalog ~/ledger/library.sqlite --library anime --exclude-dir @eaDir  # change a stored setting

# Audit from the catalog, without touching the media (works on another computer too)
continuity-ledger audit --catalog ~/ledger/library.sqlite --offline --xlsx ~/reports/library.xlsx
continuity-ledger audit "/media/shows/Example Show (2020)" --catalog ~/ledger/library.sqlite --offline --xlsx ~/reports/show.xlsx

# Raw data for other tools: every file and track, no grouping or flags
continuity-ledger export --catalog ~/ledger/library.sqlite --json ~/reports/library.json
continuity-ledger export --catalog ~/ledger/library.sqlite --json ~/reports/changes.json --changed-since last
```

Run `continuity-ledger audit --help` for every option. Reports are refused if they would be written inside the scanned folder, so library data doesn't end up next to the media.

Extras folders (`Featurettes`, `Trailers`, `Extras`, `Behind The Scenes`, `Other` and similar) are skipped when they sit next to a movie or a show's season folders; add `--include-extras` to audit them too. Subtitle files next to a video (`Episode.en.srt`, `Episode.eng.forced.ass`) are included as external tracks; `--no-external-subs` leaves them out.

## Reading the report

The spreadsheet is meant for reading. The JSON report has every detail, untruncated, for other tools; the CSV files keep one value per column.

- **Summary:** one row per group (season or folder): how many files differ and in what, the audio languages, the baseline track layout and any other layouts found.
- **Files:** one row per file, with a short episode name (the show name and shared release tags are trimmed). Each audio and subtitle track is one cell, such as `jpn · aac · 2.0 · default`. `Audio 1`, `Audio 2`… are the track groups of that file's own season, so every episode lines up and a missing track shows as `—`. Cells marked `≠` and shaded differ from the season's baseline. The Status column gives the file's highest priority and number of issues (`high 2`), or `ok`. Seasons are banded alternately.
- **Issues:** sorted by priority. Consecutive episodes with the same difference are one row (`S01E03 to S01E07`; skipped episode numbers are listed or counted).
- **Tracks:** every track of every file. Left out above 5,000 files because it is slow to write and open; `--tracks` adds it back, and the JSON and CSV always have it.
- **Legend:** what the symbols mean.

**Priorities** (the defaults; see [Audit rules](#audit-rules) to change them). *Critical:* the file can't be read. *High:* much shorter than the rest of the season, missing an audio track or the main subtitle the season has, fewer audio channels, or lacking your preferred audio language. *Medium:* different codec, video or track order, a language tag that disagrees with the track title, missing additional subtitle languages. *Low:* different default flag, extra tracks, a language read from the title, untagged instead of tagged audio, and the show's most recent episodes when they haven't been dubbed yet.

**Baselines.** Each season is compared with its most common track layout, unless `--reference` names a file. When no layout is clearly most common, each track is compared on its own: a track most files have is expected, a track few files have is extra. Audio languages are also checked across the whole show, so a dub that stops partway through is found even when a whole season lacks it. Untagged tracks whose title names a language (`"English"`) are matched as that language.

## Audit rules

What gets reported, and how important it is, is set by **rules**. Without a rules file the *standard* preset is used. It leaves out the usual noise: SDH, forced and external variants of a subtitle language, untagged audio where the others are tagged (one low line instead of three), small crops (704x480 vs 720x480; a size change within SD, 720p, 1080p or 2160p is low), channel drops on a dub rather than the main audio (low), subtitle format changes within text or image formats, commentary tracks, extra subtitle languages and bit depth. A file that differs from its season in several release properties gets one "different release" line, and Specials and extras folders are not reported. `--preset strict` reports every difference, as in 0.1.

To change anything, copy [`rules.example.toml`](rules.example.toml) to `~/.config/continuity-ledger/rules.toml` (or pass `--rules PATH`). Every check can be set to `critical`, `high`, `medium`, `low` or `off`, everywhere, for one library folder or for one show:

```toml
preset = "standard"

[checks]
channels_fewer = "low"          # 5.1 dropping to stereo is only low

[equivalent]
channels_when_same_language = true   # or: never report stereo vs 5.1 at all

[[require]]                     # English subtitles when there is no English audio
subtitle = "eng"
when = "no-audio:eng"

[shows."Example Old Show (1971)"]
ignore = true                   # known to be bad; listed, but nothing reported
reason = "only VHS rips exist"
```

Tolerances (resolution, short files, unusually small or large files per minute), equivalences, summaries and the handling of Specials and extras folders are set the same way. `continuity-ledger rules` lists every check with its strict and standard priority; `continuity-ledger rules --show FOLDER` prints the rules for a folder and where each value comes from; `rules --check` validates the file. A typo is an error with its line number, so it can't silently turn a check off. Each finding in the JSON report names the check (`rule`) and the scope that set its priority (`rule_source`).

## Language profiles (optional)

The audit is neutral by default: it shows which tracks are default without judging them. To also check files against the languages you prefer, use `--prefer`:

```bash
continuity-ledger audit /media/anime --prefer jpn,eng --xlsx ~/reports/anime.xlsx
continuity-ledger audit /media/cartoons --prefer eng --expect-default eng --xlsx ~/reports/cartoons.xlsx
```

The first language must be present; the others are secondary. Each file gets a Language status (`dual`, `jpn only`, `eng only`, `untagged`, `no eng`) and files lacking the first language are reported as high priority. `--expect-default` also flags files where that language exists but isn't the default track.

For per-library settings, expected subtitles and per-show exceptions (for example a show whose original language isn't Japanese), copy [`profiles.example.toml`](profiles.example.toml) to `~/.config/continuity-ledger/profiles.toml`. It is then used automatically; `--no-profiles` turns it off.

## Catalog and offline use

`--catalog PATH` on `scan` or `audit` keeps a SQLite file with what was scanned: each file's size, date, status and full ffprobe output, with paths relative to the library folder. It holds no grouping or flags; audits are computed from it when you ask.

- Re-scans only probe new or changed files. Scanning a subfolder updates only that part; files that disappeared are marked missing, not deleted.
- `audit --offline` reads only the catalog, so you can copy the file to a laptop and audit there without the media.
- `export` writes the raw data as JSON (or JSON Lines with `--jsonl`) for scripts and other tools.

## Performance

Measured on a home server with a library of about 37,000 files on network-attached pooled drives:

- First scan: about 25 files per second with the default 4 workers (shows took 14 minutes for 21,700 files). ffprobe and disk reads are the limit, not the CPU.
- Re-scan with nothing changed: about 1 minute for 21,700 files, using about 120 MB of memory.
- Audit of all 37,000 files from the catalog with an XLSX and JSON report: about 2.5 minutes, under 400 MB of memory. Writing the spreadsheet takes most of that time.

Use `--workers 2` on a small machine or a slow disk. Probe results are also cached in `~/.cache/continuity-ledger/`, so repeated audits of unchanged folders are fast even without a catalog.

## Troubleshooting

- **"ffprobe was not found"**: install FFmpeg (see Quick start) and run `continuity-ledger tools` again, or use the AppImage or Windows zip, which include it.
- **The AppImage does not start ("FUSE" or "libfuse.so.2")**: run it with `--appimage-extract-and-run`, or install FUSE (`sudo apt install fuse3`).
- **The GUI does not start from the `.pyz`**: `continuity-ledger gui` needs Qt for Python; it says how to install it. The AppImage and Windows zip include Qt.
- **A file is reported as unreadable**: ffprobe can't open it, even after a second try. It is usually damaged or incomplete; re-download it.
- **No progress shown**: the live progress line only appears in a terminal. When output goes to a log file, a plain progress line is written every 30 seconds instead. `-q` turns progress off.
- **"is inside the scanned folder"**: write reports somewhere else, or pass `--allow-output-in-root` if you really want them next to the media.
- **"the XLSX report needs openpyxl"**: only when running from source; install `python3-openpyxl`, or use the release file.

## Privacy

Reports, catalogs and the probe cache describe your library. Continuity Ledger writes them only where you choose and never uploads anything. Don't commit reports or catalogs of real libraries to a repository; the tests and examples here use invented titles.

## What it is not

Continuity Ledger is not a media-server replacement, library manager, downloader, transcoder, subtitle editor or renamer. It reports; it doesn't search for replacement releases or edit files to match a profile. Those belong to [Ledgarr](https://github.com/grahamrkf/ledgarr), which is planned to build on Continuity Ledger.

## Status

Version 0.2.0: the read-only audit, reports, language profiles, catalog, audit rules and the desktop GUI (viewing, rules editor, scanning), with release files for Linux (AppImage), Windows (portable zip) and any system with Python (`.pyz`). See the [changelog](CHANGELOG.md).

Planned: reference files, language profiles, comparison sets and export in the GUI; deliberate, reviewed track edits (language, title, flags, order, add, extract, remove, without re-encoding); manual grouping overrides. Design documents: [Software Design](SOFTWARE_DESIGN.md) and [Technical Design](TECHNICAL_DESIGN.md).

Stack: Python 3.11+, argparse CLI, PySide6 (Qt 6) GUI, openpyxl for the XLSX report, SQLite for the cache and catalog, FFprobe. The AppImage and Windows zip are built with PyInstaller and include ffprobe from FFmpeg (LGPL build). MKVToolNix comes with editing.
