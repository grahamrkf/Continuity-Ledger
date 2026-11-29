# Continuity Ledger — Technical Design Document

**Status:** Draft  
**Version:** 0.5

## 1. Architectural approach

Use a Python application core that is independent of presentation and invocation. The desktop GUI and CLI are separate adapters over the same application services. Media manipulation is delegated to external, well-established tools.

```text
                 ┌──────────────────────────┐
                 │     Application Core     │
                 │ scan / group / match     │
                 │ audit / compare / report │
                 │ plan / validate / apply  │
                 └────────────┬─────────────┘
                              │
             ┌────────────────┼────────────────┐
             ▼                ▼                ▼
       ┌───────────┐    ┌────────────┐   ┌──────────────┐
       │ PySide6   │    │ CLI        │   │ Future API   │
       │ Desktop   │    │            │   │ / Ledgarr    │
       └───────────┘    └────────────┘   └──────────────┘
                              │
                 ┌────────────┴─────────────┐
                 ▼                          ▼
          ┌──────────────┐          ┌────────────────┐
          │ FFprobe /    │          │ MKVToolNix /   │
          │ MediaInfo    │          │ FFmpeg         │
          └──────────────┘          └────────────────┘
```

Do not make the core import GUI modules or depend on command-line output intended for humans. Prefer structured JSON output from tools where available.

## 2. Proposed technology

- **Language:** Python 3, with type hints.
- **Desktop GUI:** PySide6 (Qt 6), an optional dependency. The CLI and its `.pyz` never import it.
- **CLI:** argparse from the standard library, so the only Python dependency is openpyxl (installable from distribution packages without a virtual environment).
- **Validation/models:** Pydantic or dataclasses, selected consistently.
- **Local persistence:** SQLite, with a small migration mechanism.
- **Media probing:** FFprobe as the primary structured probe; optional MediaInfo for supplemental fields.
- **Container editing:** MKVToolNix (`mkvmerge`, `mkvextract`, `mkvpropedit` where applicable).
- **Stream-copy operations and extraction outside Matroska:** FFmpeg (never used to re-encode).
- **Reports:** openpyxl for XLSX; the standard library for CSV and JSON.
- **Testing:** pytest; fixtures containing small, redistributable sample media or generated test assets.
- **Packaging:** a pure-Python `.pyz` and wheel for the CLI, and PyInstaller builds of the GUI and CLI with Qt and ffprobe included: an AppImage for Linux and a portable zip for Windows (section 12).

Python is appropriate because the program coordinates subprocesses, file I/O, metadata normalization, comparison, and UI state. The heavy decoding, encoding, and muxing work is performed by native media tools, so rewriting the coordinator in C/C++ would not normally improve end-to-end processing performance.

## 3. Package layout

A proposed source layout:

```text
src/continuity_ledger/
├── domain/
│   ├── models.py
│   ├── languages.py
│   ├── dispositions.py
│   └── capabilities.py
├── application/
│   ├── scan.py
│   ├── group.py
│   ├── match_tracks.py
│   ├── audit.py
│   ├── compare.py
│   ├── library_view.py       # catalog → groups → audit, per scope, no Qt
│   ├── plan_operations.py
│   └── execute_operations.py
├── infrastructure/
│   ├── ffprobe.py
│   ├── mediainfo.py
│   ├── mkvtoolnix.py
│   ├── ffmpeg.py
│   ├── filesystem.py
│   └── database.py
├── reports/
│   ├── xlsx.py
│   ├── csv.py
│   └── json.py
├── cli/
│   └── main.py
├── gui/                      # only package that imports Qt (and icon.svg)
│   ├── app.py                # QApplication, main window, entry point
│   ├── workers.py            # background audit / scan tasks
│   ├── session.py            # GUI session file (reference files, profile, layout)
│   ├── models/               # QAbstractItemModel adapters over core results
│   │   ├── tree.py           # library → show → season
│   │   ├── files.py          # file table with group sub-header rows
│   │   └── issues.py         # issues grouped by priority
│   └── views/                # widgets, delegates (track cells, markers)
└── __main__.py
```

Outside `src/`: `packaging/` holds the PyInstaller spec, the bundle entry point, the AppImage's `AppRun` and `.desktop` file, the icon and the license texts for bundles; `tools/` holds `build_pyz.py` and `build_bundle.py`.

Keep domain and application layers free of Qt types and subprocess-specific details. Infrastructure adapters translate external tool results into normalized domain objects.

## 4. Domain model

Initial entities:

- **MediaFile:** canonical path, size, modification time, optional content fingerprint, container, duration, probe status.
- **Stream:** source stream index, type, codec, language, title, dispositions, technical properties, raw metadata.
- **TrackGroup:** comparison-level grouping of streams believed to serve the same role across files.
- **TrackMatch:** mapping from a file's stream to a group, with confidence and rationale.
- **MediaGroup:** a set of files audited together (a season, a folder, or a user-chosen comparison set), with how it was formed (automatic or manual).
- **TrackLayout:** a file's normalized layout within its group: which track groups it has, in what order, with which languages, roles, channel layouts and default/forced flags.
- **Baseline:** the layout a group is compared against, with its source (majority, reference file, or none when tied).
- **Difference:** one fact about how a file differs from its group's baseline (kind, track group, baseline value, file value).
- **ComparisonSession:** selected files, scan snapshots, groups, manual match corrections, filters, and UI state.
- **OperationPlan:** ordered set of proposed changes, source snapshots, destination strategy, and required tools.
- **OperationResult:** execution status, logs, output validation, backup details, and timestamps.

