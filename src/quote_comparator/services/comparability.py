"""Are the quotes comparable? Same currency, sums insured, period and basis — checked before any ranking."""

from __future__ import annotations

from collections import Counter

from quote_comparator.domain.models import Flag, Quote, Severity


def _norm(name: str) -> str:
    return " ".join(name.lower().replace(".", "").split())


def apply_revisions(quotes: list[Quote]) -> tuple[list[Quote], list[Flag]]:
    """If an insurer sent more than one revision, the highest one is active and the rest are superseded."""
    flags: list[Flag] = []
    by_insurer: dict[str, list[Quote]] = {}
    for q in quotes:
        by_insurer.setdefault(_norm(q.insurer), []).append(q)
    out: list[Quote] = []
    for group in by_insurer.values():
        group.sort(key=lambda q: q.revision)
        latest = group[-1]
        for q in group:
            q.superseded = q is not latest
            out.append(q)
        if len(group) > 1:
            flags.append(
                Flag(
                    code="REVISION",
                    severity=Severity.INFO,
                    message=f"Revision {latest.revision} supersedes revision(s) "
                    f"{', '.join(str(q.revision) for q in group[:-1])}; the latest revision is compared.",
                    insurer=latest.insurer,
                    quote_id=latest.quote_id,
                )
            )
    return out, flags


def check(quotes: list[Quote]) -> list[Flag]:
    active = [q for q in quotes if not q.superseded and q.status == "quoted"]
    flags: list[Flag] = []
    if len(active) < 2:
        flags.append(
            Flag(
                code="TOO_FEW_QUOTES",
                severity=Severity.WARNING,
                message="Fewer than two active quotes to compare.",
            )
        )
        return flags

    def flag(code: str, q: Quote, message: str, severity: Severity = Severity.CRITICAL) -> None:
        flags.append(Flag(code=code, severity=severity, message=message, insurer=q.label, quote_id=q.quote_id))

    currencies = Counter(q.currency for q in active)
    main_currency = currencies.most_common(1)[0][0]
    for q in active:
        if q.currency != main_currency:
            flag(
                "CURRENCY_MISMATCH",
                q,
                f"Quoted in {q.currency} while the others are in {main_currency}; "
                "premiums are not directly comparable.",
            )

    same_ccy = [q for q in active if q.currency == main_currency]
    tsis = [q.total_sum_insured for q in same_ccy if q.total_sum_insured]
    if tsis:
        reference = Counter(tsis).most_common(1)[0][0]
        for q in same_ccy:
            tsi = q.total_sum_insured
            if tsi and abs(tsi - reference) > reference * 0.01:
                flag(
                    "SI_MISMATCH",
                    q,
                    f"Total sum insured {q.currency} {tsi:,.0f} differs from {main_currency} {reference:,.0f} "
                    f"quoted by the others ({len(q.sums_insured)} items insured). Premium is not like-for-like.",
                )

    periods = Counter(q.period_months for q in active if q.period_months)
    if periods:
        main_period = periods.most_common(1)[0][0]
        for q in active:
            if q.period_months and q.period_months != main_period:
                flag(
                    "PERIOD_MISMATCH",
                    q,
                    f"Period of {q.period_months} months vs {main_period} months for others.",
                )

    bases = Counter(_norm(q.valuation_basis or "") for q in active if q.valuation_basis)
    if len(bases) > 1:
        main_basis = bases.most_common(1)[0][0]
        for q in active:
            if q.valuation_basis and _norm(q.valuation_basis) != main_basis:
                flag(
                    "BASIS_MISMATCH",
                    q,
                    f"Different basis of valuation: '{q.valuation_basis}'.",
                    Severity.WARNING,
                )
    return flags
