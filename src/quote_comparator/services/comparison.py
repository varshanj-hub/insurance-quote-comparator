"""Build the comparison matrix, deductible scenarios and per-insurer snapshots. Pure Python, no LLM."""

from __future__ import annotations

import re

from quote_comparator.domain.models import (
    Cell,
    ClauseCategory,
    ClauseGroup,
    ComparisonMatrix,
    Deductible,
    Flag,
    InsurerColumn,
    InsurerSnapshot,
    Quote,
    Row,
    Term,
)
from quote_comparator.services.validation import calculated_gross

PERIL_CATEGORIES: list[tuple[str, str, tuple[str, ...]]] = [
    ("fire", "Fire, lightning & explosion", ("fire", "lightning", "explosion")),
    ("natural", "Storm, flood & water damage", ("storm", "flood", "tempest", "water", "rain", "natural")),
    ("earthquake", "Earthquake", ("earthquake", "seismic")),
    ("theft", "Theft / burglary", ("theft", "burglary")),
    ("terrorism", "Sabotage & terrorism", ("terror", "sabotage", "political")),
    ("aop", "All other perils", ("all other", "aop", "other perils", "any other")),
]
SECTION_TITLES: dict[ClauseCategory, str] = {
    "extension": "Extensions & clauses",
    "warranty": "Warranties",
    "exclusion": "Exclusions",
    "subjectivity": "Subjectivities",
}


def peril_category(peril: str) -> str:
    p = peril.lower()
    for key, _label, words in PERIL_CATEGORIES:
        if any(w in p for w in words):
            return key
    return "other"


def deductible_for(term: Term | None, loss: float) -> float | None:
    """Amount the insured bears on a loss of the given size. None = not covered / unknown."""
    if term is None:
        return None
    if term.kind in ("nil", "included"):
        return 0.0
    if term.kind == "not_covered":
        return None
    if term.kind == "flat":
        return min(term.amount or 0.0, loss)
    if term.kind in ("percent_of_loss", "percent_of_claim") and term.rate is not None:
        value = term.rate * loss
        if term.minimum is not None:
            value = max(value, term.minimum)
        if term.maximum is not None:
            value = min(value, term.maximum)
        return min(value, loss)
    if term.amount is not None:
        return min(term.amount, loss)
    return None


def _deductible_by_category(quote: Quote) -> dict[str, Deductible]:
    out: dict[str, Deductible] = {}
    for d in quote.deductibles:
        out.setdefault(peril_category(d.peril), d)
    return out


def _fmt(value: float | None, currency: str | None = "") -> str:
    if value is None:
        return "-"
    return f"{currency or ''} {value:,.0f}".strip()


