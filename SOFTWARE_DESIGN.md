# Continuity Ledger — Software Design Document

**Status:** Draft  
**Version:** 0.5  
**License:** MIT

## 1. Purpose

Continuity Ledger is a standalone tool for inspecting and comparing the tracks contained in video files, and for making deliberate, safe changes to them.

It has two central workflows:

1. **Consistency audit.** Scan a library, group files by show and season (or by folder), and make it easy to see which files differ from the rest of their group. A typical example: most episodes of a season have two audio tracks, but a few have only one.
2. **File comparison.** Compare several files the user chooses, such as different versions of the same movie or episode, and align their tracks side by side.

Continuity Ledger is useful without a media server, database server, Docker installation, or *Arr integration. Libraries built by automated tools such as Sonarr and Radarr are a primary use case, but Continuity Ledger never talks to those tools.

## 2. Product goals

1. Make differences between related media files easy to see at a glance.
2. Match equivalent tracks across files without relying only on codec or track order.
3. Stay neutral: describe what a file contains and how it differs from its group, without judging which language, codec or default track is "correct".
4. Be read-only by default. Changes happen only when the user deliberately chooses a specific change for specific files.
5. Make track-level edits safer than invoking command-line tools by hand.
6. Support automation through a CLI, and keep the analysis engine reusable by other software, including Ledgarr.
7. Never re-encode video or audio.

## 3. Target users and use cases

### Target users

- Home-media administrators whose libraries are filled by automated download tools and who want to spot inconsistent grabs.
- Collectors comparing releases, encodes, remuxes and editions.
- Users who want to standardize track names, languages, flags and ordering, one deliberate change at a time.
- Advanced users who want repeatable CLI reports.

### Primary use cases

- Find the episodes of a season whose audio or subtitle tracks differ from the other episodes (for example, a single-audio episode in an otherwise dual-audio season).
- See which track is default in each file, and spot files where that differs from the rest of the group.
- Compare two or more files believed to represent the same movie or episode.
- Find duplicate or near-equivalent tracks.
- Produce a readable spreadsheet report and a machine-readable report of a library or folder.
- Fix a specific file deliberately: change a language tag, title or flag, reorder, remove, extract or add a track.

## 4. Scope

### In scope

- Folder and file selection, with recursive scanning of a library root.
- File/container and stream metadata extraction (video, audio, subtitles, attachments, chapters where supported).
- Automatic grouping of files by show and season, or by folder, with manual correction.
- Manual comparison sets chosen by the user.
- Cross-file track matching and per-group outlier detection.
- Spreadsheet (XLSX), CSV and JSON reports.
- Track metadata and flag editing, and track extraction, addition, removal and reordering where supported, always as deliberate, reviewed operations.
- Remux-based editing that never re-encodes streams.
- Session save/restore and operation history.
- CLI for scanning, auditing, comparing and reporting.
- Optional language profiles (opt-in): per library or show, a primary audio language, optional secondary languages, an expected default and expected subtitles. Files are labelled (dual, Japanese only, English only, ...) and files that do not meet the profile are reported. Without a profile the audit is neutral, exactly as before. Changed in v0.3 at the user's request; previously language preferences were left entirely to Ledgarr.
- A desktop GUI over the same core, after the CLI and reports.

### Out of scope

- Any re-encoding, including generating new audio tracks. (Audio-variant generation is a Ledgarr feature.)
- Acting on language preferences: searching for, grabbing or choosing replacement releases, or editing files to match a profile. (Ledgarr feature.)
- Searching for, downloading or re-grabbing replacement releases. Continuity Ledger reports the files; the user or Ledgarr acts on them.
- Sonarr, Radarr, Recyclarr or media-server integration.
- File renaming and metadata-provider lookups (TheTVDB, TMDB). Library tools already handle naming.
- Subtitle text editing, translation, synchronization or OCR.
- General video editing or conversion.
- Automatic deletion of source files.
- Unattended or library-wide batch editing.

## 5. Core user experience

### 5.1 Audit workflow (CLI first)

