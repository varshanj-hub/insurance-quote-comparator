"""Comparison workbook (openpyxl): Overview, Comparison, As quoted, Sources. Live formulas for all checks."""

from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from quote_comparator.domain.models import Cell, Quote, Submission, SubmissionStatus

FONT = "Arial"
NAVY = PatternFill("solid", fgColor="1F3864")
SECTION = PatternFill("solid", fgColor="D9E1F2")
GREEN = PatternFill("solid", fgColor="E2EFDA")
RED = PatternFill("solid", fgColor="FCE4E4")
AMBER = PatternFill("solid", fgColor="FFF2CC")
GREY = PatternFill("solid", fgColor="F2F2F2")
_thin = Side(style="thin", color="BFBFBF")
BORDER = Border(left=_thin, right=_thin, top=_thin, bottom=_thin)
WRAP = Alignment(wrap_text=True, vertical="top")
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)
RIGHT = Alignment(horizontal="right", vertical="top")
NUM = '#,##0.00;(#,##0.00);"-"'


def _font(**kw: object) -> Font:
    size = kw.pop("size", 10)
    return Font(name=FONT, size=size, **kw)


def _put(
    ws: Worksheet,
    ref: str,
    value: object,
    font: Font | None = None,
    fill: PatternFill | None = None,
    align: Alignment = WRAP,
    fmt: str | None = None,
    *,
    formula: bool = False,
) -> None:
    """Write one styled cell. Text is always stored as text unless `formula=True`.

    Values come from the quote PDFs; without this, wording such as '=HYPERLINK(...)' would become a live
    formula in the broker's workbook (spreadsheet formula injection).
    """
    c = ws[ref]
    c.value = value
    if isinstance(value, str) and value.startswith("=") and not formula:
        c.data_type = "s"
    c.font = font or _font()
    c.alignment = align
    c.border = BORDER
    if fill:
        c.fill = fill
    if fmt:
        c.number_format = fmt


_STATUS_STYLE = {
    "provided": (_font(color="375623"), GREEN),
    "missing": (_font(color="C00000"), RED),
    "declined": (_font(color="7F7F7F", italic=True), GREY),
    "flag": (_font(color="7F6000", bold=True), AMBER),
}


