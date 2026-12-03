from quote_comparator.adapters.llm import OfflineModel
from quote_comparator.domain.models import ClauseGroup, Term
from quote_comparator.services import comparison, extraction, matching


def test_deductible_scenarios():
    pct = Term(wording="5% of loss, minimum AED 25,000", kind="percent_of_loss", rate=0.05, minimum=25_000)
    flat = Term(wording="AED 10,000", kind="flat", amount=10_000)
    assert comparison.deductible_for(pct, 100_000) == 25_000
    assert comparison.deductible_for(pct, 1_000_000) == 50_000
    assert comparison.deductible_for(flat, 5_000) == 5_000  # never more than the loss
    assert comparison.deductible_for(Term(wording="Nil", kind="nil"), 1e6) == 0
    assert comparison.deductible_for(Term(wording="n/a", kind="not_covered"), 1e6) is None


def test_peril_categories():
    assert comparison.peril_category("Storm & Flood") == "natural"
    assert comparison.peril_category("Any Other Loss") == "aop"
    assert comparison.peril_category("Fire & Allied Perils") == "fire"


def test_matching_uses_library_then_suggests(b1_docs, memory_library):
    llm = OfflineModel()
    quotes = [extraction.extract_quote(llm, d, submission_id="t", source_file=n) for n, d in b1_docs.items()]
    memory_library.add(
        ClauseGroup(
            category="extension",
            canonical_name="Glass breakage",
            origin="library",
            members=[
                "Plate Glass & Sanitary Fittings",
                "Breakage of Glass",
                "Accidental Damage to Fixed Glass & Sanitary Ware",
            ],
        )
    )
    groups = matching.build_groups(quotes, memory_library, llm)
    glass = next(g for g in groups if g.canonical_name == "Glass breakage")
    assert glass.origin == "library" and glass.confirmed and len(glass.members) == 3
    suggested = [g for g in groups if g.origin == "suggested"]
    assert suggested and all(not g.confirmed for g in suggested)
    debris = next(g for g in suggested if any("Debris" in m for m in g.members))
    assert set(debris.members) == {"Debris Removal & Demolition Costs", "Removal of Debris", "Removal of Debris Clause"}
    # 'Temporary Removal' must not be grouped with 'Removal of Debris' (it is the same cover as
    # 'Property Temporarily Removed', which the held-out insurer uses)
    temp = next(g for g in groups if "Temporary Removal Clause" in g.members)
    assert not any("Debris" in m for m in temp.members)
    assert set(temp.members) == {"Temporary Removal Clause", "Property Temporarily Removed"}


def test_confirmed_matches_are_saved_and_rejected_are_split(memory_library):
    g1 = ClauseGroup(category="extension", canonical_name="X", members=["A", "B"], origin="suggested", confirmed=False)
    g2 = ClauseGroup(category="extension", canonical_name="Y", members=["C", "D"], origin="suggested", confirmed=False)
    out = matching.apply_decisions([g1, g2], {g1.group_id: True, g2.group_id: False}, memory_library)
    assert [g.canonical_name for g in memory_library.groups()] == ["X"]
    assert sorted(g.canonical_name for g in out if g.origin == "single") == ["C", "D"]


def test_matrix_and_snapshots(b1_docs, memory_library):
    llm = OfflineModel()
    quotes = [extraction.extract_quote(llm, d, submission_id="t", source_file=n) for n, d in b1_docs.items()]
    groups = matching.build_groups(quotes, memory_library, llm)
    matrix = comparison.build(quotes, groups, [], [100_000, 1_000_000])
    snaps = comparison.snapshots(quotes, matrix, [])
    by = {s.label: s for s in snaps}
    assert by["Dune Line General Insurance"].terrorism_covered is False
    assert by["Falcon Crest Insurance PJSC"].terrorism_covered is True
    assert by["Dune Line General Insurance"].scenario_deductibles["natural@1000000"] == 50_000
    assert by["Oasis Shield Insurance Co."].gross_calculated == 20_210
    assert {r.section for r in matrix.rows} >= {
        "Premium",
        "Deductibles",
        "Extensions & clauses",
        "Warranties",
    }