1. User points Continuity Ledger at a library root, or at one show or season.
2. The scan probes every video file. Media is only read.
3. Files are grouped by show and season using the folder layout, for example `Show Name (Year)/Season 01/`. Files outside a season folder are grouped by their parent folder. Movies are grouped by library folder, where per-group outliers are less meaningful and the report is mainly an inventory.
4. For each group, Continuity Ledger aligns tracks, works out the most common track layout, and marks files that differ from it.
5. The user opens the spreadsheet report, or the GUI later, and sees the outliers highlighted.
6. Optionally, the user picks a specific file and queues a deliberate change (section 5.5).

### 5.2 Comparison workflow

1. User selects specific files.
2. Tracks are aligned and differences shown, exactly as in a group, without needing a folder structure.

### 5.3 How outliers are determined

Continuity Ledger is descriptive, not prescriptive. For each group it determines a **baseline** and reports how each file differs from it.

- **Majority (default):** the most common track layout in the group is the baseline.
- **Reference file:** the user names one file whose layout is the baseline for its group. This handles groups where the majority is not what the user wants to compare against.
- **Ties and small groups:** when no layout is clearly most common, Continuity Ledger reports the layouts it found side by side instead of naming one as the baseline.

A difference is a fact ("this file has 1 audio track; most files in this season have 2"), never a judgement about which is correct.

Differences reported include:

- Missing or extra audio/subtitle tracks compared with the baseline.
- Different track language, including `und` (undetermined), which is treated exactly like any other language value.
- Different default or forced track.
- Different track order.
- Different channel layout or codec within an otherwise equivalent track.
- Different video resolution, codec, HDR format or bit depth.
- Tracks with ambiguous identity that could not be matched confidently.

Continuity Ledger does not warn about a language being untagged, and does not suggest retagging. Some media legitimately has no spoken language.

### 5.4 Comparison view and report layout

- One row per file.
- General columns: show, season, file name, container, duration, size, video properties.
- Audio and subtitle tracks are shown in aligned track groups: equivalent tracks share columns even when codecs differ, and a missing track leaves its cells empty.
- In the spreadsheet, each track is one compact cell (for example `jpn · aac · 2.0 · default`) and episode names are shortened by removing text shared by the whole season, so the sheet reads at a glance. The JSON and CSV reports keep every property as its own field for other tools.
- Default and forced status are shown as flags on the track. They are properties, not identity.
- Commentary and accessibility tracks are distinguished by role.
- Outlier cells are marked with both shading and a text symbol, so the report does not rely on colour alone.
- Rows have fixed height and columns fixed widths. Text never wraps; long values are truncated in view, with the full value available elsewhere (detail sheet, tooltip or cell note).

Example compact track label in the GUI: `English (EN) ★ 2ch AAC`, with accessible text for icons and flags.

### 5.5 Editing workflow

Editing is secondary to auditing and is always deliberate:

- The user selects specific files and tracks and chooses a change. Nothing is applied library-wide by default.
- Batch actions on a track group must list the exact files and tracks they affect before anything is queued.
- Changes are queued, never applied as the user edits a field.
- The review screen shows the before/after state, the processing method (metadata-only edit or remux) and any limitations.
- The user chooses an output strategy:
  - Write to a selected output folder (the default; required when the library is mounted read-only).
  - Write to a new file beside the source.
  - Replace the source only after successful output validation, with backup safeguards.
- For an output folder, the user chooses whether to write changed files only or all files in the set.

### 5.6 Desktop GUI

Added in v0.4. The GUI is a viewer over the library catalog first; editing comes later through the same queue and review rules as section 5.5.

**Opening data.** The user opens a catalog file (`File → Open catalog`, or a recent one). The GUI never needs the media to show a library: a catalog copied to a laptop works exactly like the original, and nothing is written into it. When the library's media folders are reachable, a status indicator says so and media-only actions (re-scan a folder, play/reveal a file, edits) become available; when they are not, those actions are disabled with a reason, never hidden. A folder or single file can also be scanned straight into a new catalog from the GUI.

**Main window.**