Store raw probe output alongside normalized fields where practical so new metadata fields can be supported without losing source information.

## 5. Scanning and metadata extraction

1. Discover candidate files using configurable extensions plus optional content probing.
2. Record filesystem identity and timestamps.
3. Run FFprobe with structured JSON output.
4. Normalize streams, dispositions, language codes, chapters, and container properties.
5. Optionally enrich with MediaInfo.
6. Record tool versions and probe errors.
7. Cache results using a fingerprint based on path, size, modification time, and optionally a content hash.

Do not use filename extensions as proof of actual container format. Avoid hashing very large files by default; make full hashing optional.

## 6. Track matching engine

Use a staged matching strategy:

1. Partition by stream type.
2. Normalize language tags and role/disposition metadata.
3. Score candidate pairs using language, role, title, channel layout, duration, and supporting codec/technical information.
4. Assign high-confidence matches automatically.
5. Leave ambiguous or conflicting candidates unmatched or flagged for review.
6. Allow manual user overrides and persist them in the session.

Matching must be deterministic for identical inputs and versioned so future algorithm improvements can be explained. Do not treat stream index as identity. Do not use default/forced flags as primary identity features.

Language normalization maps equivalent codes (for example `jpn`/`ja`, `fre`/`fra`/`fr`) to one value. `und`, a missing tag and unrecognized codes are kept as their own values and are matched like any other language; they are never guessed or reported as problems.

## 6a. Grouping

Automatic grouping uses the folder layout relative to the scan root:

1. A folder matching a season pattern (`Season 01`, `Season 1`, `S01`, `Specials`) forms a group, labelled with its parent folder (the show) and the season.
2. Files not under a season folder are grouped by their immediate parent folder.
3. Files directly in the scan root form one group.

Grouping rules are configurable (season patterns, folders to exclude, minimum file size). Users can override groups manually, and user-chosen comparison sets are groups too. Every group records how it was formed.

Grouping never parses titles from filenames and never calls external services.

**One season in two folders.** When a show has two season folders with the same number (`Season 1` and `Season 01`, or `Specials` and `Season 00`), they are audited as one season (`application/naming.py`). The merged group keeps the key of the folder with the most files and lists both folders; its files are put in episode order when every name has an `SxxEyy` number. The files in the smaller folder are reported by the `season_split` check (low in both presets).

## 6b. Consistency audit

For each group:

1. Match tracks across the group's files (section 6), producing track groups.
2. Build each file's **TrackLayout**: the ordered list of track groups it contains, with language, role, channel layout and default/forced flags per track, plus key video properties (resolution, codec, HDR format, bit depth).
3. Choose the **Baseline**:
   - With a reference file set for the group, use its layout.
   - Otherwise use the most common layout, if it covers clearly more files than the next most common (threshold configurable; default: strictly more than any other layout and at least 50% of the group).
   - Otherwise (3 or more files) compare **track presence** instead: a track group most files have is expected in every file, and one that fewer than half have is extra. Exactly half is not reported. With fewer files, record no baseline and report the distinct layouts with their file counts.
4. Compare every file's layout with the baseline and emit **Difference** records: missing track group, extra track group, language differs, default/forced differs, order differs, channel layout differs, codec differs, video property differs, ambiguous match.
5. Summarize per group: file count, distinct layouts and their counts, files with differences.

Files in a group are ordered naturally (`E2` before `E15` before `E106`).

**Show-wide audio coverage.** Season groups under the same show folder (specials left out) are also checked together for audio. An audio language that most of the show's episodes have is expected in every episode; episodes without it are reported as *missing audio track*, with the show-wide count as the expected value. Per-season presence checks for that language are skipped, so a season where most episodes lack it does not report the dubbed ones as having an extra track. When the missing episodes form the show's final stretch (at least 75% of the episodes from that point on lack it), they are ranked *low* with a note that the dub may not exist yet; earlier gaps stay *high*. An episode with untagged (`und`) audio where the show has a tagged language, or the reverse, is reported *low* as "untagged audio instead" rather than as a gap; the same applies within a season. Additional subtitle languages are ranked medium in every season. When comparing a tag with a title, `nob`/`nno` count as Norwegian.

Additional per-file facts: a file much shorter than the group's median duration (under 60%; only in groups where at most 20% of files are short and at least 80% of the others are within 15% of the median, and never in specials), a track whose language was read from its title because the tag is missing, and a track whose tag and title name different languages.

