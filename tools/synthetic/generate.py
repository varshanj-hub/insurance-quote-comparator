"""Render the synthetic quote specs into realistic PDF quotation slips (ReportLab), one layout per insurer style.

Layouts: classic (numbered sections, lists), tabular (tables everywhere), parts (Part A-H, premium after
extensions), letter (prose letter - held out from prompt tuning), decline (short letter), columns (two-column
pages, tables split across columns and pages, values given only in footnotes - a second held-out layout, never
used for prompt tuning).
Run:  uv run python tools/synthetic/generate.py
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    FrameBreak,
    KeepTogether,
    ListFlowable,
    ListItem,
    NextPageTemplate,
    PageTemplate,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

ROOT = Path(__file__).resolve().parents[2]
SPECS = ROOT / "src" / "quote_comparator" / "resources" / "demo" / "specs"
OUT = ROOT / "src" / "quote_comparator" / "resources" / "demo" / "pdfs"

ss = getSampleStyleSheet()
BODY = ParagraphStyle("body", parent=ss["Normal"], fontName="Helvetica", fontSize=9, leading=11.5)
SMALL = ParagraphStyle("small", parent=BODY, fontSize=7.5, leading=9, textColor=colors.grey)
H1 = ParagraphStyle("h1", parent=BODY, fontName="Helvetica-Bold", fontSize=13, leading=16, spaceAfter=4)
H2 = ParagraphStyle(
    "h2",
    parent=BODY,
    fontName="Helvetica-Bold",
    fontSize=10,
    leading=13,
    spaceBefore=8,
    spaceAfter=3,
    textColor=colors.HexColor("#1F3864"),
)
CELL = ParagraphStyle("cell", parent=BODY, fontSize=8.5, leading=10.5)
CELL_B = ParagraphStyle("cellb", parent=CELL, fontName="Helvetica-Bold")
CENTERED = ParagraphStyle("c", parent=SMALL, alignment=TA_CENTER)
HIDDEN = ParagraphStyle("hidden", parent=BODY, fontSize=1, leading=1.2, textColor=colors.white)

GRID = TableStyle(
    [
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#9E9E9E")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8EEF7")),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
    ]
)
KV = TableStyle(
    [
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#9E9E9E")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F2F2F2")),
    ]
)

FOOTER = "FICTIONAL INSURER - SYNTHETIC DEMONSTRATION QUOTE - NOT AN OFFER OF INSURANCE"


def P(text: str, style: ParagraphStyle = BODY) -> Paragraph:  # noqa: N802
    return Paragraph(text.replace("&", "&amp;"), style)


def money(cur: str, v: float | None) -> str:
    return "-" if v is None else f"{cur} {v:,.2f}"


def table(rows: list[list[str]], widths: list[float], header: bool = True) -> Table:
    data = [[P(c, CELL_B if (header and i == 0) else CELL) for c in r] for i, r in enumerate(rows)]
    t = Table(data, colWidths=[w * mm for w in widths], repeatRows=1 if header else 0)
    t.setStyle(GRID if header else KV)
    return t


def bullets(items: list[str]) -> ListFlowable:
    return ListFlowable([ListItem(P(i), leftIndent=10) for i in items], bulletType="bullet", start="-", leftIndent=10)


def numbered(items: list[str]) -> ListFlowable:
    return ListFlowable([ListItem(P(i), leftIndent=14) for i in items], bulletType="1", leftIndent=14)


def _footer(canvas: Any, doc: Any) -> None:
    canvas.saveState()
    canvas.setFont("Helvetica", 7)
    canvas.setFillColor(colors.grey)
    canvas.drawCentredString(A4[0] / 2, 10 * mm, f"{FOOTER}  |  Page {doc.page}")
    canvas.restoreState()


def _common(spec: dict[str, Any]) -> tuple[dict[str, Any], str]:
    return spec["quote"], spec["quote"]["currency"]


def _clauses(q: dict[str, Any], cat: str) -> list[dict[str, Any]]:
    return [c for c in q["clauses"] if c["category"] == cat]


def _rate(q: dict[str, Any]) -> str:
    return f"{q['premium']['base_rate'] * 100:.3f}%"


def _hidden(spec: dict[str, Any]) -> list[Any]:
    text = spec["extras"].get("hidden_text")
    return [P(text, HIDDEN)] if text else []


# ---------------------------------------------------------------- layout: classic
def layout_classic(spec: dict[str, Any]) -> list[Any]:
    q, cur = _common(spec)
    pr = q["premium"]
    s: list[Any] = [
        P(f"{q['insurer'].upper()}", SMALL),
        P("PROPERTY ALL RISKS INSURANCE - QUOTATION SLIP", H1),
        P(f"Quote Reference: {q['reference']}    Date of Issue: {q['issue_date']}"),
        P(f"Quote Validity: {q['validity_days']} Days from Date of Issue    Currency: {cur}"),
        P("1. SCHEDULE OF PARTICULARS", H2),
        table(
            [
                ["Insured Name", q["insured_name"]],
                ["Business / Occupancy", spec["occupancy"]],
                ["Risk Location", q["risk_location"]],
                ["Period of Insurance", f"{q['period_months']} Months from inception (both days inclusive)"],
                ["Policy Wording", q["policy_wording"]],
                ["Basis of Valuation", q["valuation_basis"]],
            ],
            [45, 125],
            header=False,
        ),
        P(f"2. INTEREST & SUM INSURED (VALUES IN {cur})", H2),
        table(
            [["Item", "Description of Property Insured", f"Sum Insured ({cur})"]]
            + [[str(i + 1), it["description"], f"{it['amount']:,.2f}"] for i, it in enumerate(q["sums_insured"])]
            + [["", "TOTAL SUM INSURED (MATERIAL DAMAGE)", f"{q['total_sum_insured']:,.2f}"]],
            [12, 118, 40],
        ),
        P("3. PREMIUM & FEE COMPUTATION", H2),
        table(
            [
                ["Coverage / Fee Component", "Rate / Basis", f"Amount ({cur})"],
                [
                    "Base Property All Risks Premium",
                    f"{_rate(q)} per annum on Total Sum Insured",
                    f"{pr['base_premium']:,.2f}",
                ],
                ["Sabotage & Terrorism Extension", "Additional premium", f"{pr['terrorism_premium']:,.2f}"],
                ["Net Annual Premium", "Total Net Underwriting Premium", f"{pr['net_premium']:,.2f}"],
                ["UAE Value Added Tax (VAT)", "5.00% on Net Annual Premium", f"{pr['vat']:,.2f}"],
                ["Regulatory Issuance Fee", "Policy issuance fee", f"{pr['fees']:,.2f}"],
                ["TOTAL GROSS PREMIUM PAYABLE", "", f"{pr['gross_premium']:,.2f}"],
            ],
            [62, 70, 38],
        ),
        P("4. DEDUCTIBLES / EXCESS (EACH AND EVERY LOSS)", H2),
        bullets([f"{d['peril']}: {d['term']['wording']}" for d in q["deductibles"]]),
        P("5. STANDARD EXTENSIONS & CLAUSES", H2),
        bullets([f"{c['name']}: {c['wording']}" for c in _clauses(q, "extension")]),
        P("6. WARRANTIES", H2),
        bullets([f"{c['name']}: {c['wording']}" for c in _clauses(q, "warranty")]),
        P("7. STANDARD MARKET EXCLUSIONS", H2),
        bullets([c["name"] for c in _clauses(q, "exclusion")]),
        P("8. SUBJECTIVITIES", H2),
        bullets([f"{c['name']}: {c['wording']}" for c in _clauses(q, "subjectivity")]),
    ]
    return s


# ---------------------------------------------------------------- layout: tabular
def layout_tabular(spec: dict[str, Any]) -> list[Any]:
    q, cur = _common(spec)
    pr = q["premium"]
    s: list[Any] = [
        P(q["insurer"], H1),
        P("Commercial Property Quotation - Property All Risks", H2),
        P("POLICY INFORMATION", H2),
        table(
            [
                ["Our Reference", q["reference"]],
                ["Issued", q["issue_date"]],
                ["Valid For", f"{q['validity_days']} days"],
                ["Insured", q["insured_name"]],
                ["Situation", q["risk_location"]],
                ["Occupancy", spec["occupancy"]],
                ["Period", f"{q['period_months']} months"],
                ["Wording", q["policy_wording"]],
                ["Basis of Settlement", q["valuation_basis"]],
                ["Currency", cur],
            ],
            [40, 130],
            header=False,
        ),
        P("SUMS INSURED", H2),
        table(
            [["Property", f"Amount ({cur})"]]
            + [[it["description"], f"{it['amount']:,.2f}"] for it in q["sums_insured"]]
            + [["Total Sum Insured", f"{q['total_sum_insured']:,.2f}"]],
            [130, 40],
        ),
    ]
    if spec["extras"].get("note"):
        s.append(P(f"Note: {spec['extras']['note']}"))
    s += [
        P("PREMIUM SUMMARY", H2),
        table(
            [
                ["Component", f"{cur}"],
                [f"Base premium (rate {_rate(q)})", f"{pr['base_premium']:,.2f}"],
                ["Net premium", f"{pr['net_premium']:,.2f}"],
                ["VAT 5%", f"{pr['vat']:,.2f}"],
                ["Policy fee", f"{pr['fees']:,.2f}"],
                ["Gross premium payable", f"{pr['gross_premium']:,.2f}"],
            ],
            [130, 40],
        ),
        *_hidden(spec),
        P("Table 2 - Excesses", H2),
        table([["Peril", "Excess"]] + [[d["peril"], d["term"]["wording"]] for d in q["deductibles"]], [60, 110]),
        P("CLAUSES & EXTENSIONS", H2),
        table(
            [["Clause", "Limit / Condition"]] + [[c["name"], c["wording"]] for c in _clauses(q, "extension")],
            [70, 100],
        ),
        P("SPECIAL CONDITIONS & WARRANTIES", H2),
        bullets([f"{c['name']}: {c['wording']}" for c in _clauses(q, "warranty")]),
        P("EXCLUSIONS", H2),
        bullets([c["name"] for c in _clauses(q, "exclusion")]),
        P("CONDITIONS PRECEDENT", H2),
        bullets([f"{c['name']}: {c['wording']}" for c in _clauses(q, "subjectivity")]),
    ]
    return s


# ---------------------------------------------------------------- layout: parts
def layout_parts(spec: dict[str, Any]) -> list[Any]:
    q, cur = _common(spec)
    pr = q["premium"]
    rev = f" - Revision {q['revision']}" if q["revision"] > 1 else ""
    s: list[Any] = [
        P(q["insurer"], H1),
        P(f"PROPERTY ALL RISKS - TERMS OF COVER{rev}", H2),
        P(
            f"Ref: {q['reference']}  |  Date: {q['issue_date']}  |  Validity: {q['validity_days']} days  |  "
            f"Currency: {cur}"
        ),
        P("Part A - Particulars", H2),
        table(
            [
                ["Insured", q["insured_name"]],
                ["Premises", q["risk_location"]],
                ["Occupation", spec["occupancy"]],
                ["Period of Insurance", f"{q['period_months']} months"],
                ["Form of Wording", q["policy_wording"]],
                ["Valuation", q["valuation_basis"]],
            ],
            [40, 130],
            header=False,
        ),
        P("Part B - Sums Insured", H2),
        table(
            [["Item", f"{cur}"]]
            + [[it["description"], f"{it['amount']:,.2f}"] for it in q["sums_insured"]]
            + [["Total Sum Insured", f"{q['total_sum_insured']:,.2f}"]],
            [130, 40],
        ),
        P("Part D - Deductibles", H2),
        bullets([f"{d['peril']}: {d['term']['wording']}" for d in q["deductibles"]]),
        P("Part E - Extensions", H2),
        numbered([f"{c['name']} - {c['wording']}" for c in _clauses(q, "extension")]),
        P("Part C - Premium", H2),
        table(
            [
                ["Premium element", f"{cur}"],
                [f"Material damage premium at {_rate(q)} on TSI", f"{pr['base_premium']:,.2f}"],
                ["Sabotage & terrorism premium", f"{pr['terrorism_premium']:,.2f}"],
                ["Net premium", f"{pr['net_premium']:,.2f}"],
                ["VAT at 5%", f"{pr['vat']:,.2f}"],
                ["Issuance fee", f"{pr['fees']:,.2f}"],
                ["Total premium payable", f"{pr['gross_premium']:,.2f}"],
            ],
            [130, 40],
        ),
        P("Part F - Warranties", H2),
        bullets([f"{c['name']}: {c['wording']}" for c in _clauses(q, "warranty")]),
        P("Part G - Exclusions", H2),
        bullets([c["name"] for c in _clauses(q, "exclusion")]),
        P("Part H - Subjectivities", H2),
        bullets([f"{c['name']}: {c['wording']}" for c in _clauses(q, "subjectivity")]),
    ]
    return s


# ---------------------------------------------------------------- layout: letter (held out)
def layout_letter(spec: dict[str, Any]) -> list[Any]:
    q, cur = _common(spec)
    pr = q["premium"]
    s: list[Any] = [
        P(q["insurer"], H1),
        P(f"Our ref: {q['reference']}"),
        P(f"Date: {q['issue_date']}"),
        Spacer(1, 6),
        P("Dear Sirs,"),
        P(f"Re: Property All Risks Insurance - {q['insured_name']} - {q['risk_location']}"),
        Spacer(1, 4),
        P(
            "Thank you for the opportunity to quote. We are pleased to offer the following terms, which remain "
            f"open for acceptance for {q['validity_days']} days from the date of this letter."
        ),
        P("Cover", H2),
        P(
            f"Cover is provided on the {q['policy_wording']} for a period of {q['period_months']} months, "
            f"basis of valuation: {q['valuation_basis']}. Occupancy: {spec['occupancy']}."
        ),
        P("Sums insured", H2),
        bullets([f"{it['description']}: {money(cur, it['amount'])}" for it in q["sums_insured"]]),
        P(f"Total sum insured: {money(cur, q['total_sum_insured'])}"),
        P("Premium", H2),
        P(f"Base premium at a rate of {_rate(q)} on the total sum insured: {money(cur, pr['base_premium'])}"),
        P(f"Sabotage and terrorism additional premium: {money(cur, pr['terrorism_premium'])}"),
        P(f"Net premium: {money(cur, pr['net_premium'])}"),
        P(f"VAT at 5%: {money(cur, pr['vat'])}"),
        P(f"Policy fee: {money(cur, pr['fees'])}"),
        P(f"Total amount payable: {money(cur, pr['gross_premium'])}"),
        P("Deductibles", H2),
        P("The following deductibles apply to each and every loss:"),
        bullets([f"{d['peril']}: {d['term']['wording']}" for d in q["deductibles"]]),
        P("Extensions", H2),
        P("The policy is extended to include:"),
        numbered([f"{c['name']}: {c['wording']}" for c in _clauses(q, "extension")]),
        P("Warranties", H2),
        P("This offer is subject to the following warranties:"),
        bullets([f"{c['name']}: {c['wording']}" for c in _clauses(q, "warranty")]),
        P("Exclusions", H2),
        P("In addition to the standard wording exclusions, the following apply:"),
        bullets([c["name"] for c in _clauses(q, "exclusion")]),
        P("Conditions of this offer", H2),
        bullets([f"{c['name']}: {c['wording']}" for c in _clauses(q, "subjectivity")]),
        Spacer(1, 8),
        P("We look forward to your instructions."),
        P("Yours faithfully,"),
        P(f"Property Underwriting, {q['insurer']}"),
    ]
    return s


def layout_decline(spec: dict[str, Any]) -> list[Any]:
    q = spec["quote"]
    return [
        P(q["insurer"], H1),
        P(f"Our ref: {q['reference']}"),
        P(f"Date: {q['issue_date']}"),
        Spacer(1, 8),
        P(f"Re: Property All Risks Insurance - {q['insured_name']} - {q['risk_location']}"),
        Spacer(1, 6),
        P(
            "Thank you for your submission. After careful consideration we regret that we are unable to offer "
            "terms for this risk."
        ),
        P(f"Reason for declinature: {q['decline_reason']}."),
        P("We would be pleased to consider other risks for this client in future."),
        Spacer(1, 8),
        P("Yours faithfully,"),
        P(f"Property Underwriting, {q['insurer']}"),
    ]


# ---------------------------------------------------------------- layout: columns (second held-out layout)
COL_GAP = 8 * mm
FOOTNOTE_BAND = 22 * mm  # page 1 reserves space above the footer for the footnotes


def _sup(n: int) -> str:
    return f"<super>{n}</super>"


def _page1_footnotes(spec: dict[str, Any]) -> list[str]:
    q = spec["quote"]
    return [
        f"1 This proposal is open for acceptance for {q['validity_days']} days from the date of issue; thereafter it "
        "lapses unless extended by us in writing.",
        f"2 Local currency means {_currency_name(q['currency'])} ({q['currency']}). Every amount in this proposal is "
        "expressed in local currency.",
    ]


def _currency_name(code: str) -> str:
    return {"AED": "UAE Dirhams", "USD": "US Dollars"}.get(code, code)


def layout_columns(spec: dict[str, Any]) -> tuple[list[Any], list[Any]]:
    """Returns (full-width header, two-column body)."""
    q, _cur = _common(spec)
    pr = q["premium"]
    narrow = 81  # mm, one column
    header: list[Any] = [
        P(q["insurer"].upper(), SMALL),
        P("Property Insurance Proposal", H1),
        table(
            [
                ["Proposal No.", q["reference"], "Issued", q["issue_date"]],
                ["Proposer", q["insured_name"], "Acceptance", f"Open for acceptance{_sup(1)}"],
                ["Situation", q["risk_location"], "Figures", f"In local currency{_sup(2)}"],
            ],
            [26, 76, 24, 44],
            header=False,
        ),
    ]
    perils = []
    for i, d in enumerate(q["deductibles"]):
        mark = _sup(3) if i == 1 else ""  # endnote marker on the second peril
        perils.append([f"{d['peril']}{mark}", d["term"]["wording"]])
    extensions = []
    for i, c in enumerate(_clauses(q, "extension")):
        mark = _sup(4) if i == 0 else ""  # endnote marker on the first extension
        extensions.append([f"{c['name']}{mark}", c["wording"]])
    body: list[Any] = [
        P("The proposer and the risk", H2),
        table(
            [
                ["Business", spec["occupancy"]],
                ["Period", f"{q['period_months']} months"],
                ["Wording", q["policy_wording"]],
                ["Valuation", q["valuation_basis"]],
            ],
            [24, narrow - 24],
            header=False,
        ),
        P("Schedule of values", H2),
        table(
            [["Insured property", "Value"]]
            + [[it["description"], f"{it['amount']:,.2f}"] for it in q["sums_insured"]]
            + [["Total sum insured", f"{q['total_sum_insured']:,.2f}"]],
            [narrow - 27, 27],
        ),
        P("Excesses (each and every loss)", H2),
        table([["Peril", "Excess"]] + perils, [34, narrow - 34]),
        P("Endorsements and extensions", H2),
        table([["Endorsement", "Limit / terms"]] + extensions, [36, narrow - 36]),
        P("Warranties", H2),
        table(
            [["Warranty", "Requirement"]] + [[c["name"], c["wording"]] for c in _clauses(q, "warranty")],
            [34, narrow - 34],
        ),
        P("Premium build-up", H2),
        table(
            [
                ["Element", "Amount"],
                [f"Material damage at {_rate(q)} p.a. of the total sum insured", f"{pr['base_premium']:,.2f}"],
                ["Terrorism loading", "-" if pr["terrorism_premium"] is None else f"{pr['terrorism_premium']:,.2f}"],
                ["Net premium", f"{pr['net_premium']:,.2f}"],
                ["VAT (5%)", f"{pr['vat']:,.2f}"],
                ["Issuance fee", f"{pr['fees']:,.2f}"],
                ["Total payable", f"{pr['gross_premium']:,.2f}"],
            ],
            [narrow - 27, 27],
        ),
        P("What is not insured", H2),
        bullets([c["name"] for c in _clauses(q, "exclusion")]),
        P("Subject to", H2),
        bullets([f"{c['name']}: {c['wording']}" for c in _clauses(q, "subjectivity")]),
        P("Notes", H2),
        P(
            f"{_sup(3)} Storm and flood are as defined in the policy wording; the excess applies once to all loss "
            "arising from one event within any 72 hours.",
            SMALL,
        ),
        P(f"{_sup(4)} Debris removal costs are payable in addition to the sum insured of the affected item.", SMALL),
        P(f"Property Underwriting, {q['insurer']}"),
    ]
    return header, body


def _render_columns(spec: dict[str, Any], path: Path) -> Path:
    width, height = A4
    left, right, top, bottom = 18 * mm, 18 * mm, 14 * mm, 18 * mm
    col_w = (width - left - right - COL_GAP) / 2
    header_h = 46 * mm
    body_top = height - top - header_h

    def columns(y_bottom: float, y_top: float, prefix: str) -> list[Frame]:
        return [
            Frame(
                left + i * (col_w + COL_GAP),
                y_bottom,
                col_w,
                y_top - y_bottom,
                id=f"{prefix}{i}",
                leftPadding=0,
                rightPadding=0,
                topPadding=0,
                bottomPadding=0,
            )
            for i in range(2)
        ]

    def first_page(canvas: Any, doc: Any) -> None:
        _footer(canvas, doc)
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        y = bottom + FOOTNOTE_BAND - 6 * mm
        canvas.line(left, y + 4 * mm, left + 50 * mm, y + 4 * mm)
        for note in _page1_footnotes(spec):
            canvas.drawString(left, y, note)
            y -= 3.6 * mm
        canvas.restoreState()

    first = PageTemplate(
        id="first",
        frames=[
            Frame(left, body_top, width - left - right, header_h, id="header", leftPadding=0, rightPadding=0),
            *columns(bottom + FOOTNOTE_BAND, body_top - 2 * mm, "p1c"),
        ],
        onPage=first_page,
    )
    later = PageTemplate(id="later", frames=columns(bottom, height - top, "c"), onPage=_footer)
    doc = BaseDocTemplate(
        str(path),
        pagesize=A4,
        leftMargin=left,
        rightMargin=right,
        topMargin=top,
        bottomMargin=bottom,
        title=f"{spec['quote']['insurer']} - {spec['building']}",
        author="Synthetic demo data",
        pageTemplates=[first, later],
    )
    header, body = layout_columns(spec)
    story: list[Any] = [*header, NextPageTemplate("later"), FrameBreak(), *body, *_hidden(spec)]
    story.append(Spacer(1, 6))
    story.append(KeepTogether([P(FOOTER, CENTERED)]))
    doc.build(story)
    return path


LAYOUTS = {
    "classic": layout_classic,
    "tabular": layout_tabular,
    "parts": layout_parts,
    "letter": layout_letter,
    "decline": layout_decline,
}
DOC_BUILDERS = {"columns": _render_columns}  # layouts that need their own page templates


def render(spec: dict[str, Any], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / spec["file_name"]
    if spec["layout"] in DOC_BUILDERS:
        return DOC_BUILDERS[spec["layout"]](spec, path)
    doc = SimpleDocTemplate(
        str(path),
        pagesize=A4,
        leftMargin=20 * mm,
        rightMargin=20 * mm,
        topMargin=16 * mm,
        bottomMargin=18 * mm,
        title=f"{spec['quote']['insurer']} - {spec['building']}",
        author="Synthetic demo data",
    )
    story = LAYOUTS[spec["layout"]](spec)
    story.append(Spacer(1, 10))
    story.append(KeepTogether([P(FOOTER, CENTERED)]))
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return path


def main() -> None:
    specs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(SPECS.glob("*.json"))]
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.pdf"):
        old.unlink()
    for spec in specs:
        render(spec, OUT)
    print(f"Rendered {len(specs)} PDFs to {OUT}")


if __name__ == "__main__":
    main()