```text
┌──────────────────────────────────────────────────────────────────────────────┐
│ Catalog: library.sqlite · offline · scanned 2 days ago     [Filter…] [Profile]│
├───────────────────┬──────────────────────────────────────────────────────────┤
│ Libraries         │ ▼ Example Show (2020) — 3 seasons · 2 high · 5 medium    │
│ ▼ anime     ▲12   │     1080p hevc 10-bit · audio jpn ★ aac 2.0, eng aac 2.0 │
│   ▼ Example Show  │   ▼ Season 01 — 12 files · 1 high                        │
│       Season 01 ▲1│     E01                 │            │ 23:40 │ 1.1 GB    │
│                   │   ≠ E07  ▲ high         │ eng: — ≠   │ 23:40 │ 0.9 GB    │
│       Season 02   │     …                                                    │
│ ▶ cartoons  ▲4    │   ▶ Season 02 — 12 files · no differences                │
│ ▶ shows           ├──────────────────────────────────────────────────────────┤
│ ▶ movies          │ Issues (Season 01)  │ Details: E07                       │
│                   │ ▲ High  Missing audio│ Video  hevc 10-bit 1080p SDR       │
│                   │   eng · E07          │ Audio  #1 jpn aac 2.0 default      │
│                   │ ● Medium …           │ Subs   #2 eng ass signs …          │
└───────────────────┴──────────────────────┴───────────────────────────────────┘
```

- **Navigation tree** (left): library → show → season (or folder), each with its highest priority and issue count, so problem areas stand out without opening them. Selecting a node shows everything below it.
- **File table** (centre): files under a **header at each level** (library, show, season). A header holds everything its files have in common, and the rows below it show only what is unique to each file, so nothing is repeated down the list:
  - *Show header:* the show name, season count, issue counts by priority, and the values every episode shares (for example `1080p · hevc 10-bit`, `audio: jpn ★ aac 2.0 · eng aac 2.0`, `subs: eng full · eng signs`).
  - *Season header:* the season, file count, baseline (or "no common layout"), issue counts, and what the season's files share that the show header does not already say.
  - *File rows:* the short episode name, status, then only the columns where files in that season differ, plus length and size. A cell that matches the header is left blank; a cell that differs shows its value with shading and `≠`. A column that is the same for every file in the season moves into the season header instead of taking up width.
  - A "Show all values" toggle fills every cell, like the spreadsheet. Headers collapse. Track columns are aligned per season, so a header carries its own column titles. Cells use compact track text plus icons for default (★), forced, commentary and SDH, each with accessible text. Fixed row height, no wrapping, full values in tooltips and the details pane.
- **Issues panel**: the selected scope's issues **grouped by priority** (critical, high, medium, low), each group collapsible, merged runs shown as "E04–E09". Selecting an issue selects its files in the table. Filters: priority, difference kind, library, language status, and text search over show and file names.
- **Details pane**: every stream of the selected file with all its properties, its matched track group and why it matched, external subtitle files, catalog status (present, missing, unreadable; first seen, last changed) and the file's path.
- **Overview** (start page for a catalog): issue counts by library and priority, the shows with the most high-priority issues, files changed or gone missing since the last scan, and unreadable files.

**Live audits.** The audit runs from the catalog for what is shown, in the background, so the window stays responsive. Choices that change the result apply immediately and are not written to the catalog: pick a **reference file** for a group, switch the **language profile** on, off or to another profile, or regroup a folder. These choices are saved in a separate GUI session file (technical design, section 10, Desktop GUI), so they survive restarts and can be thrown away.

**Comparison.** The user selects any files (across seasons or libraries, for example two versions of a movie) and opens them as a comparison set, shown in the same table with aligned tracks and the first file or a chosen one as reference.

**Export.** The current scope (a season, a show, a library or a comparison set), with the current reference files and profile, can be exported to XLSX, CSV or JSON through the existing report writers, so the spreadsheet and the GUI always agree.

**Not in the first GUI release.** Editing and the edit queue (until the editing core exists), playing media, and any network access. The GUI does not replace the CLI; every analysis it shows is also available from the CLI.

### 5.7 Audit rules: what is noted, and how important it is

Added in v0.4 at the user's request. The user decides which differences are reported and at what priority. Rules are a separate, optional layer like language profiles (section 4): with no rules file the built-in defaults apply, and every default is visible and can be changed.