def render(submission: Submission, quotes: list[Quote], path: Path) -> Path:
    matrix = submission.comparison
    if matrix is None:
        raise ValueError("Submission has no comparison to render")
    wb = Workbook()
    overview = wb.active
    assert overview is not None
    overview.title = "Overview"
    ws = wb.create_sheet("Comparison")
    n = len(matrix.columns)
    ins_cols = [get_column_letter(3 + i) for i in range(n)]
    note_col = get_column_letter(3 + n)
    draft = submission.status != SubmissionStatus.APPROVED
    sources: list[tuple[str, str, str, int | None, str | None, str | None]] = []

    # ---------------------------------------------------------------- Comparison sheet
    ws["A1"] = "PROPERTY ALL RISKS - QUOTATION COMPARISON" + ("  (DRAFT FOR BROKER REVIEW)" if draft else "")
    ws["A1"].font = _font(size=14, bold=True, color="C00000" if draft else "1F3864")
    ws["A2"] = (
        f"Client: {submission.client_name}   |   Risk: {submission.building_name}   |   "
        f"Submission: {submission.submission_id}   |   Status: {submission.status.value}"
    )
    ws["A2"].font = _font(size=9, color="595959")
    ws["A3"] = (
        "Legend: ✓ provided (exact limit wording)   ✗ not provided   ⚠ open flag   [Name] = insurer's own clause name "
        "where equivalent names are grouped. Hover over a cell for its source page and text."
    )
    ws["A3"].font = _font(size=9, italic=True, color="595959")
    header_row = 5
    for col, title in zip(
        ["A", "B", *ins_cols, note_col],
        ["Section", "Item", *[c.label for c in matrix.columns], "Notes"],
        strict=True,
    ):
        _put(ws, f"{col}{header_row}", title, _font(bold=True, color="FFFFFF"), NAVY, CENTER)
    ws.row_dimensions[header_row].height = 32

    r = header_row + 1
    current_section = ""
    key_rows: dict[str, int] = {}
    section_ranges: dict[str, list[int]] = {}

    def section_header(title: str) -> None:
        nonlocal r
        for col in ["A", "B", *ins_cols, note_col]:
            _put(
                ws,
                f"{col}{r}",
                title.upper() if col == "A" else None,
                _font(bold=True, color="1F3864"),
                SECTION,
            )
        ws.merge_cells(f"A{r}:{note_col}{r}")
        r += 1

    def write_cell(ref: str, cell: Cell, label: str, insurer: str, is_number: bool, fmt: str) -> None:
        style = _STATUS_STYLE.get(cell.status)
        if is_number and cell.number is not None:
            _put(ws, ref, cell.number, _font(color="0000FF"), align=RIGHT, fmt=fmt)
        else:
            font, fill = style if style else (_font(), None)
            _put(ws, ref, cell.text, font, fill)
        src = cell.source
        if src is not None and src.text:
            state = "Source" if src.found else "Closest match (NOT verified)"
            ws[ref].comment = Comment(
                f'{state}: {insurer}\nPage {src.page}, {src.section or "n/a"}\n"{src.text}"',
                "Quote Comparator",
                width=340,
                height=120,
            )
            sources.append((insurer, current_section, label, src.page, src.section, src.text))

    for row in matrix.rows:
        if row.section != current_section:
            current_section = row.section
            section_header(row.section)
        _put(ws, f"A{r}", row.section, _font(color="7F7F7F", size=9))
        _put(ws, f"B{r}", row.label, _font(bold=True))
        is_number = row.section in ("Premium", "Deductible scenarios")
        fmt = "0.000%" if row.key == "rate" else NUM
        for i, cell in enumerate(row.cells):
            write_cell(f"{ins_cols[i]}{r}", cell, row.label, matrix.columns[i].label, is_number, fmt)
        _put(ws, f"{note_col}{r}", row.note or None, _font(size=9, italic=True))
        if row.key:
            key_rows[row.key] = r
        section_ranges.setdefault(row.section, []).append(r)
        r += 1

        if row.key == "gross":  # premium checks as live formulas
            checks = [
                ("chk_base", "Check: rate x TSI", "=N({c}{rate})*N({c}{tsi})"),
                (
                    "chk_gross",
                    "Check: net + VAT + fees (calculated gross)",
                    "=N({c}{net})+N({c}{vat})+N({c}{fees})",
                ),
                ("variance", "Variance: stated gross - calculated", "=N({c}{gross})-N({c}{chk_gross})"),
            ]
            for key, label, template in checks:
                key_rows[key] = r
                _put(ws, f"A{r}", "Premium check", _font(color="7F7F7F", size=9), GREY)
                _put(ws, f"B{r}", label, _font(italic=True), GREY)
                for i, c in enumerate(ins_cols):
                    if matrix.columns[i].declined:
                        _put(ws, f"{c}{r}", "Declined", _font(color="7F7F7F", italic=True), GREY)
                        continue
                    formula = template.format(c=c, **key_rows)
                    _put(ws, f"{c}{r}", formula, _font(), GREY, RIGHT, NUM, formula=True)
                _put(
                    ws,
                    f"{note_col}{r}",
                    "Calculated by the system" if key == "chk_base" else None,
                    _font(size=9, italic=True),
                    GREY,
                )
                r += 1
            ws.conditional_formatting.add(
                f"{ins_cols[0]}{key_rows['variance']}:{ins_cols[-1]}{key_rows['variance']}",
                CellIsRule(
                    operator="notEqual",
                    formula=["0"],
                    fill=PatternFill("solid", fgColor="F8CBAD"),
                    font=Font(name=FONT, bold=True, color="C00000"),
                ),
            )

    widths = [16, 42] + [38] * n + [34]
    for i, w in enumerate(widths):
        ws.column_dimensions[get_column_letter(i + 1)].width = w
    ws.freeze_panes = f"C{header_row + 1}"
    ws.sheet_view.zoomScale = 90
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = f"{header_row}:{header_row}"

    # ---------------------------------------------------------------- Overview sheet
    o = overview
    o["A1"] = "QUOTATION COMPARISON - OVERVIEW"
    o["A1"].font = _font(size=14, bold=True, color="1F3864")
    meta = [
        ("Client", submission.client_name),
        ("Risk", submission.building_name),
        ("Submission", submission.submission_id),
        ("Status", submission.status.value + ("  - DRAFT, not for client use" if draft else "")),
        ("Reviewed by", submission.reviewed_by or "-"),
        ("Approved by", submission.approved_by or "-"),
        (
            "Recommended (AI draft)",
            submission.recommendation.recommended_insurer if submission.recommendation else "-",
        ),
    ]
    for i, (meta_label, meta_value) in enumerate(meta, start=3):
        _put(o, f"A{i}", meta_label, _font(bold=True), GREY)
        _put(o, f"B{i}", meta_value, align=Alignment(horizontal="left", vertical="top"))
    hr = 3 + len(meta) + 1
    o_cols = [get_column_letter(2 + i) for i in range(n)]
    for j, title in enumerate(["Metric", *[c.label for c in matrix.columns]]):
        _put(o, f"{get_column_letter(1 + j)}{hr}", title, _font(bold=True, color="FFFFFF"), NAVY, CENTER)
    o.row_dimensions[hr].height = 32

    def rng(section: str, col: str) -> str:
        rows = section_ranges.get(section, [])
        return f"Comparison!{col}{min(rows)}:{col}{max(rows)}" if rows else ""

    calc_range = f"Comparison!${ins_cols[0]}${key_rows['chk_gross']}:${ins_cols[-1]}${key_rows['chk_gross']}"
    metrics: list[tuple[str, str, str]] = [
        ("Gross premium - stated", "=Comparison!{c}" + str(key_rows["gross"]), NUM),
        ("Gross premium - calculated", "=Comparison!{c}" + str(key_rows["chk_gross"]), NUM),
        (
            "Premium rank (1 = cheapest)",
            "=RANK(Comparison!{c}" + str(key_rows["chk_gross"]) + "," + calc_range + ",1)",
            "0",
        ),
        (
            "Difference vs cheapest",
            "=Comparison!{c}" + str(key_rows["chk_gross"]) + "-MIN(" + calc_range + ")",
            NUM,
        ),
        ("Extensions provided", '=COUNTIF({ext},"✓*")', "0"),
        ("Extensions not provided", '=COUNTIF({ext},"✗*")', "0"),
        ("Warranties imposed", '=COUNTIF({war},"✓*")', "0"),
        ("Open flags", '=COUNTIF({flg},"⚠*")', "0"),
    ]
    for k, (label, template, fmt) in enumerate(metrics, start=hr + 1):
        _put(o, f"A{k}", label, _font(bold=True))
        for i, c in enumerate(ins_cols):
            oc = o_cols[i]
            if matrix.columns[i].declined and "COUNTIF" not in template:
                _put(o, f"{oc}{k}", "Declined", _font(color="7F7F7F", italic=True), GREY)
                continue
            formula = template.format(
                c=c,
                ext=rng("Extensions & clauses", c) or f"Comparison!{c}1:{c}1",
                war=rng("Warranties", c) or f"Comparison!{c}1:{c}1",
                flg=rng("Flags", c) or f"Comparison!{c}1:{c}1",
            )
            _put(o, f"{oc}{k}", formula, _font(color="008000"), align=RIGHT, fmt=fmt, formula=True)
    note_row = hr + len(metrics) + 2
    o[f"A{note_row}"] = (
        "Green figures are live links to the Comparison sheet; blue figures there are values extracted from the quotes."
    )
    o[f"A{note_row}"].font = _font(size=9, italic=True, color="595959")
    o.column_dimensions["A"].width = 32
    for c in o_cols:
        o.column_dimensions[c].width = 30
    o.column_dimensions["B"].width = max(30, len(submission.building_name) + 4)
    o.page_setup.orientation = "landscape"
    o.page_setup.fitToWidth = 1
    o.page_setup.fitToHeight = 0
    o.sheet_properties.pageSetUpPr.fitToPage = True

    # ---------------------------------------------------------------- As quoted sheet
    aq = wb.create_sheet("As quoted")
    heads = ["Insurer", "Category", "Exact name", "Wording as quoted", "Page", "Section"]
    for j, h in enumerate(heads):
        _put(aq, f"{get_column_letter(j + 1)}1", h, _font(bold=True, color="FFFFFF"), NAVY, CENTER)
    k = 2
    for q in quotes:
        if q.superseded:
            continue
        rows: list[tuple[str, str, str, int | None, str | None]] = [
            (
                "Deductible",
                d.peril,
                d.term.wording,
                d.source.page if d.source else None,
                d.source.section if d.source else None,
            )
            for d in q.deductibles
        ]
        rows += [
            (
                c.category.title(),
                c.name,
                c.wording,
                c.source.page if c.source else None,
                c.source.section if c.source else None,
            )
            for c in q.clauses
        ]
        if q.status == "declined":
            rows = [("Declined", "-", q.decline_reason or "-", None, None)]
        for cat, name, wording, page, section in rows:
            for j, v in enumerate([q.label, cat, name, wording, page, section]):
                _put(aq, f"{get_column_letter(j + 1)}{k}", v)
            k += 1
    for j, w in enumerate([28, 14, 42, 60, 7, 32]):
        aq.column_dimensions[get_column_letter(j + 1)].width = w
    aq.freeze_panes = "A2"
    aq.auto_filter.ref = f"A1:F{max(k - 1, 1)}"

    # ---------------------------------------------------------------- Sources sheet
    src = wb.create_sheet("Sources")
    for j, h in enumerate(["Insurer", "Section", "Item", "Page", "Section in quote", "Source text"]):
        _put(src, f"{get_column_letter(j + 1)}1", h, _font(bold=True, color="FFFFFF"), NAVY, CENTER)
    for k, row_values in enumerate(sources, start=2):
        for j, v in enumerate(row_values):
            _put(src, f"{get_column_letter(j + 1)}{k}", v)
    for j, w in enumerate([28, 22, 40, 7, 32, 70]):
        src.column_dimensions[get_column_letter(j + 1)].width = w
    src.freeze_panes = "A2"
    src.auto_filter.ref = f"A1:F{max(len(sources) + 1, 1)}"

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path
