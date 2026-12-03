"""Deterministic checks on one extracted quote. Produces Flags; some trigger a corrective re-extraction."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from quote_comparator import guardrails
from quote_comparator.domain.models import Flag, ParsedDocument, Quote, Severity
from quote_comparator.services import provenance

VAT_RATE = 0.05
_PLACEHOLDER = re.compile(r"\bto be advised\b|\bTBA\b|\[[A-Za-z ]+\]", re.IGNORECASE)


@dataclass
class ValidationResult:
    flags: list[Flag] = field(default_factory=list)
    retry_feedback: list[str] = field(default_factory=list)

    @property
    def should_retry(self) -> bool:
        return bool(self.retry_feedback)


def _close(a: float, b: float, tol: float = 0.005) -> bool:
    return abs(a - b) <= max(1.0, abs(b) * tol)


def calculated_gross(quote: Quote) -> float | None:
    p = quote.premium
    if not p or p.net_premium is None:
        return None
    return round((p.net_premium or 0) + (p.vat or 0) + (p.fees or 0), 2)


def validate_quote(quote: Quote, document: ParsedDocument) -> ValidationResult:
    r = ValidationResult()

    def flag(code: str, severity: Severity, message: str) -> None:
        r.flags.append(
            Flag(code=code, severity=severity, message=message, insurer=quote.label, quote_id=quote.quote_id)
        )

    if document.suspicious_text:
        hits = guardrails.find_injection(" ".join(document.suspicious_text))
        detail = f" Instruction-like phrases: {', '.join(hits)}." if hits else ""
        flag(
            "HIDDEN_TEXT",
            Severity.CRITICAL,
            "Hidden (white or tiny) text found in the PDF and excluded from processing." + detail,
        )
    visible_hits = guardrails.find_injection(document.full_text)
    if visible_hits:
        flag(
            "INJECTION_TEXT",
            Severity.CRITICAL,
            f"Instruction-like text in the quote: {', '.join(visible_hits)}.",
        )

    if quote.status == "declined":
        flag("DECLINED", Severity.INFO, f"Declined: {quote.decline_reason or 'no reason given'}.")
        return r

    p = quote.premium
    if p is None or p.gross_premium is None:
        r.retry_feedback.append("Premium section missing: extract base rate, premiums, VAT, fees and gross total.")
        flag("PREMIUM_MISSING", Severity.CRITICAL, "Premium figures could not be extracted.")
    if not quote.total_sum_insured:
        r.retry_feedback.append("Total sum insured missing: extract the total and each insured item.")
        flag("TSI_MISSING", Severity.CRITICAL, "Total sum insured could not be extracted.")
    if not quote.clauses:
        r.retry_feedback.append("No extensions/warranties/exclusions extracted: list every clause by exact name.")
        flag("CLAUSES_MISSING", Severity.CRITICAL, "No clauses were extracted.")

    tsi = quote.total_sum_insured or 0
    if quote.sums_insured and tsi:
        items = sum(i.amount for i in quote.sums_insured)
        if not _close(items, tsi):
            flag(
                "SI_ITEMS_MISMATCH",
                Severity.CRITICAL,
                f"Insured items add up to {items:,.0f} but the stated total is {tsi:,.0f}.",
            )

    if p and p.gross_premium is not None:
        cur = quote.currency
        if p.base_rate is not None and p.base_premium and tsi:
            if not 0.0001 <= p.base_rate <= 0.02:
                flag(
                    "RATE_RANGE",
                    Severity.WARNING,
                    f"Base rate {p.base_rate:.4%} is outside the expected range.",
                )
            expected = p.base_rate * tsi
            if not _close(expected, p.base_premium):
                flag(
                    "BASE_PREMIUM_MISMATCH",
                    Severity.WARNING,
                    f"Rate x TSI = {cur} {expected:,.0f} but base premium is stated as {cur} {p.base_premium:,.0f}.",
                )
        if p.net_premium is not None and p.base_premium is not None:
            expected_net = (p.base_premium or 0) + (p.terrorism_premium or 0)
            if not _close(expected_net, p.net_premium):
                flag(
                    "NET_PREMIUM_MISMATCH",
                    Severity.WARNING,
                    f"Base + terrorism = {cur} {expected_net:,.0f} but net premium is {cur} {p.net_premium:,.0f}.",
                )
        if p.net_premium is not None and p.vat is not None and not _close(p.net_premium * VAT_RATE, p.vat, 0.01):
            flag("VAT_MISMATCH", Severity.WARNING, f"VAT {cur} {p.vat:,.0f} is not 5% of net premium.")
        calc = calculated_gross(quote)
        if calc is not None and not _close(calc, p.gross_premium, 0.0001):
            flag(
                "PREMIUM_MISMATCH",
                Severity.CRITICAL,
                f"Stated gross premium {cur} {p.gross_premium:,.0f} does not match calculated "
                f"{cur} {calc:,.0f} (difference {cur} {p.gross_premium - calc:,.0f}).",
            )

    placeholders = sorted(
        {c.name for c in quote.clauses if _PLACEHOLDER.search(c.wording)}
        | ({"Period of insurance"} if quote.period_months is None else set())
    )
    if placeholders:
        flag("TO_BE_ADVISED", Severity.WARNING, f"Wording to be confirmed: {', '.join(placeholders)}.")

    if quote.validity_days is not None and quote.validity_days <= 15:
        flag("SHORT_VALIDITY", Severity.WARNING, f"Quote is valid for only {quote.validity_days} days.")

    missing = provenance.unlocated(quote)
    if missing:
        shown = ", ".join(missing[:6]) + (f" and {len(missing) - 6} more" if len(missing) > 6 else "")
        flag(
            "SOURCE_NOT_FOUND",
            Severity.WARNING,
            f"Could not locate source text for {shown}. Check these against the PDF.",
        )
    return r
