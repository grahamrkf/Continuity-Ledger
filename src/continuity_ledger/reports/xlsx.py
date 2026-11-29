"""Fixed-layout XLSX report: fixed widths, fixed row height, no wrapping."""

from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from continuity_ledger.domain.models import AuditResult
from continuity_ledger.reports import tables
from continuity_ledger.reports.tables import Table

ROW_HEIGHT = 15
HEADER_FILL = PatternFill("solid", fgColor="263B53")
HEADER_FONT = Font(bold=True, color="FFFFFF")
DIFF_FILL = PatternFill("solid", fgColor="F8D7A8")  # cell differs from the group baseline
ROW_FILL = PatternFill("solid", fgColor="FDF1E0")  # file has at least one difference
BAND_FILL = PatternFill("solid", fgColor="F2F5F8")  # every other group, to separate seasons
LEVEL_FILLS = {
    "critical": PatternFill("solid", fgColor="C0392B"),
    "high": PatternFill("solid", fgColor="E67E22"),
    "medium": PatternFill("solid", fgColor="F4D03F"),
    "low": PatternFill("solid", fgColor="D6E4F0"),
}
LEVEL_FONTS = {
    "critical": Font(bold=True, color="FFFFFF"),
    "high": Font(bold=True, color="FFFFFF"),
    "medium": Font(bold=True, color="1F1F1F"),
    "low": Font(color="1F1F1F"),
}
NO_WRAP = Alignment(wrap_text=False, vertical="center", shrink_to_fit=False)
RIGHT = Alignment(wrap_text=False, vertical="center", horizontal="right")
CENTER = Alignment(wrap_text=False, vertical="center", horizontal="center")
HEADER_ALIGN = Alignment(wrap_text=False, vertical="center")
THIN = Side(style="thin", color="D5DBE1")
GRID = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
MISSING_FONT = Font(color="9AA3AD")
OK_FONT = Font(color="2E7D32")
DIFF_FONT = Font(bold=True, color="1F1F1F")


def _cell(ws, value, font=None, fill=None, alignment=NO_WRAP, border=None):
    cell = WriteOnlyCell(ws, value=value)
    cell.alignment = alignment
    if font is not None:
        cell.font = font
    if fill is not None:
        cell.fill = fill
    if border is not None:
        cell.border = border
    return cell


def _setup(ws, table: Table, freeze: str, border=None) -> None:
    """Widths, row height, frozen panes, filter and header row. Must come before the data rows."""
    ws.sheet_format.defaultRowHeight = ROW_HEIGHT
    ws.sheet_format.customHeight = True
    for i, column in enumerate(table.columns, 1):
        ws.column_dimensions[get_column_letter(i)].width = column.width
    ws.freeze_panes = freeze
    if table.rows:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(table.columns))}{len(table.rows) + 1}"
    ws.append([_cell(ws, c.header, HEADER_FONT, HEADER_FILL, HEADER_ALIGN, border) for c in table.columns])


def _write_sheet(ws, table: Table, freeze: str = "A2", priority_col: str | None = None) -> None:
    """Write a table row by row (write-only workbook: low memory for large libraries)."""
    _setup(ws, table, freeze)
    keys = [c.key for c in table.columns]
    marked: dict[int, set[str]] = {}
    for r, key in table.marked:
        marked.setdefault(r, set()).add(key)
    for r, row in enumerate(table.rows):
        fill = ROW_FILL if r in table.flagged_rows else None
        marks = marked.get(r, ())
        cells = []
        for key, value in zip(keys, row):
            font, cell_fill, align = None, DIFF_FILL if key in marks else fill, NO_WRAP
            if key == priority_col and value in LEVEL_FILLS:
                font, cell_fill, align = LEVEL_FONTS[value], LEVEL_FILLS[value], CENTER
            cells.append(_cell(ws, value, font, cell_fill, align))
        ws.append(cells)


def _write_overview(ws, table: tables.Overview) -> None:
    """Files sheet: one cell per track, banded by group, outliers shaded and marked."""
    keys = [c.key for c in table.columns]
    _setup(ws, table, "D2" if "language" in keys else "C2", GRID)
    kinds = [c.kind for c in table.columns]
    marked: dict[int, set[str]] = {}
    for r, key in table.marked:
        marked.setdefault(r, set()).add(key)
    for r, row in enumerate(table.rows):
        banded = table.group_of_row[r] % 2 == 1
        level = table.levels[r]
        marks = marked.get(r, ())
        cells = []
        for i, (key, value) in enumerate(zip(keys, row)):
            align = RIGHT if kinds[i] == "number" or key == "duration" else NO_WRAP
            font, fill = None, BAND_FILL if banded else None
            if value == tables.MISSING:
                font, align = MISSING_FONT, CENTER
            if key == "status":
                align = CENTER
                if level:
                    font, fill = LEVEL_FONTS[level], LEVEL_FILLS[level]
                elif value == "ok":
                    font = OK_FONT
            if key in marks:
                font, fill = DIFF_FONT, DIFF_FILL
            cells.append(_cell(ws, value, font, fill, align, GRID))
        ws.append(cells)


