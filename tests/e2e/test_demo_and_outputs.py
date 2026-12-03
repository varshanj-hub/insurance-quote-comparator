"""End-to-end: all 4 demo buildings, then open the generated Excel/Word files and check their content."""

from openpyxl import load_workbook

from quote_comparator import application as app
from quote_comparator.domain.models import SubmissionStatus


def test_all_buildings_and_outputs(container, demo_files):
    results = {}
    for building, files in demo_files.items():
        sub, stored = app.create_submission(
            container,
            client_name=app.DEMO_CLIENT,
            building_name=building,
            requirements=app.DEMO_REQUIREMENTS[building],
            files=files,
            actor="e2e",
        )
        sub = app.process(container, sub.submission_id, stored)
        if sub.status == SubmissionStatus.NEEDS_REVIEW:
            sub = app.submit_review(
                container,
                sub.submission_id,
                groups={g.group_id: True for g in sub.pending_groups()},
                flags={f.flag_id: "e2e" for f in sub.open_critical_flags()},
                actor="e2e",
                role="reviewer",
            )
        assert sub.status == SubmissionStatus.DRAFT_READY, (building, sub.error)
        results[building] = sub

    b2 = results["Building 2 - Jebel Ali Logistics Hub"]
    assert any(s.declined for s in b2.snapshots)
    # terrorism is a must-have for Building 2, Dune Line has none -> not recommended despite being cheapest
    assert b2.recommendation and not b2.recommendation.recommended_insurer.startswith("Dune")

    wb = load_workbook(b2.outputs["excel"])
    assert wb.sheetnames == ["Overview", "Comparison", "As quoted", "Sources"]
    ws = wb["Comparison"]
    values = [c.value for row in ws.iter_rows() for c in row if isinstance(c.value, str)]
    assert any(v.startswith("✓") for v in values) and any(v.startswith("✗") for v in values)
    assert any(v == "Declined" for v in values)
    assert any(isinstance(c.value, str) and c.value.startswith("=") for row in ws.iter_rows() for c in row)
    assert wb["Sources"].max_row > 50

    from docx import Document

    text = "\n".join(p.text for p in Document(b2.outputs["word"]).paragraphs)
    assert "DRAFT FOR BROKER REVIEW" in text and "Executive summary" in text

    portfolio = app.client_portfolio(container, app.DEMO_CLIENT)
    assert len(portfolio.buildings) == 4
    assert portfolio.insurers[0].insurer == "Falcon Crest Insurance PJSC"
