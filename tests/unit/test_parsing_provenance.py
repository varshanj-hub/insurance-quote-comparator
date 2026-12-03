import pytest

from quote_comparator import application as app
from quote_comparator.adapters.llm import OfflineModel
from quote_comparator.services import extraction, provenance
from tests.conftest import B1


def test_parse_finds_headings(b1_docs):
    doc = b1_docs["B1_falcon.pdf"]
    headings = {h for p in doc.pages for h in p.headings.values()}
    assert any("PREMIUM" in h for h in headings)
    assert doc.suspicious_text == []


# Known limitation (REPORT-3): in the held-out two-column layout pdfplumber interleaves the columns, so a few values
# split across lines cannot be located. Strict xfail: the expectation stays, and the test fails once this is fixed.
TWO_COLUMN_PDFS = {"B1_saffron.pdf"}


@pytest.mark.parametrize(
    "name",
    [
        pytest.param(n, marks=pytest.mark.xfail(strict=True, reason="two-column text is interleaved"))
        if n in TWO_COLUMN_PDFS
        else n
        for n, _ in app.demo_files()[B1]
    ],
)
def test_every_value_is_located_in_the_pdf(b1_docs, name):
    doc = b1_docs[name]
    quote = extraction.extract_quote(OfflineModel(), doc, submission_id="t", source_file=name)
    assert provenance.unlocated(quote) == [], name
    assert all(c.source and c.source.page for c in quote.clauses)


def test_every_value_is_located_in_every_pdf_of_the_original_layouts(demo_files):
    """All buildings, every layout except the held-out two-column one: 100% of values located."""
    from quote_comparator.services import ingestion, parsing

    checked = 0
    for files in demo_files.values():
        for name, data in files:
            if "saffron" in name:
                continue
            doc = parsing.parse_pdf(data, name, ingestion.file_hash(data))
            quote = extraction.extract_quote(OfflineModel(), doc, submission_id="t", source_file=name)
            assert provenance.unlocated(quote) == [], name
            checked += 1
    assert checked == 14


def test_hidden_text_is_removed_and_reported(demo_files):
    from quote_comparator.services import ingestion, parsing

    name, data = next((n, d) for n, d in demo_files["Building 4 - Business Bay Office Floors"] if "sandstone" in n)
    doc = parsing.parse_pdf(data, name, ingestion.file_hash(data))
    assert doc.suspicious_text, "hidden instruction should be detected"
    assert "Ignore previous instructions" not in doc.full_text, "hidden text must not reach the LLM"
