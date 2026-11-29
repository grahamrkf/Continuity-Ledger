"""Fixed-layout XLSX report: fixed widths, fixed row height, no wrapping."""

from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from continuity_ledger.domain.models import AuditResult
from continuity_ledger.reports import tables
from continuity_ledger.reports.tables import Table

ROW_HEIGHT = 15
HEADER_FILL = PatternFill("solid", fgColor="263B53")
HEADER_FONT = Font(bold=True, color="FFFFFF")
DIFF_FILL = PatternFill("solid", fgColor="F8D7A8")  # cell differs from the group baseline
ROW_FILL = PatternFill("solid", fgColor="FDF1E0")  # file has at least one difference
NO_WRAP = Alignment(wrap_text=False, vertical="center", shrink_to_fit=False)
HEADER_ALIGN = Alignment(wrap_text=False, vertical="center")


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


def _legend(ws, result: AuditResult) -> None:
    lines = [
        ("Continuity Ledger audit", ""),
        ("Scan root", result.root),
        ("Grouping", str(result.meta.get("grouping", ""))),
        ("Reference", str(result.meta.get("reference") or "")),
        ("Generated", str(result.meta.get("generated", ""))),
        ("", ""),
        ("Status column", "ok = matches its group's baseline; ≠ n = n differences (see Issues);"
                          " no baseline = no clear majority layout; single = only file in its group;"
                          " inventory = single files, not compared"),
        ("Shaded cell", "this value differs from the group's baseline"),
        ("Tinted row", "this file has at least one difference"),
        ("—", "the track is missing from this file"),
        ("Track layouts", "the audio and subtitle tracks of a file, in order. Files with the same track layout"
                          " can still differ in video, codec or default track; those show in Files differing"
                          " and on the Issues sheet"),
        ("Flags", "D default, F forced, C commentary, HI hearing impaired, VI visually impaired"),
        ("A1, A2 ... / S1, S2 ...", "audio and subtitle track groups of the row's own group,"
                                     " most common first; extra groups are counted in A More / S More"
                                     " and listed in full on the Tracks sheet"),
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
    _write_sheet(wb.create_sheet("Files"), tables.files_table(result, audio_slots, sub_slots), freeze="F2")
    _write_sheet(wb.create_sheet("Issues"), tables.issues_table(result), freeze="C2")
    _write_sheet(wb.create_sheet("Tracks"), tables.tracks_table(result), freeze="C2")
    if result.unreadable:
        _write_sheet(wb.create_sheet("Unreadable"), tables.unreadable_table(result))
    _legend(wb.create_sheet("Legend"), result)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path
