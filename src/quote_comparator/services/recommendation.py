"""LLM recommendation grounded in the verified comparison, plus a deterministic number check."""

from __future__ import annotations

from itertools import permutations

from quote_comparator import guardrails
from quote_comparator.domain.models import (
    ClientRequirements,
    ComparisonMatrix,
    InsurerSnapshot,
    Recommendation,
)
from quote_comparator.domain.ports import LanguageModel
from quote_comparator.services import comparison


def allowed_numbers(
    snaps: list[InsurerSnapshot], matrix: ComparisonMatrix, requirements: ClientRequirements
) -> set[float]:
    """Every figure the recommendation may legitimately quote, including simple derivations."""
    allowed: set[float] = set(matrix.scenario_losses)
    premiums: list[float] = []
    for s in snaps:
        for v in (s.gross_stated, s.gross_calculated, s.total_sum_insured):
            if v is not None:
                allowed.add(v)
        if s.gross_calculated is not None:
            premiums.append(s.gross_calculated)
        if s.gross_stated is not None:
            premiums.append(s.gross_stated)
        allowed.update(v for v in s.scenario_deductibles.values() if v is not None)
        allowed.update({float(s.coverage_provided), float(s.coverage_total), float(s.warranties)})
    for a, b in permutations(premiums, 2):
        allowed.add(abs(a - b))
        if b:
            pct = abs(a - b) / b * 100
            allowed.update({round(pct, 1), round(pct, 0), round(pct, 2)})
    for r in matrix.rows:
        for c in r.cells:
            if c.number is not None:
                allowed.add(c.number)
                if r.key == "rate":
                    allowed.update({round(c.number * 100, 3), round(c.number * 100, 2)})
            allowed.update(guardrails.numbers_in(c.text))
    for v in (requirements.budget_max, requirements.max_aop_deductible):
        if v is not None:
            allowed.add(v)
            for p in premiums:
                allowed.add(abs(v - p))
    return allowed


def recommend(
    llm: LanguageModel,
    snaps: list[InsurerSnapshot],
    matrix: ComparisonMatrix,
    requirements: ClientRequirements,
) -> Recommendation:
    rec = llm.recommend(snaps, requirements, comparison.as_text(snaps, matrix))
    rec = clean(rec)
    texts = [rec.executive_summary, *rec.rationale, *rec.requirement_fit, *rec.next_steps]
    for a in rec.assessments:
        texts += a.strengths + a.weaknesses
    rec.unverified_figures = guardrails.unverified_numbers(texts, allowed_numbers(snaps, matrix, requirements))
    return rec


def clean(rec: Recommendation) -> Recommendation:
    fix = guardrails.apply_wording_rules
    data = rec.model_dump()
    data["executive_summary"] = fix(rec.executive_summary)
    for key in ("rationale", "requirement_fit", "next_steps"):
        data[key] = [fix(t) for t in getattr(rec, key)]
    for a in data["assessments"]:
        a["strengths"] = [fix(t) for t in a["strengths"]]
        a["weaknesses"] = [fix(t) for t in a["weaknesses"]]
    return Recommendation.model_validate(data)
