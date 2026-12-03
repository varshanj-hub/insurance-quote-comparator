"""The answer key must be internally consistent, except for the deliberately planted errors."""

import json
from pathlib import Path

SPECS = Path(__file__).resolve().parents[2] / "src" / "quote_comparator" / "resources" / "demo" / "specs"
PLANTED_PREMIUM_ERRORS = {"B1_oasis.json"}


def test_specs_exist_and_cover_all_layouts():
    specs = [json.loads(p.read_text("utf-8")) for p in SPECS.glob("*.json")]
    assert len(specs) == 14
    assert {s["layout"] for s in specs} == {"classic", "tabular", "parts", "letter", "decline"}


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
