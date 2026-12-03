from quote_comparator.adapters.llm import OfflineModel
from quote_comparator.domain.models import Premium, Quote
from quote_comparator.services import comparability, extraction, validation


def _quotes(b1_docs):
    llm = OfflineModel()
    return {n: extraction.extract_quote(llm, d, submission_id="t", source_file=n) for n, d in b1_docs.items()}


def test_planted_premium_error_is_critical(b1_docs):
    quotes = _quotes(b1_docs)
    codes = {f.code for f in validation.validate_quote(quotes["B1_oasis.pdf"], b1_docs["B1_oasis.pdf"]).flags}
    assert "PREMIUM_MISMATCH" in codes
    clean = validation.validate_quote(quotes["B1_falcon.pdf"], b1_docs["B1_falcon.pdf"]).flags
    assert "PREMIUM_MISMATCH" not in {f.code for f in clean}


def test_missing_premium_requests_retry(b1_docs):
    q = _quotes(b1_docs)["B1_falcon.pdf"].model_copy(update={"premium": None})
    result = validation.validate_quote(q, b1_docs["B1_falcon.pdf"])
    assert result.should_retry and "Premium" in result.retry_feedback[0]


def test_calculated_gross():
    q = Quote(insurer="X", premium=Premium(net_premium=1000, vat=50, fees=50, gross_premium=1100))
    assert validation.calculated_gross(q) == 1100


def test_comparability_flags_currency_and_sum_insured():
    base = dict(status="quoted", period_months=12)
    a = Quote(insurer="A", currency="AED", total_sum_insured=12_000_000, **base)
    b = Quote(insurer="B", currency="AED", total_sum_insured=12_000_000, **base)
    c = Quote(insurer="C", currency="AED", total_sum_insured=9_000_000, **base)
    d = Quote(insurer="D", currency="USD", total_sum_insured=3_000_000, **base)
    codes = {(f.code, f.insurer) for f in comparability.check([a, b, c, d])}
    assert ("SI_MISMATCH", "C") in codes
    assert ("CURRENCY_MISMATCH", "D") in codes
    assert ("SI_MISMATCH", "D") not in codes  # currency difference is reported once, not twice


def test_revisions_supersede_older_versions():
    r1 = Quote(insurer="Oasis", revision=1)
    r2 = Quote(insurer="Oasis ", revision=2)
    out, flags = comparability.apply_revisions([r1, r2])
    assert [q.superseded for q in out] == [True, False]
    assert flags[0].code == "REVISION"
