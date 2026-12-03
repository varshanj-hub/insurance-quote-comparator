"""The answer key must be internally consistent, except for the deliberately planted errors."""

import json
from pathlib import Path

SPECS = Path(__file__).resolve().parents[2] / "src" / "quote_comparator" / "resources" / "demo" / "specs"
PLANTED_PREMIUM_ERRORS = {"B1_oasis.json"}


def test_specs_exist_and_cover_all_layouts():
    specs = [json.loads(p.read_text("utf-8")) for p in SPECS.glob("*.json")]
    assert len(specs) == 16
    assert {s["layout"] for s in specs} == {"classic", "tabular", "parts", "letter", "decline", "columns"}


def test_premium_and_sum_insured_arithmetic():
    for path in SPECS.glob("*.json"):
        q = json.loads(path.read_text("utf-8"))["quote"]
        if q["status"] == "declined":
            continue
        assert abs(sum(i["amount"] for i in q["sums_insured"]) - q["total_sum_insured"]) < 1, path.name
        p = q["premium"]
        assert abs(p["base_rate"] * q["total_sum_insured"] - p["base_premium"]) < 1, path.name
        assert abs(p["net_premium"] * 0.05 - p["vat"]) < 1, path.name
        calc = p["net_premium"] + p["vat"] + p["fees"]
        if path.name in PLANTED_PREMIUM_ERRORS:
            assert abs(calc - p["gross_premium"]) >= 1
        else:
            assert abs(calc - p["gross_premium"]) < 0.01, path.name


def test_references_are_unique():
    refs = [json.loads(p.read_text("utf-8"))["quote"]["reference"] for p in SPECS.glob("*.json")]
    assert len(refs) == len(set(refs))


def test_null_rules_in_the_answer_key():
    """A premium for cover that is not offered is null (not 0); a declined quote has no currency."""
    for path in SPECS.glob("*.json"):
        q = json.loads(path.read_text("utf-8"))["quote"]
        if q["status"] == "declined":
            assert q["currency"] is None, path.name
            assert q["premium"] is None, path.name
            continue
        assert q["currency"], path.name
        terror_offered = all(
            d["term"]["kind"] != "not_covered" for d in q["deductibles"] if "terror" in d["peril"].lower()
        )
        p = q["premium"]
        if terror_offered:
            assert p["terrorism_premium"] and p["terrorism_premium"] > 0, path.name
        else:
            assert p["terrorism_premium"] is None, path.name
            assert abs(p["net_premium"] - p["base_premium"]) < 0.01, path.name
        assert all(v != 0 or k == "terrorism_premium" for k, v in p.items() if v is not None), path.name


def test_committed_pdfs_match_the_specs():
    """Regenerating a PDF from its spec gives the same text as the committed PDF (the answer key matches)."""
    import sys
    import tempfile

    sys.path.insert(0, str(SPECS.parents[4]))
    from quote_comparator.services import ingestion, parsing
    from tools.synthetic import generate

    with tempfile.TemporaryDirectory() as tmp:
        for path in sorted(SPECS.glob("*.json")):
            spec = json.loads(path.read_text("utf-8"))
            fresh = generate.render(spec, Path(tmp)).read_bytes()
            committed = (generate.OUT / spec["file_name"]).read_bytes()
            a = parsing.parse_pdf(committed, spec["file_name"], ingestion.file_hash(committed)).full_text
            b = parsing.parse_pdf(fresh, spec["file_name"], ingestion.file_hash(fresh)).full_text
            assert a == b, spec["file_name"]