def _write_issues(ws, table: tables.IssueSheet) -> None:
    _write_sheet(ws, table, freeze="E2", priority_col="priority")


def _legend(ws, result: AuditResult) -> None:
    lines = [
        ("Continuity Ledger audit", ""),
        ("Scan root", result.root),
        ("Grouping", str(result.meta.get("grouping", ""))),
        ("Reference", str(result.meta.get("reference") or "")),
        ("Generated", str(result.meta.get("generated", ""))),
        ("Tracks sheet", "included" if result.meta.get("tracks_sheet", True) else
         f"left out (more than {TRACKS_SHEET_LIMIT} files); use --tracks, or the JSON/CSV reports"),
        ("", ""),
        ("Status column", "ok = matches its group's baseline; crit / high / med / low n = n issues, the most"
                          " important of which has that priority (see Issues); no baseline = no clear majority"
                          " layout; single = only file in its group; inventory = single files, not compared"),
        ("Priority", "critical: unreadable. high: much shorter than the season, missing an audio track, the"
                     " season's main subtitle or audio channels the season has, lacks the profile's preferred"
                     " audio. medium: codec, video, order, tag and title disagree, missing additional subtitle"
                     " languages, preferred audio not default. low: default flag, extra tracks, language read"
                     " from title, untagged instead of tagged audio, the show's most recent undubbed episodes"),
        ("Language profile", str(", ".join(result.meta.get("profiles") or []) or "none (neutral audit)")),
        ("Language column", "only with a language profile: dual = primary and secondary audio; jpn only /"
                            " eng only = just that language; untagged = only untagged audio; no eng = only other languages"),
        ("Issues sheet", "sorted by priority; consecutive episodes with the same difference are one row."
                         " The CSV issues file lists every file separately"),
        ('"English"', "the language tag is missing; the language was read from the track title"),
        ('"text" at the end', "the track title, shown only when it adds something (e.g. a different language"
                              " or a group name)"),
        ("ext", "an external subtitle file next to the video (e.g. Episode.en.srt)"),
        ("≠ and shaded cell", "this value differs from the group's baseline; the Issues sheet says exactly how"),
        ("Banding", "alternate seasons/groups are banded so each block of rows reads as one group"),
        ("—", "the track is missing from this file"),
        ("Track cell", "language · role (if not main) · codec · channels (audio) · default / forced / HI"),
        ("Episode", "the file name without the text every file in the season shares (show name, release tags);"
                    " the full name is in the File name column"),
        ("Track layouts", "the audio and subtitle tracks of a file, in order. Files with the same track layout"
                          " can still differ in video, codec or default track; those show in Files differing"
                          " and on the Issues sheet"),
        ("Flags (Tracks sheet)", "D default, F forced, C commentary, HI hearing impaired, VI visually impaired"),
        ("Audio 1, 2 ... / Subtitle 1, 2 ...", "track groups of the row's own season, most common first;"
                                              " extra groups are counted in +A / +S and listed on the Tracks sheet"),
    ]
    ws.column_dimensions["A"].width = 24
    ws.column_dimensions["B"].width = 120
    for i, (a, b) in enumerate(lines):
        ws.append([_cell(ws, a, Font(bold=True, size=13) if i == 0 else None), _cell(ws, b)])


TRACKS_SHEET_LIMIT = 5000  # files; above this the Tracks sheet is left out unless asked for


def write_xlsx(result: AuditResult, path: str | Path, audio_slots: int = 4, sub_slots: int = 4,
               tracks: bool | None = None) -> Path:
    """``tracks``: True or False forces the Tracks sheet on or off; None includes it for up to
    TRACKS_SHEET_LIMIT files (it has one row per track and is slow to write and open)."""
    path = Path(path)
    wb = Workbook(write_only=True)
    _write_sheet(wb.create_sheet("Summary"), tables.summary_table(result))
    _write_overview(wb.create_sheet("Files"), tables.overview_table(result, audio_slots, sub_slots))
    _write_issues(wb.create_sheet("Issues"), tables.issue_summary_table(result))
    files = sum(len(a.group.files) for a in result.groups)
    if tracks is None:
        tracks = files <= TRACKS_SHEET_LIMIT
    result.meta["tracks_sheet"] = tracks
    if tracks:
        _write_sheet(wb.create_sheet("Tracks"), tables.tracks_table(result), freeze="C2")
    if result.unreadable:
        _write_sheet(wb.create_sheet("Unreadable"), tables.unreadable_table(result))
    _legend(wb.create_sheet("Legend"), result)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path