**Priorities.** Each difference gets a priority describing how likely it is to matter, not which value is correct: *critical* (unreadable), *high* (much shorter than the group, missing an audio track, the group's main subtitle track, or audio channels the group has), *medium* (codec, video, order, tag/title disagreement, missing additional subtitle languages, second tracks, signs, forced, SDH or external subtitles), *low* (default flags, extra tracks, language read from title). Consecutive files with the same difference are merged into one issue. A missing audio track affecting a run of files that reaches the end of the group (outside the show-wide check) is lowered to *low* with a note, since it usually means the newest episodes have not been released in that form yet (for example a dub that lags the original).

**Language from title.** When a track has no language tag (`und`) and its title starts with a language name ("English", "Japanese (Original)"), that language is used for matching and shown in quotes (`"English"`). Nothing is changed in the file.

**Signs/songs vs full subtitles.** Roles come from dispositions and titles; when several same-language subtitle tracks have no distinguishing title, the one with under 35% of the largest track's event count (from MKVToolNix `NUMBER_OF_FRAMES` statistics tags) is treated as signs/songs, but only if it is also small in absolute terms (at most 150 events, or 3 per minute for long files). A full subtitle with fewer lines than a heavily formatted one stays a full subtitle.

**External subtitles.** Subtitle files next to a video with the same base name (`Episode.en.srt`, `Episode.eng.forced.srt`, `Episode.English.sdh.ass`) are added as external subtitle tracks (`--no-external-subs` turns this off). Text formats are counted by reading them. External tracks form their own track groups (`eng ext`), separate from embedded tracks of the same language and role.

**Extras folders.** Folders named like Jellyfin/Plex extras (`Featurettes`, `Extras`, `Shorts`, `Other`, ...) are skipped only when they sit next to main content (video files or season folders). The same name directly in a library is treated as content. Skipped folders are listed after the scan. A file that ffprobe cannot read is tried once more before it is reported as unreadable.

The audit is descriptive. It contains no language preferences and never marks a value as wrong in isolation, only as different from the baseline. Language profiles (section 6d) are a separate, optional layer on top. Results are deterministic for identical inputs.

## 6c. Reports

All reports are generated from the same audit result.

**XLSX layout (openpyxl)**

- **Files sheet (concise, for reading):** one row per file. Frozen columns: Status, Language (only when a language profile applies) and a short Episode name (the file name minus the text every file in the group shares at the start and the bracketed release tags they share at the end; for season groups a redundant absolute number after `SxxEyy` is dropped). Then one Video cell (`1080p · hevc 10-bit · SDR`), one cell per audio track group (`jpn · aac · 2.0 · default`) and per subtitle track group (`eng · signs · ass`), length, size, and at the end show, season, full file name and relative path. A file without a track group shows a grey `—`. Groups are banded alternately. The XLSX is the human view; the JSON and CSV keep one value per field for processing.
- **Issues sheet:** one row per Difference: group, file, kind, track group, baseline value, file value.
- **Tracks sheet:** long format, one row per stream (file, type, index, language, title, codec, channels, flags, matched track group, match confidence). This holds files with very many subtitle tracks without widening the Files sheet.
- **Summary sheet:** one row per group with its own column widths: file count, distinct layouts, files with differences, baseline source.

Formatting rules: fixed column widths per column type, fixed row height, no wrapped text, frozen header row and first columns, auto-filter on every sheet. Long values are truncated in view only; the full value stays in the cell. Outlier cells get a fill colour and a text marker (for example `≠`) so the report does not depend on colour. Sheet names are fixed and short, so there is no per-show sheet and no 31-character truncation.

Very wide track layouts (many subtitle track groups) are capped in the Files sheet at a configurable number of track groups per type; the rest are counted in a "more" column and fully listed in the Tracks sheet.

**CSV:** the Files and Issues tables as two files.

**JSON:** a versioned schema (`schema_version`) containing scan metadata, files, streams, track groups, groups, baselines and differences. It is independent of the internal database schema and is the interface for scripts and Ledgarr.

Paths in reports are relative to the scan root by default; absolute paths are optional.

## 6d. Language profiles (optional)

Off unless a profile applies. Profiles live in a TOML file (default `~/.config/continuity-ledger/profiles.toml`, or `--profiles PATH`; `profiles.example.toml` in the repository). `--prefer jpn,eng` defines one profile on the command line (`--expect-default LANG` adds the default-track check), `--profile NAME` applies one profile from the file to every file, and `--no-profiles` turns profiles off.

A profile has `primary` (required audio language), `secondary` (optional audio languages), `default` (optional expected default audio language), `subtitles` (optional expected subtitle languages) and `untagged` (optional language that untagged audio counts as). `[libraries]` maps folder prefixes to profiles (longest match wins). `[shows]` maps a show folder name, with or without its `[tvdb-...]` tag, to a profile name or field overrides, for example a different primary language for a show that is not originally Japanese.

For each file the profile gives a **language status** from its main audio tracks: `dual` (primary and one secondary), `multi` (more than one secondary), `jpn only` (primary only), `eng only` (a secondary only), `untagged` (only untagged audio, probably the primary language without a tag), `no jpn` (another language only), or `ok` for a profile without secondaries. Differences:

- `pref_missing_audio` (high): the primary language is missing, for example English-only anime or a cartoon with only Dutch audio. Low when the only audio is untagged.
- `pref_default` (medium): the expected default language is present but is not the default track.
- `pref_missing_subtitle` (low): an expected subtitle language is missing.

A file that has the primary language only is not an issue; its status is shown. Profile checks do not change baselines, grouping or the neutral differences. Ledgarr may reuse the profiles and statuses and adds the actions: searching for and grabbing replacements.

## 6e. Audit rules

Rules (software design, section 5.7) are implemented in `application/rules.py`. The audit applies them per group: `audit_group(group, options, deferred, rules=effective)` compares with the equivalences in effect, then `apply_rules` sets each difference's check, priority and deciding scope and drops what a rule turns off. Matching and baselines are unchanged; equivalences decide only whether two values count as different.

**File.** `rules.toml` (default `~/.config/continuity-ledger/rules.toml`, or `--rules PATH`; `--preset strict|standard` replaces the file's preset). `rules.example.toml` in the repository documents every section with invented names. Sections:

- `preset`: `standard` (the default for the CLI and GUI) or `strict` (every difference, the 0.1 behaviour). The Python API keeps strict when no rules are passed (`AuditOptions(rules=None)`), for compatibility.
- `[checks]`: priority per check id (`critical`, `high`, `medium`, `low`, `off`). A family name (the difference kind, for example `channels_differs`) sets all its checks at once.
- `[tolerances]`: `resolution_pct`, `duration_short_pct`, `size_low_pct`, `size_high_pct` (file size per minute against the group median).
- `[equivalent]`: `channels_when_same_language`, `channel_layout_variants` (5.1 = 5.1(side)), `resolution_class` (SD / 720p / 1080p / 2160p; a change within a class is `video_resolution_minor`), `audio_codec_when_channels_match`, `subtitle_codec` (`exact` or `text-vs-image`), `subtitle_roles_count_as_language` (SDH, forced, signs), `external_subs_count_as_embedded`, `ignore_commentary`, `untagged_as_one` (untagged vs tagged audio is one low finding), `related_title_languages` (a Catalan tag with a "Spanish" title is not a conflict).
- `[summary]`: `releases` (several release differences in one file, such as codec and resolution, become one `release_differs` line) and `varied_groups` (when most files of a group differ, minor findings become one `group_varies` line).
- `[groups]`: `specials` and `extras`, each `compare`, `audio` (audio-language checks only) or `ignore`.
- `[[require]]`: conditional language rules, `audio = LANG` or `subtitle = LANG`, `when = always | no-audio:LANG | audio:LANG`, and a priority. Forced and signs subtitles do not satisfy a subtitle requirement; SDH and external files do. With a `when` condition, untagged audio counts as the language unless `untagged` says otherwise. A missing requirement is a `required_missing` difference.
- `[libraries."PATH"]` and `[shows."NAME"]`: the same sections per library (longest matching folder) and per show folder (with or without its `[tvdb-...]` tag). A show can also be set aside with `ignore = true` and a `reason`; its group is not audited and the reason is shown instead (`GroupAudit.ignored`).

**File name pattern.** `name_pattern` (low in both presets) reduces each file name in a season or folder of at least three files to its pattern: the text before the episode number (case and punctuation ignored, bracketed tags reduced to a marker, a year kept), how the episode number is written (`S01E01`, `1x01`, `E01`/`Episode 01`, or a bare number), the shape of what follows it (a separator, title text, bracketed tags) and whether words are joined by dots. Episode titles and the content of release tags such as `[Bluray-1080p]` are not part of the pattern, since a different release is already reported by the track and video checks. When most files share one pattern, the others are reported with what differs and an example name; with no usual pattern nothing is reported.

**Checks.** Each check has a family, a label, a description, its priority under each preset and the settings that affect it. They are, by family: `unreadable`; missing tracks (`missing_audio`, `missing_audio_additional` for a third or later language, `audio_untagged`, `missing_subtitle`, `missing_subtitle_additional`); show-wide audio (`missing_audio_show`, `missing_audio_show_partial`, `dub_not_yet`); extra tracks (`extra_audio`, `extra_subtitle`); defaults (`audio_default`, `subtitle_default`); order (`audio_order`, `subtitle_order`); codecs (`audio_codec`, `subtitle_codec`); channels (`channels_fewer` on the main audio track, `channels_mono`, `channels_fewer_dub` on another language's track, `channels_more`); video (`video_resolution`, `video_resolution_minor`, `video_codec`, `video_hdr`, `video_bit_depth`, `video_missing`); `duration_short`; `file_size`; naming (`season_split`, `name_pattern`); language tags (`language_title_conflict`, `language_title_conflict_signs`, `language_from_title`); and the language-profile checks (`pref_missing_audio`, `pref_untagged_audio`, `pref_default`, `pref_missing_subtitle`). `continuity-ledger rules` lists them with both presets' priorities.

The main audio track of a group is the main-role track most files have; the default flag decides only when most files agree on it.

**Resolution.** Values are resolved per file in this order: built-in defaults, the preset, the file's global values, the longest matching library, then the show. `RuleSet.effective(path, show)` returns `EffectiveRules`, where every value is paired with the scope that set it (`preset`, `global`, `library:/path`, `show:Name`); `continuity-ledger rules --show FOLDER` prints it.

**API for the GUI.** All Qt-free:

- `load_rules(path, preset=None) -> RuleSet`; a problem raises `RulesError` with `path`, `line` and `key`. Unknown sections, keys, check ids, levels or language codes are errors, so a typo never silently turns a check off.
- Registries for building the rules editor: `CHECKS` (id to `Check`), `FAMILIES`, `TOLERANCES`, `EQUIVALENCES`, `SUMMARIES`, `GROUP_SETTINGS` (each a `Setting` with strict and standard values and allowed choices).
- `RuleSet.with_override(scope, check, priority)` and `RuleSet.with_ignored(show, reason)` return changed copies; `dump_rules(ruleset) -> str` writes TOML back (comments in an edited file are not kept).
- `Difference.rule`, `rule_source` and `priority`, and `Issue.rule` and `rule_source`, say which check and scope decided each finding; they are also in the JSON report.

**Measurement.** The *standard* preset was tuned against a real full-library audit run privately on the user's machine. Only the rules and tests with invented titles are in the repository, never counts or titles from a real library.

## 7. External tool adapters

### FFprobe

Use `ffprobe -v error -show_format -show_streams -of json` (with carefully selected additional fields as needed). Parse JSON, validate expected shapes, and tolerate missing/unknown metadata. Never build shell command strings from untrusted filenames; pass argument arrays to subprocess APIs.

### MediaInfo

Use its JSON output when available. Treat it as an optional enrichment source, not a hard runtime requirement.

### MKVToolNix

Use `mkvmerge -J` for Matroska identification and structured track information where appropriate. Use `mkvextract` for extraction and `mkvmerge` for remux/add/remove/reorder workflows. Evaluate `mkvpropedit` for metadata-only changes where it safely supports the requested field. Capability-test tool versions and supported operations.

### FFmpeg

Use FFmpeg only for stream-copy operations and extraction where MKVToolNix does not apply. Continuity Ledger never passes encoder arguments: every stream is copied (`-c copy`). Build arguments from validated operation plans. Capture stderr for diagnostics, but redact secrets and avoid logging excessive media metadata.

## 8. Operation execution and transactional safety

Treat every modification as a transaction-like workflow:

1. Re-probe source and compare it with the snapshot used to create the plan.
2. Check source/destination permissions, free space, and collisions.
3. Create a temporary output in the destination filesystem where possible.
4. Execute the selected tool using an argument list (never shell interpolation).
5. Probe the temporary output and verify expected streams, metadata, duration, and stream-copy expectations.
6. Optionally compare hashes of copied source streams where the workflow permits.
7. Commit by atomic rename when supported.
8. If replacing a source, retain a backup until the operation is confirmed and the user-defined retention period expires.
9. On failure, preserve the original and clean up temporary files only when safe.
10. Record a durable operation result.

Operations should be cancellable before commit. Once a commit begins, cancellation must not leave the source in an ambiguous state. Use a per-file lock to prevent concurrent edits to the same source.

## 9. Session storage

SQLite stores the probe cache, session metadata, scan snapshots, grouping overrides and reference files, manual matching decisions, operation plans/results, and preferences. Media files themselves are never copied into the database. Session files should remain usable when source files are temporarily offline, while clearly marking stale or unavailable paths.

**Library catalog.** `scan --catalog PATH` (also on `audit`) keeps a portable SQLite snapshot of the scanned libraries: per library root, every file's path relative to that root, size, modification time, status (`present`, `missing`, `unreadable`), first seen, last seen and last changed times, the raw ffprobe output, the external subtitle files found next to it, and the parsed streams. It contains no grouping, baselines or flags. Raw probe output is parsed again when the catalog is read, so parsing improvements apply without re-scanning. Re-scans only cover the scanned folder: new files are added, changed ones (size or date) re-probed, files no longer found marked `missing` (never deleted), and the rest of the catalog is left alone; a `--limit` scan never marks files missing. A scan history is kept in a `scans` table. Each library's scan settings are stored with it (`library_settings`), so `scan --catalog PATH` with no folder re-scans every library (or `--library NAME`) with the same settings on any computer with the media; a scan option given on the command line updates the stored value. The table is additive, so catalogs stay readable by 0.1. Scanning a folder inside a known library updates that library; scanning a parent of known libraries merges them into one library rooted at the parent, so nothing is counted twice. The catalog is also used as a probe cache, falling back to the shared probe cache.

`audit --catalog PATH --offline [FOLDER]` builds the usual reports from the catalog without reading the media, for example on a laptop with a copy of the file. `export --catalog PATH --json OUT` writes the raw data as one JSON document, or JSON Lines with `--jsonl`; `--raw` adds the ffprobe output and `--changed-since TIME|last` limits it to files added, changed or gone missing since then. A GUI is expected to open the catalog directly.

The probe cache is keyed by path, size and modification time, so re-auditing an unchanged library does not re-probe files. The database location is configurable and defaults to the user's data directory, never the scan root. The cache, sessions and reports describe the user's library and are treated as personal data.

## 10. Interfaces

### Python application interface

Expose typed service methods, for example:

- `scan_paths(paths, options) -> ScanResult`
- `group_files(scan_id, rules) -> list[MediaGroup]`
- `audit_groups(group_ids, options) -> AuditResult`
- `write_report(audit_id, format, destination) -> ReportResult`
- `compare_files(file_ids, options) -> ComparisonResult`
- `update_track_match(session_id, correction) -> ComparisonResult`
- `create_operation_plan(session_id, requested_changes) -> OperationPlan`
- `validate_operation_plan(plan_id) -> ValidationResult`
- `execute_operation_plan(plan_id, approval) -> OperationResult`

These are conceptual contracts; exact names and schemas can be finalized during implementation.

### CLI

Provide commands such as:

```bash
continuity-ledger scan /media/anime                      # probe and cache, read-only
continuity-ledger audit /media/anime --xlsx audit.xlsx    # group, compare, write report
continuity-ledger audit "/media/anime/Example Show (2020)" --reference "S01E01" --json audit.json
continuity-ledger compare file-a.mkv file-b.mkv --output comparison.json
continuity-ledger scan /media/anime --catalog ~/ledger/library.sqlite      # add or update a library
continuity-ledger scan --catalog ~/ledger/library.sqlite [--library anime]  # re-scan with stored settings
continuity-ledger audit --catalog ~/ledger/library.sqlite --offline --xlsx audit.xlsx
continuity-ledger export --catalog ~/ledger/library.sqlite --json all.json --changed-since last
continuity-ledger tools
```

The scan and audit commands never write next to the media; reports go only where the user points them. CLI editing (a later milestone) should require explicit target files and tracks, an explicit output/overwrite strategy, and should not bypass the same operation planner and validation used by the GUI.

### Desktop GUI

Section 5.6 of the software design describes what the GUI shows. Technically:

**Layering.** `gui/` holds all Qt code. It calls one Qt-free service, `application/library_view.py`, which opens a catalog, lists libraries, shows and seasons, and returns `GroupAudit` results and issues for a scope with given options (reference files, profile, grouping overrides). The CLI's offline audit uses the same service, so the CLI and GUI cannot drift apart. Qt models (`QAbstractItemModel` subclasses) only adapt those results for display; they hold no audit logic.

**Catalog access.** The GUI opens catalogs read-only (`sqlite3` URI `file:…?mode=ro`), so a copied catalog is never changed by viewing it, and a catalog on a read-only medium works. Only "Scan folder" opens it for writing, and only when the folder is reachable. A catalog whose schema is newer than the program is refused with a clear message; an older one is read if possible and never migrated silently.

**Loading and live audits.** Opening a catalog reads the library/show/season structure and per-group file counts from SQL, which is fast. Audits run in a `QThreadPool` worker and stream results group by group, so the tree fills in priorities as they arrive. Results are kept in memory per group and recomputed only for the groups affected when the user changes a reference file, profile or grouping. Expected cost from the CLI measurements: about a second of audit work per 30,000 synthetic files, plus parsing raw probe output; the GUI must stay usable while a whole-library pass runs, and the first view (one show) should appear in under a second. To be measured on real catalogs during implementation.

**File table.** One flat model with two row kinds: group sub-header rows and file rows. Sub-headers span the table (`setFirstColumnSpanned` in a `QTreeView`, or a custom delegate in a `QTableView`) and carry the group's own track column titles. Track cells are painted by a delegate from the structured track data (language, codec, channels, flags, outlier state), so the text stays compact and accessible text is generated from the same data. A `QSortFilterProxyModel` provides filtering and search; sorting is within groups, never across them.

**Large views.** Uniform row heights and lazy data, so a library-wide view of tens of thousands of rows scrolls smoothly. Collapsed groups contribute only their sub-header row.

**Session file.** A small SQLite file per catalog in the user's data directory (`~/.local/share/continuity-ledger/sessions/`), keyed by the catalog's path and library IDs. It stores reference files, grouping overrides, the chosen profile, comparison sets, and window layout. It never stores audit results, and it is personal data like the catalog. Deleting it resets the GUI choices only.

**Media reachability.** For each library, the GUI checks whether its root exists and is readable (without listing it) at startup and on demand, and shows the result. Optional path mapping lets a library recorded as `/media/anime` be found at another mount point on another computer.

**Export.** Exports call the existing report writers (`reports/xlsx.py`, `reports/text.py`) with the audit result of the current scope, in a worker with progress.

**Rules editor.** A dialog lists every check with its priority, tolerances and equivalences, and the requirements, for global, library and show scope, and writes `rules.toml` (keeping comments where possible). Changes re-audit the visible groups live. Each issue's context menu offers "Lower to low" or "Don't report this" for the show, library or everywhere, which adds the matching override.

**Hiding versus changing rules.** The GUI keeps two kinds of change apart so a one-off look never rewrites the rules file. *Hide for now* is a session-only filter: `RuleSet.hidden` (scope → check ids) is never dumped to `rules.toml`, changes no priority, and is resolved per group like the other scopes (`EffectiveRules.hidden`). `apply_rules` moves the findings of hidden checks to `GroupAudit.hidden` before release lines are folded, so hiding a codec or default check also takes it out of a "different release" line, and the GUI can count what is hidden (status bar, a grey "Hidden for now" line in the issues list, the library tree's tooltips). The issue menu lists *Hide for now* first and puts the saving actions under *Change rule (saves to rules.toml)*; on a "different release" line it offers each folded check. In the rules editor, *Try without saving* re-audits with the edited rules; the main window then shows a bar ("Trying rules that are not saved") with *Save to rules file* and *Revert*, and the mode line says "unsaved changes". Closing the editor with changes not saved asks: save, keep for this session, or discard. A right-click rule change while tried rules are in use saves only that change on top of the file's rules.

**Headers at each level.** For every show and season the file model computes the values shared by all its files (per column) and puts them in the header row; file rows return an empty display value for cells equal to the header, unless "Show all values" is on. Columns that are constant within a season are hidden for that season's rows. The computation is per group and cached with the audit result.

**Scanning from the GUI.** Each library keeps the scan settings it was scanned with in the catalog (`library_settings` table: skipped folder names, extras, sidecar subtitles, minimum size, file types, parallel reads, probe cache; `application/scan_settings.py`). The GUI's **Scan → Libraries and scan settings** dialog lists the catalog's libraries, edits their settings, adds new library folders and scans one or all with progress and Cancel. Right-clicking a library, show or season re-scans just that folder with its library's settings. Scans run in a worker; a cancelled scan keeps what it recorded and marks nothing missing. Only scanning and saving settings open the catalog for writing; the view reloads it afterwards. A folder that is not reachable on this computer disables scanning with the reason, and the settings can still be saved for a scan elsewhere. Settings saved to a catalog opened over a network mount (for example the server's own file over SSH) are used by the next CLI scan of that file; because SQLite file locking is unreliable on such mounts, settings must not be saved while a scan is writing to the same file.

**Settings.** Recent catalogs, profiles path and path mappings are stored in `~/.config/continuity-ledger/gui.toml`, not in Qt-specific registries, so they are readable and portable.

### Future Ledgarr integration

Prefer direct use of the Python application/service layer when both applications run in a compatible environment. If process isolation, independent deployment, or versioning requires it, expose a local authenticated API or worker protocol. Do not make Ledgarr automate the GUI or parse human-readable CLI output.

Division of responsibility: Continuity Ledger finds and describes inconsistencies; Ledgarr (later) adds language policies, Sonarr/Radarr context and replacement searches on top of Continuity Ledger's audit results. Continuity Ledger has no Arr-specific code.

## 11. Concurrency and performance

- Run probes and media operations in worker threads/processes, not on the GUI event loop.
- Bound concurrent FFprobe processes to avoid disk thrashing.
- Use a task queue with progress, cancellation, and per-file locks.
- Cache probe results and invalidate when file identity changes.
- Avoid loading full media files into memory.
- Keep memory flat for large libraries: a catalog scan stores each file as soon as it is probed (committing every 200 files, so an interrupted scan keeps its progress) and keeps only unreadable files in memory; XLSX reports use openpyxl's write-only mode and the JSON report is written group by group. Measured on synthetic data: 30,000 files audited with XLSX and JSON reports in about 240 MB.
- Audit results are not stored. The audit takes about a second for 30,000 files, so a GUI recomputes it from the catalog for whatever it shows; only reports are slow to write.
- Stream tool output and cap retained diagnostic logs.
- Profile before introducing native extensions or rewriting components in a lower-level language.

## 12. Dependency and packaging strategy

Changed in v0.5: the GUI ships as native bundles with everything included, instead of a GUI `.pyz` that downloads Qt on first start (the v0.4 plan). The bundles need no network, no Python and no FFmpeg on the user's computer, which is what users asked for; the download-on-first-start design is dropped.

**Release files.** The release workflow (`.github/workflows/release.yml`) builds every file for each pull request, so packaging breakage shows before a tag, and attaches them to a draft release for a `v*` tag:

| File | Built by | Contents |
| --- | --- | --- |
| `continuity-ledger-<v>.pyz` | `tools/build_pyz.py` | All Python code including `gui/`, plus openpyxl. Runs with any Python 3.11+; `gui` imports PySide6 only when asked for. Needs ffprobe from the system. |
| `continuity_ledger-<v>-py3-none-any.whl`, sdist | `python -m build` | The package; `[gui]` extra adds PySide6. |
| `continuity-ledger-gui-<v>-x86_64.AppImage` | `tools/build_bundle.py` on AlmaLinux 9 | PyInstaller folder with both executables, Qt, the X11/Wayland platform plugins and the libraries they need, ffprobe, licenses. |
| `continuity-ledger-gui-<v>-windows-x64.zip` | `tools/build_bundle.py` on Windows | The same folder for Windows, zipped. Portable: no installer, no registry. |
| `SHA256SUMS` | release job | Checksums of all of the above. |

**Bundle layout.** `packaging/continuity-ledger.spec` builds one PyInstaller folder (`onedir`, which starts much faster than `onefile` with Qt) with two executables over the same files: `continuity-ledger-gui` (windowed on Windows) and `continuity-ledger` (console). Both run `packaging/entry.py`, which starts the CLI for the `continuity-ledger` executable or when the first argument is a CLI command (`audit`, `scan`, `export`, `rules`, `tools`, or `cli …`), and the GUI otherwise. The AppImage's `AppRun` starts the GUI executable, or the CLI when the AppImage is called through a symlink named `continuity-ledger`. The CLI path never imports Qt, so the AppImage works on a headless server. Unused Qt modules (QML, Quick, network, multimedia, PDF, WebEngine) are excluded.

**Build base and compatibility.** The Qt wheels need glibc 2.34, so the AppImage is built on AlmaLinux 9 (glibc 2.34) and runs on Ubuntu 22.04, Debian 12, RHEL 9, current Fedora and newer. PyInstaller bundles the X11 helper libraries (`libxcb-cursor`, `libxkbcommon-x11`, the `xcb-util` family), fontconfig, freetype, D-Bus and GLib, and leaves out what must match the user's graphics driver (libGL, libEGL, libdrm, `libxcb`, `libwayland-*`), which every desktop has. The AppImage uses the static type-2 runtime, so it needs no `libfuse2`; without FUSE it runs with `--appimage-extract-and-run`. Only x86-64 is built for now; aarch64 Linux and macOS can be added as further jobs.

**Checks in CI.** Each bundle is started in the workflow: `--version`, `tools` (and that the bundled ffprobe is the one found), and the GUI's `--self-test`, which loads the demo catalog in a hidden window and exits non-zero if its audit does not finish. The AppImage runs on the offscreen and the X11 (Xvfb) platforms, then in plain `debian:12`, `ubuntu:22.04` and `fedora` containers with only the graphics libraries installed, and scans and audits generated test files. The Windows zip runs both executables on the native `windows` platform. The test suite also runs on Windows.

**Pinned inputs.** `packaging/requirements-bundle.txt` pins PyInstaller, PySide6 and openpyxl. ffprobe comes from the static LGPL builds of FFmpeg's release branch by BtbN/FFmpeg-Builds (currently `n8.1`), checked against that release's `checksums.sha256`; the build moves with that branch's fixes, and the archive name and checksum used are recorded in the bundle's `licenses/THIRD-PARTY.txt`.

**ffprobe lookup.** `infrastructure/ffprobe.py` uses, in order: `$CONTINUITY_LEDGER_FFPROBE`; in a frozen build, `tools/ffprobe` next to the executable; `ffprobe` on `PATH`. A packaged build therefore always probes with the version it was tested with, unless the user chooses otherwise.

**Licenses.** Continuity Ledger is MIT. Qt and PySide6 are LGPL v3 and ship unmodified as separate shared libraries that a user can replace; FFmpeg's ffprobe is an LGPL build run as a separate program. Each bundle carries `licenses/` with the license texts (LGPL v3 and GPL v3 from `packaging/licenses/`, FFmpeg's, openpyxl's) and `THIRD-PARTY.txt` with versions and source links. The `.pyz` contains only MIT code.

**Signing.** The Windows executables are not code-signed, so SmartScreen may warn on first start; the README explains it. Signing needs a certificate and is a later decision.

The application should detect required external binaries and their versions at startup.

- FFprobe: required for baseline scanning.
- MKVToolNix: recommended for comprehensive Matroska editing.
- FFmpeg: optional, for stream-copy operations outside Matroska.
- MediaInfo: optional enrichment.

The GUI should remain useful for scanning/comparison when optional editing tools are absent, while clearly disabling unsupported operations. Provide installation guidance per platform. Bundles include ffprobe (LGPL build, see above); any further bundled tool needs the same review of its redistribution terms and license obligations. Do not assume the MIT license of this repository changes third-party licenses.

## 13. Security

- Never invoke subprocesses through a shell with interpolated user-controlled paths.
- Validate paths and operation parameters.
- Restrict file access to user-selected locations where feasible.
- Do not expose a network listener by default.
- Treat media metadata and filenames as untrusted input.
- Avoid automatic execution of embedded attachments or scripts.
- Keep backups and temporary outputs in predictable, permission-restricted locations.

## 14. Testing

- Unit tests for rule resolution (preset, global, library, show), tolerances, equivalences, conditional requirements and rules-file validation.
- Unit tests for language normalization, matching scores, grouping rules, baseline selection (majority, reference file, ties), difference detection, and operation planning.
- Report tests: XLSX column widths, row heights, no wrapping, sheet names, and outlier markers.
- Integration tests against multiple FFprobe/MKVToolNix/FFmpeg versions.
- Test files for missing metadata, unusual language tags, duplicate tracks, commentary, forced subtitles, and mixed codecs.
- Failure injection for full disks, permission errors, interrupted subprocesses, and invalid output.
- Verify that failed operations never destroy the original.
- GUI tests with pytest-qt on the `offscreen` Qt platform, against a catalog built from invented fixtures: opening a catalog read-only, tree counts, sub-header rows, issue grouping and selection, reference-file and profile changes, and later pending-operation review. Most logic is tested through `library_view.py` without Qt.
- Golden JSON fixtures for stable probe parsing.
- Test media is small and generated (for example with FFmpeg test sources) or redistributable. Fixtures, examples and sample reports use invented show and movie titles only, and no real library data, scan output or spreadsheets from a user's library are committed to the repository.

## 15. Open technical decisions

- Minimum supported Qt version (proposed: PySide6 6.5 LTS or newer, on Python 3.11+).
- Whether to add aarch64 Linux and macOS bundles, and whether to sign the Windows executables.
- Whether MediaInfo is installed separately or included in selected packages.
- Exact track matching algorithm and confidence thresholds.
- Majority threshold for choosing a baseline, and how many track groups per type the Files sheet shows before folding the rest into the Tracks sheet.
- Whether one-off differences within a group (for example a single episode with an extra commentary track) should be visually separated from missing tracks.
- Whether the first release persists sessions in a global SQLite database or portable project/session files.
- Which non-MKV containers receive editing support in the first release.
- Whether Ledgarr imports the Python package directly or communicates with a worker service.