- **Every check is a rule** with a priority: critical, high, medium, low, or off (not reported). Today's fixed priorities (technical design, section 6b) become the default rule table.
- **Tolerances** where an exact comparison is too strict: resolution within a percentage (for example 10%, so a 704-pixel-wide crop matches 720), duration, and **file size**: report a file unusually small or large for its group (for example under 50% or over 200% of the group's median size per minute).
- **Equivalences**, so differences the user does not care about are not reported: stereo vs 5.1 when the language matches, `5.1` vs `5.1(side)`, any audio codec when channels match, subtitle codecs except text vs image, SDH/forced/signs variants counting as that language, external subtitle files counting the same as embedded ones, commentary tracks ignored.
- **Conditional language rules**, building on profiles: "an English audio track is required", "an English subtitle is always required", or "an English subtitle is required only when there is no English audio".
- **Scope**: rules apply everywhere, per library, or per show, like profiles (a show override wins over a library rule).
- **Presets**: *standard*, the default, leaves out the usual noise found in the analysis of a real library audit (subtitle variants, untagged vs tagged audio, small crops, format changes within text or image subtitles, commentary, extra subtitle languages, bit depth), folds release differences into one line and sets Specials and extras folders aside. *Strict* reports every difference, as 0.1 did. The user starts from a preset and changes single rules.
- **File naming** (added at the user's request): a season whose episodes sit in two folders of one show (`Season 1` and `Season 01`) is audited as one season and the split is reported, and a file named differently from the rest of its season (another show name, episode number style or layout, for example a fansub name in a season of Sonarr-named files) is reported. Both are low priority by default; release tags in brackets are not compared.
- **Known-bad shows** can be set aside with a reason (for example "only VHS rips exist"); the GUI and reports show the reason instead of its issues.
- **Explained**: every issue names the rule that produced it, so the user can see why it was reported and change that rule directly (in the GUI: right-click an issue, "Lower to low" or "Don't report this", for this show, this library or everywhere).
- **Hiding is not changing a rule** (added at the user's request): the GUI can hide a check's findings for now, for a show, a library or everywhere, without saving anything. Hidden findings are counted and shown as hidden, never silently dropped, and come back with one click or on the next start. Changing a rule is a separate, clearly labelled action that saves the rules file; rules tried in the editor without saving are marked as unsaved until saved or reverted.

The engine stays descriptive: rules decide what is shown and how prominently, never which file is correct, and nothing is changed in the media. The CLI and the GUI read the same rules file, so a report and the GUI agree.

## 6. Track matching principles

Track matching is a best-effort classification, not an assumption that track N in one file equals track N in another.

Candidate signals:

- Stream type (audio, subtitle, video).
- Language, including normalized language codes; `und` is a language value like any other.
- Track title and role (commentary, descriptive audio, SDH/HI, forced, signs/songs).
- Channel count and layout for audio.
- Codec and technical properties as supporting evidence only.
- Duration and other stream characteristics.

Codec differences must not prevent otherwise equivalent tracks from aligning. Default and forced flags never define track identity. Matching gives a confidence level and the reason for each match, and the user can override a match.

## 7. Supported editing operations

- Set language.
- Set track title/name.
- Set default and forced flags.
- Set commentary and hearing-impaired/visual-impaired dispositions where supported.
- Reorder tracks.
- Extract tracks.
- Add tracks from another file or an extracted source.
- Remove tracks.

Every operation is either metadata-only or a stream-copy remux. No operation decodes or re-encodes a stream.

## 8. Safety, privacy and data integrity

- Scanning, auditing and comparison never modify media.
- No operation happens because a user edits a field in the UI.
- Every operation is in a pending queue and reviewed before execution.
- Revalidate source file identity and track mapping right before applying changes.
- Process to a temporary output and validate it before commit.
- Preserve the original on failure.
- Record operation parameters, tool versions, timestamps, input/output paths and results.
- Detect insufficient disk space and destination collisions before starting.
- Never silently overwrite an existing destination.
- Warn when a format cannot preserve a requested property.
- Reports, sessions and logs describe the user's library and are personal data. They are written only to locations the user chooses, never uploaded, and must not be committed to the project repository. Examples, tests and fixtures use invented titles only.

## 9. File-format strategy

MKV/Matroska is the primary target for track editing because MKVToolNix supports a broad range of track-level operations. Other containers are inspected where FFprobe supports them, and editing capability is determined per operation and format. Files that can be inspected but not safely edited stay in the report and are marked read-only.

## 10. Reports

- **XLSX:** one sheet per library scan with show and season columns (not one sheet per show), a frozen header row and filters; an **Issues** sheet with one row per difference (file, group, what differs, baseline value, file value); a long-format **Tracks** sheet with one row per track, so files with many subtitle tracks do not widen the main sheet; and a **Summary** sheet per group with its own column layout.
- **CSV:** the main table and the issues list.
- **JSON:** a stable, versioned schema with files, streams, groups, baselines and differences, intended for scripts and for Ledgarr.

## 11. CLI requirements

The CLI exposes stable, documented commands for:

- Scanning files and folders.
- Auditing groups for consistency.
- Comparing an explicit set of files.
- Exporting XLSX, CSV and JSON reports.
- Inspecting installed tools and capabilities.
- Validating a proposed operation plan.

Editing commands require explicit arguments (target files, tracks and an output path) and a confirmation step or `--yes` flag. The CLI returns meaningful exit codes and offers machine-readable output.

## 12. Non-functional requirements

- Linux first. Other desktop platforms can follow; avoid Linux-only assumptions in the core and the GUI.

**Downloads.** Changed in v0.5. Each release has, for everyone: a Linux AppImage and a portable Windows zip that hold the GUI and the CLI with Python, Qt and ffprobe included, so nothing needs installing and no network is used; and the CLI as a single `.pyz` that needs only Python 3.11+ and ffprobe from the system (it also opens the GUI when Qt for Python is installed), plus a wheel. The AppImage runs headless too, so the same file can scan on a server and show the catalog on a desktop. Linux is the main platform; the Windows build is tested in CI; macOS can use the `.pyz`. (v0.4 planned a GUI `.pyz` that downloads Qt on first start; it was replaced by these bundles.)

- Works headless (CLI and reports) as well as on a desktop (GUI).
- Scans of large libraries (thousands of files) are practical: probe results are cached and unchanged files are not re-probed.
- Path mapping: the same library may be mounted at different paths in different environments; reports can show paths relative to the scan root.
- Responsive UI while scans and operations run in background workers; cancellation where safe.
- Clear progress and error reporting; one unreadable file never stops a scan.
- Deterministic, testable comparison logic.
- No network connection required.
- Scanning and viewing can be on different computers: the CLI scans where the media is and keeps the catalog current; the GUI opens that catalog, shared or copied, without media access, and never writes to it by viewing.
- Accessible labels for icons and status indicators.

## 13. Success criteria

The first release (CLI) is successful when a user can scan a library root, get a spreadsheet that shows each season's track layouts with outliers clearly marked and easy to read, and get the same results as JSON and CSV, without any media being modified.

The read-only GUI is successful when a user can open a copied catalog on another computer with no media access, find every high-priority issue in a library within a few clicks, see why a file is an outlier, and get the same results the CLI reports. A later release adds deliberate track edits: select specific files, queue supported edits, review the exact changes, execute them without damaging originals on failure, and record the result.

## 14. Release plan

1. **Audit CLI (0.1.0, released):** scanning, probe cache, catalog, grouping, track matching, baselines and differences, XLSX/CSV/JSON reports.
2. **Audit rules and read-only desktop GUI (0.2.0):** rule table, tolerances, equivalences, conditional language rules, presets (section 5.7); the GUI's catalog view, navigation tree, file table with headers at each level, issues by priority, details, rules editor, hide for now, and scanning with stored scan settings (section 5.6); AppImage and portable Windows releases. Moved ahead of editing in v0.4 (confirmed), because it is useful on its own and needs no media access.
3. **GUI completion (proposed 0.3):** reference files, language profiles and grouping changes in the GUI, comparison sets, export, the overview page and the session file (section 5.6).
4. **Editing core:** operation plans, review output, metadata-only edits through MKVToolNix, then remux-based edits, from the CLI.
5. **GUI editing:** edit queue, review screen and match correction in the GUI, over the editing core.