def build(
    quotes: list[Quote],
    groups: list[ClauseGroup],
    flags: list[Flag],
    scenario_losses: list[float],
) -> ComparisonMatrix:
    cols = [q for q in quotes if not q.superseded]
    columns = [InsurerColumn(quote_id=q.quote_id, label=q.label, declined=q.status == "declined") for q in cols]
    rows: list[Row] = []

    def declined_cell() -> Cell:
        return Cell(text="Declined", status="declined")

    def add(section: str, label: str, cells: list[Cell], key: str = "", note: str = "") -> None:
        rows.append(Row(section=section, label=label, cells=cells, key=key, note=note))

    # 1. quote details
    details: list[tuple[str, str]] = [
        ("Quote reference", "reference"),
        ("Revision", "revision"),
        ("Date of issue", "issue_date"),
        ("Quote validity (days)", "validity_days"),
        ("Currency", "currency"),
        ("Period (months)", "period_months"),
        ("Policy wording", "policy_wording"),
        ("Basis of valuation", "valuation_basis"),
    ]
    for label, attr in details:
        cells = []
        for q in cols:
            value = getattr(q, attr)
            if q.status == "declined" and attr not in ("reference", "issue_date"):
                cells.append(declined_cell())
            else:
                cells.append(Cell(text="-" if value in (None, "") else str(value)))
        add("Quote details", label, cells)

    # 2. sums insured & premium (numbers; formulas are added by the Excel renderer)
    number_rows = [
        ("Total sum insured", "tsi", lambda q: q.total_sum_insured, None),
        ("Base rate (per annum)", "rate", lambda q: q.premium.base_rate if q.premium else None, "base_rate"),
        (
            "Base premium (stated)",
            "base",
            lambda q: q.premium.base_premium if q.premium else None,
            "base_premium",
        ),
        (
            "Sabotage & terrorism premium (stated)",
            "terror",
            lambda q: q.premium.terrorism_premium if q.premium else None,
            "terrorism_premium",
        ),
        (
            "Net premium (stated)",
            "net",
            lambda q: q.premium.net_premium if q.premium else None,
            "net_premium",
        ),
        ("VAT (stated)", "vat", lambda q: q.premium.vat if q.premium else None, "vat"),
        ("Fees (stated)", "fees", lambda q: q.premium.fees if q.premium else None, "fees"),
        (
            "Gross premium payable (stated)",
            "gross",
            lambda q: q.premium.gross_premium if q.premium else None,
            "gross_premium",
        ),
    ]
    for label, key, getter, src_field in number_rows:
        cells = []
        for q in cols:
            if q.status == "declined":
                cells.append(declined_cell())
                continue
            value = getter(q)
            source = q.premium_sources.get(src_field) if src_field else None
            text = "-" if value is None else (f"{value:.3%}" if key == "rate" else f"{value:,.2f}")
            cells.append(Cell(text=text, number=value, source=source))
        add("Premium", label, cells, key=key)

    # 3. deductibles by peril category (exact wording kept)
    by_cat = {q.quote_id: _deductible_by_category(q) for q in cols}
    present = [c for c in PERIL_CATEGORIES if any(c[0] in by_cat[q.quote_id] for q in cols)]
    others = any("other" in by_cat[q.quote_id] for q in cols)
    for key, label, _ in present + ([("other", "Other deductibles", ())] if others else []):
        cells = []
        for q in cols:
            if q.status == "declined":
                cells.append(declined_cell())
                continue
            d = by_cat[q.quote_id].get(key)
            if d is None:
                cells.append(Cell(text="Not stated", status="empty"))
            elif d.term.kind == "not_covered":
                cells.append(Cell(text=f"✗ {d.term.wording}", status="missing", source=d.source, exact_name=d.peril))
            else:
                cells.append(Cell(text=f"{d.peril}: {d.term.wording}", source=d.source, exact_name=d.peril))
        add("Deductibles", label, cells, key=f"ded_{key}")

    # 4. scenarios: what the client actually bears
    for loss in scenario_losses:
        for key, label in (("natural", "Storm/flood"), ("aop", "All other perils")):
            cells = []
            for q in cols:
                if q.status == "declined":
                    cells.append(declined_cell())
                    continue
                d = by_cat[q.quote_id].get(key)
                amount = deductible_for(d.term if d else None, loss)
                cells.append(Cell(text=_fmt(amount, q.currency), number=amount))
            add(
                "Deductible scenarios",
                f"{label} deductible on a {loss:,.0f} loss",
                cells,
                key=f"scn_{key}_{int(loss)}",
            )

    # 5-8. clause groups
    for category, title in SECTION_TITLES.items():
        for g in (g for g in groups if g.category == category):
            members = {m.lower() for m in g.members}
            cells = []
            for q in cols:
                if q.status == "declined":
                    cells.append(declined_cell())
                    continue
                hits = [c for c in q.clauses_in(category) if c.name.lower() in members]
                if not hits:
                    cells.append(Cell(text="✗ Not provided", status="missing"))
                    continue
                parts = []
                for c in hits:
                    prefix = f"[{c.name}] " if len(g.members) > 1 and c.name != g.canonical_name else ""
                    parts.append(f"{prefix}{c.wording}")
                cells.append(
                    Cell(
                        text="✓ " + "; ".join(parts),
                        status="provided",
                        source=hits[0].source,
                        exact_name=hits[0].name,
                    )
                )
            label = g.canonical_name + ("" if g.confirmed else "  (match pending review)")
            note = "Equivalent names: " + " / ".join(g.members) if len(g.members) > 1 else ""
            add(title, label, cells, key=f"grp_{g.group_id}", note=note)

    # 9. flags
    for f in flags:
        cells = []
        for q in cols:
            if f.quote_id == q.quote_id or (f.quote_id is None and f.insurer is None):
                status = "flag" if f.open else "value"
                prefix = "⚠ " if f.open else "✔ resolved: "
                cells.append(Cell(text=f"{prefix}{f.message}", status=status))  # type: ignore[arg-type]
            else:
                cells.append(Cell(text="", status="empty"))
        note = f.resolution or ""
        if f.quote_id is None and f.insurer is not None:
            # e.g. a quote that could not be processed: it has no column, so the message goes in the note
            note = f"{f.insurer}: {f.message}" + (f" | Resolution: {f.resolution}" if f.resolution else "")
        add("Flags", f"{f.severity.value.upper()} - {f.code}", cells, note=note)
    return ComparisonMatrix(columns=columns, rows=rows, scenario_losses=scenario_losses)


