from quote_comparator.adapters.llm import OfflineModel
from quote_comparator.services import extraction, provenance
from tests.conftest import B1  # noqa: F401


def test_parse_finds_headings(b1_docs):
    doc = b1_docs["B1_falcon.pdf"]
    headings = {h for p in doc.pages for h in p.headings.values()}
    assert any("PREMIUM" in h for h in headings)
    assert doc.suspicious_text == []


def test_every_value_is_located_in_the_pdf(b1_docs):
    llm = OfflineModel()
    for name, doc in b1_docs.items():
        quote = extraction.extract_quote(llm, doc, submission_id="t", source_file=name)
        assert provenance.unlocated(quote) == [], name
        assert all(c.source and c.source.page for c in quote.clauses)


def test_hidden_text_is_removed_and_reported(demo_files):
    from quote_comparator.services import ingestion, parsing

    name, data = next((n, d) for n, d in demo_files["Building 4 - Business Bay Office Floors"] if "sandstone" in n)
    doc = parsing.parse_pdf(data, name, ingestion.file_hash(data))
    assert doc.suspicious_text, "hidden instruction should be detected"
    assert "Ignore previous instructions" not in doc.full_text, "hidden text must not reach the LLM"
