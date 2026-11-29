"""Fixed-layout XLSX report: fixed widths, fixed row height, no wrapping."""

from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook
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


def _write_sheet(ws, table: Table, freeze: str = "A2") -> None:
    ws.append([c.header for c in table.columns])
    for row in table.rows:
        ws.append(row)
    ws.sheet_format.defaultRowHeight = ROW_HEIGHT
    ws.sheet_format.customHeight = True
    for i, column in enumerate(table.columns, 1):
        ws.column_dimensions[get_column_letter(i)].width = column.width
    for cell in ws[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = HEADER_ALIGN
    keys = {c.key: i for i, c in enumerate(table.columns, 1)}
    for r, row_cells in enumerate(ws.iter_rows(min_row=2, max_row=len(table.rows) + 1), 0):
        ws.row_dimensions[r + 2].height = ROW_HEIGHT
        flagged = r in table.flagged_rows
        for cell in row_cells:
            cell.alignment = NO_WRAP
            if flagged:
                cell.fill = ROW_FILL
    for r, key in table.marked:
        ws.cell(row=r + 2, column=keys[key]).fill = DIFF_FILL
    ws.row_dimensions[1].height = ROW_HEIGHT + 3
    ws.freeze_panes = freeze
    if table.rows:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(table.columns))}{len(table.rows) + 1}"


def _write_overview(ws, table: tables.Overview) -> None:
    """Files sheet: one cell per track, banded by group, outliers shaded and marked."""
    ws.append([c.header for c in table.columns])
    for row in table.rows:
        ws.append(row)
    ws.sheet_format.defaultRowHeight = ROW_HEIGHT
    ws.sheet_format.customHeight = True
    for i, column in enumerate(table.columns, 1):
        ws.column_dimensions[get_column_letter(i)].width = column.width
    for cell in ws[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = HEADER_ALIGN
        cell.border = GRID
    kinds = [c.kind for c in table.columns]
    keys = [c.key for c in table.columns]
    for r, row_cells in enumerate(ws.iter_rows(min_row=2, max_row=len(table.rows) + 1), 0):
        ws.row_dimensions[r + 2].height = ROW_HEIGHT
        banded = table.group_of_row[r] % 2 == 1
        for i, cell in enumerate(row_cells):
            cell.border = GRID
            cell.alignment = RIGHT if kinds[i] == "number" or keys[i] in ("duration",) else NO_WRAP
            if banded:
                cell.fill = BAND_FILL
            if cell.value == tables.MISSING:
                cell.font = MISSING_FONT
                cell.alignment = CENTER
        status = row_cells[keys.index("status")]
        status.alignment = CENTER
        level = table.levels[r]
        if level:
            status.fill = LEVEL_FILLS[level]
            status.font = LEVEL_FONTS[level]
        elif status.value == "ok":
            status.font = OK_FONT
    for r, key in table.marked:
        cell = ws.cell(row=r + 2, column=keys.index(key) + 1)
        cell.fill = DIFF_FILL
        cell.font = DIFF_FONT
    ws.row_dimensions[1].height = ROW_HEIGHT + 3
    ws.freeze_panes = "D2" if "language" in keys else "C2"
    if table.rows:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(table.columns))}{len(table.rows) + 1}"


def _write_issues(ws, table: tables.IssueSheet) -> None:
    _write_sheet(ws, table, freeze="E2")
    col = [c.key for c in table.columns].index("priority") + 1
    for r in range(len(table.rows)):
        cell = ws.cell(row=r + 2, column=col)
        level = cell.value
        if level in LEVEL_FILLS:
            cell.fill = LEVEL_FILLS[level]
            cell.font = LEVEL_FONTS[level]
            cell.alignment = CENTER


def _legend(ws, result: AuditResult) -> None:
    lines = [
        ("Continuity Ledger audit", ""),
        ("Scan root", result.root),
        ("Grouping", str(result.meta.get("grouping", ""))),
        ("Reference", str(result.meta.get("reference") or "")),
        ("Generated", str(result.meta.get("generated", ""))),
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
    for line in lines:
        ws.append(list(line))
    ws.column_dimensions["A"].width = 24
    ws.column_dimensions["B"].width = 120
    ws["A1"].font = Font(bold=True, size=13)
    for row in ws.iter_rows():
        for cell in row:
            cell.alignment = NO_WRAP


def write_xlsx(result: AuditResult, path: str | Path, audio_slots: int = 4, sub_slots: int = 4) -> Path:
    path = Path(path)
    wb = Workbook()
    summary = wb.active
    summary.title = "Summary"
    _write_sheet(summary, tables.summary_table(result))
    _write_overview(wb.create_sheet("Files"), tables.overview_table(result, audio_slots, sub_slots))
    _write_issues(wb.create_sheet("Issues"), tables.issue_summary_table(result))
    _write_sheet(wb.create_sheet("Tracks"), tables.tracks_table(result), freeze="C2")
    if result.unreadable:
        _write_sheet(wb.create_sheet("Unreadable"), tables.unreadable_table(result))
    _legend(wb.create_sheet("Legend"), result)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path
