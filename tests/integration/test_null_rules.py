"""Answer-key rules: a premium for cover that is not offered is null (not 0); a declined quote has no currency.

Null must flow through extraction, validation, comparison, the portfolio and the Excel/Word outputs without
being turned into 0, "None" or a broken formula.
"""

from __future__ import annotations

from docx import Document
from openpyxl import load_workbook

from quote_comparator import application as app
from quote_comparator.domain.models import ExtractedQuote, ParsedDocument, ParsedPage, Premium, Quote
from quote_comparator.evals import Score, compare_extraction
from quote_comparator.services import comparison, extraction, validation

B2 = "Building 2 - Jebel Ali Logistics Hub"


def _doc(text: str = "Quote") -> ParsedDocument:
    return ParsedDocument(file_name="q.pdf", file_hash="h", pages=[ParsedPage(number=1, text=text, lines=[text])])


# --------------------------------------------------------------------------- extraction
def test_blank_currency_means_not_stated() -> None:
    assert ExtractedQuote(insurer="X", currency="").currency is None
    assert ExtractedQuote(insurer="X", currency="  ").currency is None
    assert ExtractedQuote(insurer="X", currency=None).currency is None
    assert ExtractedQuote(insurer="X", currency="AED").currency == "AED"


def test_declined_quote_keeps_null_currency_but_a_quoted_one_falls_back_to_aed() -> None:
    declined = ExtractedQuote(insurer="M", status="declined", decline_reason="appetite", currency="")
    q = extraction.to_quote(declined, _doc(), submission_id="s", source_file="d.pdf")
    assert q.currency is None
    quoted = ExtractedQuote(insurer="F", currency=" usd ")
    assert extraction.to_quote(quoted, _doc(), submission_id="s", source_file="f.pdf").currency == "USD"
    unstated = ExtractedQuote(insurer="F", currency=None)
    assert extraction.to_quote(unstated, _doc(), submission_id="s", source_file="f.pdf").currency == "AED"


# --------------------------------------------------------------------------- validation
def test_null_terrorism_premium_is_not_an_arithmetic_error() -> None:
    p = Premium(
        base_rate=0.001,
        base_premium=10_000,
        terrorism_premium=None,
        net_premium=10_000,
        vat=500,
        fees=50,
        gross_premium=10_550,
    )
    q = Quote(insurer="Dune", total_sum_insured=10_000_000, premium=p, clauses=[], quote_id="q1")
    codes = {f.code for f in validation.validate_quote(q, _doc()).flags}
    assert not codes & {"NET_PREMIUM_MISMATCH", "PREMIUM_MISMATCH", "PREMIUM_MISSING", "VAT_MISMATCH"}
    assert validation.calculated_gross(q) == 10_550


# --------------------------------------------------------------------------- eval scoring
def test_eval_scores_null_as_null_and_zero_as_a_miss() -> None:
    expected = ExtractedQuote(insurer="M", status="declined", currency=None)
    score = Score()
    compare_extraction(expected, ExtractedQuote(insurer="M", status="declined", currency=""), score, "d")
    assert "d:currency" not in score.misses

    key = ExtractedQuote(insurer="D", premium=Premium(base_premium=1.0, terrorism_premium=None))
    score = Score()
    compare_extraction(key, ExtractedQuote(insurer="D", premium=Premium(base_premium=1.0)), score, "ok")
    compare_extraction(
        key, ExtractedQuote(insurer="D", premium=Premium(base_premium=1.0, terrorism_premium=0.0)), score, "zero"
    )
    assert "ok:premium.terrorism_premium" not in score.misses
    assert "zero:premium.terrorism_premium" in score.misses


# --------------------------------------------------------------------------- comparison + outputs
def test_null_values_flow_through_comparison_portfolio_and_outputs(container, demo_files) -> None:
    sub, stored = app.create_submission(
        container,
        client_name=app.DEMO_CLIENT,
        building_name=B2,
        requirements=app.DEMO_REQUIREMENTS[B2],
        files=demo_files[B2],
        actor="t",
    )
    sub = app.process(container, sub.submission_id, stored)
    sub = app.submit_review(
        container,
        sub.submission_id,
        groups={g.group_id: True for g in sub.pending_groups()},
        flags={f.flag_id: "t" for f in sub.open_critical_flags()},
        actor="t",
        role="reviewer",
    )
    quotes = {q.insurer.split()[0]: q for q in container.deps.quotes.for_submission(sub.submission_id)}
    assert quotes["Marina"].status == "declined" and quotes["Marina"].currency is None
    assert quotes["Dune"].premium is not None and quotes["Dune"].premium.terrorism_premium is None

    matrix = sub.comparison
    assert matrix is not None
    col = {c.label.split()[0]: i for i, c in enumerate(matrix.columns)}
    rows = {r.key or r.label: r for r in matrix.rows}
    assert rows["Currency"].cells[col["Marina"]].text == "Declined"
    terror = rows["terror"].cells
    assert terror[col["Dune"]].number is None and terror[col["Dune"]].text == "-"
    assert terror[col["Falcon"]].number and terror[col["Falcon"]].number > 0

    snaps = {s.label.split()[0]: s for s in sub.snapshots}
    assert snaps["Marina"].currency is None
    assert snaps["Dune"].terrorism_covered is False and snaps["Falcon"].terrorism_covered is True
    assert "None" not in comparison.as_text(sub.snapshots, matrix)

    portfolio = app.client_portfolio(container, app.DEMO_CLIENT)
    assert all(None not in e.currencies for e in portfolio.insurers)

    wb = load_workbook(sub.outputs["excel"])
    ws = wb["Comparison"]
    label_row = next(r for r in ws.iter_rows() if r[1].value == "Sabotage & terrorism premium (stated)")
    dune_cell = label_row[2 + col["Dune"]]
    assert dune_cell.value == "-" and dune_cell.data_type == "s"  # not stated, not a 0 premium
    checks = [r for r in ws.iter_rows() if r[1].value and str(r[1].value).startswith("Check: net + VAT")]
    assert checks and all(str(checks[0][2 + i].value).startswith("=N(") for i in (col["Dune"], col["Falcon"]))
    strings = [c.value for sheet in wb for row in sheet.iter_rows() for c in row if isinstance(c.value, str)]
    assert not any("None" in s for s in strings)

    text = "\n".join(p.text for p in Document(sub.outputs["word"]).paragraphs)
    tables = "\n".join(c.text for t in Document(sub.outputs["word"]).tables for r in t.rows for c in r.cells)
    assert "None" not in text and "None" not in tables
