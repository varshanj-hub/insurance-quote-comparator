"""Editable Word summary (python-docx). Code fills every table and figure; the LLM supplies only narrative."""

from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.document import Document as DocxDocument
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
from docx.table import _Cell

from quote_comparator.domain.models import InsurerSnapshot, Severity, Submission, SubmissionStatus

NAVY = RGBColor(0x1F, 0x38, 0x64)
RED = RGBColor(0xC0, 0x00, 0x00)
GREY = RGBColor(0x7F, 0x7F, 0x7F)


def _shade(cell: _Cell, hex_fill: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_fill)
    tc_pr.append(shd)


def _money(value: float | None, currency: str | None) -> str:
    return "-" if value is None else f"{currency or ''} {value:,.0f}".strip()


def _table(doc: DocxDocument, rows: list[list[str]], header: bool = True, widths: list[float] | None = None) -> None:
    table = doc.add_table(rows=len(rows), cols=len(rows[0]))
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, row in enumerate(rows):
        for j, value in enumerate(row):
            cell = table.cell(i, j)
            cell.text = ""
            run = cell.paragraphs[0].add_run(value)
            run.font.size = Pt(9)
            if header and i == 0:
                run.bold = True
                run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
                _shade(cell, "1F3864")
            elif j == 0 and not header:
                run.bold = True
                _shade(cell, "F2F2F2")
    doc.add_paragraph()


def _bullets(doc: DocxDocument, items: list[str]) -> None:
    for item in items:
        doc.add_paragraph(item, style="List Bullet")