def _row(matrix: ComparisonMatrix, key: str) -> Row | None:
    return next((r for r in matrix.rows if r.key == key), None)


def snapshots(quotes: list[Quote], matrix: ComparisonMatrix, flags: list[Flag]) -> list[InsurerSnapshot]:
    cols = [q for q in quotes if not q.superseded]
    ext_rows = [r for r in matrix.rows if r.section == SECTION_TITLES["extension"]]
    war_rows = [r for r in matrix.rows if r.section == SECTION_TITLES["warranty"]]
    out = []
    for i, q in enumerate(cols):
        snap = InsurerSnapshot(
            quote_id=q.quote_id,
            label=q.label,
            declined=q.status == "declined",
            currency=q.currency,
            validity_days=q.validity_days,
            total_sum_insured=q.total_sum_insured,
            open_flags=[f.message for f in flags if f.open and f.quote_id == q.quote_id],
        )
        if q.status == "declined":
            out.append(snap)
            continue
        snap.gross_stated = q.premium.gross_premium if q.premium else None
        snap.gross_calculated = calculated_gross(q)
        provided = [r for r in ext_rows if r.cells[i].status == "provided"]
        snap.coverage_provided = len(provided)
        snap.coverage_total = len(ext_rows)
        snap.warranties = sum(1 for r in war_rows if r.cells[i].status == "provided")
        others_have = {
            r.label for r in ext_rows if any(c.status == "provided" for j, c in enumerate(r.cells) if j != i)
        }
        snap.missing_coverages = [
            r.label for r in ext_rows if r.cells[i].status == "missing" and r.label in others_have
        ]
        snap.unique_coverages = [r.label for r in provided if r.label not in others_have]
        terror_rows = [r for r in ext_rows if re.search(r"terror|sabotage", r.label, re.I)]
        snap.terrorism_covered = bool(
            (q.premium and (q.premium.terrorism_premium or 0) > 0)
            or any(r.cells[i].status == "provided" for r in terror_rows)
        )
        cats = _deductible_by_category(q)
        snap.aop_deductible = cats["aop"].term.wording if "aop" in cats else None
        snap.storm_deductible = cats["natural"].term.wording if "natural" in cats else None
        for loss in matrix.scenario_losses:
            for key in ("natural", "aop"):
                d = cats.get(key)
                snap.scenario_deductibles[f"{key}@{int(loss)}"] = deductible_for(d.term if d else None, loss)
        out.append(snap)
    return out


def as_text(snaps: list[InsurerSnapshot], matrix: ComparisonMatrix) -> str:
    """Compact plain-text view of the comparison for LLM prompts."""
    lines = []
    for s in snaps:
        if s.declined:
            lines.append(f"- {s.label}: DECLINED")
            continue
        lines.append(
            f"- {s.label}: gross premium stated {s.currency} {s.gross_stated or 0:,.0f}, calculated "
            f"{s.currency} {s.gross_calculated or 0:,.0f}; TSI {s.total_sum_insured or 0:,.0f}; "
            f"extensions {s.coverage_provided}/{s.coverage_total}; warranties {s.warranties}; "
            f"terrorism {'covered' if s.terrorism_covered else 'NOT covered'}; storm deductible "
            f"'{s.storm_deductible}'; AOP deductible '{s.aop_deductible}'; validity {s.validity_days} days; "
            f"scenario deductibles {s.scenario_deductibles}; missing vs others: {s.missing_coverages}; "
            f"only this insurer: {s.unique_coverages}; open flags: {s.open_flags}"
        )
    lines.append("")
    lines.append("Comparison rows (section | item | " + " | ".join(c.label for c in matrix.columns) + "):")
    for r in matrix.rows:
        if r.section in ("Quote details", "Flags"):
            continue
        lines.append(f"{r.section} | {r.label} | " + " | ".join(c.text for c in r.cells))
    return "\n".join(lines)