def render(submission: Submission, path: Path) -> Path:
    draft = submission.status != SubmissionStatus.APPROVED
    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = "Arial"
    normal.font.size = Pt(10.5)
    for name, size in (("Title", 22), ("Heading 1", 14), ("Heading 2", 12)):
        style = doc.styles[name]
        style.font.name = "Arial"
        style.font.size = Pt(size)
        style.font.color.rgb = NAVY

    banner = doc.add_paragraph()
    run = banner.add_run("DRAFT FOR BROKER REVIEW - NOT FOR CLIENT USE" if draft else "APPROVED FOR CLIENT")
    run.bold = True
    run.font.color.rgb = RED if draft else NAVY
    doc.add_heading("Quotation Comparison Summary", level=0)
    doc.add_paragraph(f"Property All Risks  |  {submission.building_name}")

    snaps: list[InsurerSnapshot] = submission.snapshots
    quoted = [s for s in snaps if not s.declined]
    rec = submission.recommendation
    _table(
        doc,
        [
            ["Client", submission.client_name],
            ["Risk", submission.building_name],
            ["Quotes compared", "  |  ".join(s.label + (" (declined)" if s.declined else "") for s in snaps)],
            ["Submission", submission.submission_id],
            ["Reviewed / approved by", f"{submission.reviewed_by or '-'} / {submission.approved_by or '-'}"],
        ],
        header=False,
    )

    doc.add_heading("1. Executive summary", level=1)
    if rec:
        doc.add_paragraph(rec.executive_summary)
        p = doc.add_paragraph()
        p.add_run("Draft recommendation: ").bold = True
        p.add_run(rec.recommended_insurer)
        if rec.alternative_insurer:
            p.add_run("   Alternative: ").bold = True
            p.add_run(rec.alternative_insurer)
    else:
        doc.add_paragraph("AI recommendation is switched off; see the comparison below.")

    doc.add_heading("2. At a glance", level=1)
    if quoted:
        cheapest = min((s.gross_calculated or 0) for s in quoted)
        header = ["Item", *[s.label for s in quoted]]
        rows = [
            header,
            ["Gross premium (stated)", *[_money(s.gross_stated, s.currency) for s in quoted]],
            ["Gross premium (calculated)", *[_money(s.gross_calculated, s.currency) for s in quoted]],
            [
                "Difference vs cheapest",
                *[_money((s.gross_calculated or 0) - cheapest, s.currency) for s in quoted],
            ],
            ["Total sum insured", *[_money(s.total_sum_insured, s.currency) for s in quoted]],
            ["Extensions provided", *[f"{s.coverage_provided} of {s.coverage_total}" for s in quoted]],
            ["Terrorism cover", *["Included" if s.terrorism_covered else "Not covered" for s in quoted]],
            ["Storm / flood deductible", *[s.storm_deductible or "-" for s in quoted]],
            ["All other perils deductible", *[s.aop_deductible or "-" for s in quoted]],
            ["Warranties imposed", *[str(s.warranties) for s in quoted]],
            ["Quote validity (days)", *[str(s.validity_days or "-") for s in quoted]],
            ["Open flags", *[str(len(s.open_flags)) for s in quoted]],
        ]
        _table(doc, rows)

        doc.add_heading("3. Deductible scenarios (amount borne by the client)", level=1)
        losses = sorted({int(k.split("@")[1]) for s in quoted for k in s.scenario_deductibles})
        scen_rows = [["Loss size / peril", *[s.label for s in quoted]]]
        for loss in losses:
            for key, label in (("natural", "Storm/flood"), ("aop", "All other perils")):
                scen_rows.append(
                    [
                        f"{label}, {loss:,} loss",
                        *[_money(s.scenario_deductibles.get(f"{key}@{loss}"), s.currency) for s in quoted],
                    ]
                )
        _table(doc, scen_rows)

    doc.add_heading("4. Key differences", level=1)
    for s in quoted:
        if s.missing_coverages or s.unique_coverages:
            p = doc.add_paragraph()
            p.add_run(f"{s.label}: ").bold = True
            parts = []
            if s.missing_coverages:
                parts.append("does not provide " + ", ".join(s.missing_coverages))
            if s.unique_coverages:
                parts.append("is the only insurer offering " + ", ".join(s.unique_coverages))
            p.add_run("; ".join(parts) + ".")
    declined = [s for s in snaps if s.declined]
    for s in declined:
        doc.add_paragraph(f"{s.label} declined to quote.")

    if rec:
        doc.add_heading("5. Insurer assessments (AI draft)", level=1)
        for a in rec.assessments:
            doc.add_heading(a.insurer, level=2)
            _bullets(doc, [f"Strength: {t}" for t in a.strengths] + [f"Weakness: {t}" for t in a.weaknesses])
        doc.add_heading("6. Recommendation rationale (AI draft)", level=1)
        _bullets(doc, rec.rationale)
        if rec.requirement_fit:
            doc.add_heading("Fit against client requirements", level=2)
            _bullets(doc, rec.requirement_fit)

    doc.add_heading("7. Items requiring broker attention", level=1)
    open_flags = [f for f in submission.flags if f.open and f.severity != Severity.INFO]
    resolved = [f for f in submission.flags if not f.open]
    if open_flags:
        for f in open_flags:
            doc.add_paragraph(f"[{f.severity.value.upper()}] {f.insurer or 'All'}: {f.message}", style="List Number")
    else:
        doc.add_paragraph("No open flags.")
    for f in resolved:
        doc.add_paragraph(
            f"Resolved - {f.insurer or 'All'}: {f.message} -> {f.resolution} ({f.resolved_by})",
            style="List Bullet",
        )
    if rec and rec.unverified_figures:
        p = doc.add_paragraph()
        r = p.add_run(
            "Figures in the AI narrative that could not be matched to the verified data (check before use): "
            + ", ".join(rec.unverified_figures)
        )
        r.font.color.rgb = RED

    if rec and rec.next_steps:
        doc.add_heading("8. Next steps", level=1)
        for step in rec.next_steps:
            doc.add_paragraph(step, style="List Number")

    foot = doc.add_paragraph()
    fr = foot.add_run(
        "Generated with AI assistance from the uploaded quotations and reviewed by a licensed broker before release. "
        "Every figure can be traced to its source page in the 'Sources' sheet of the Excel comparison."
    )
    fr.italic = True
    fr.font.size = Pt(8)
    fr.font.color.rgb = GREY

    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    return path
