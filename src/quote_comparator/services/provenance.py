"""Locate the source text of every extracted value in the PDF (rapidfuzz). No LLM involved."""

from __future__ import annotations

from rapidfuzz import fuzz

from quote_comparator.domain.models import ParsedDocument, Quote, SourceRef

MATCH_THRESHOLD = 85


def _windows(lines: list[str]) -> list[tuple[int, str]]:
    out = [(i, ln) for i, ln in enumerate(lines)]
    out += [(i, f"{lines[i]} {lines[i + 1]}") for i in range(len(lines) - 1)]
    out += [(i, f"{lines[i]} {lines[i + 1]} {lines[i + 2]}") for i in range(len(lines) - 2)]
    return out


def locate(document: ParsedDocument, needle: str) -> SourceRef:
    needle_l = " ".join(needle.lower().split())
    best = SourceRef()
    for page in document.pages:
        for idx, window in _windows(page.lines):
            if len(window) < 0.6 * min(len(needle_l), 120):
                continue
            score = fuzz.partial_ratio(needle_l, window.lower())
            if score > best.score:
                best = SourceRef(
                    page=page.number,
                    section=page.headings.get(idx) or None,
                    text=window[:300],
                    score=round(score, 1),
                )
    best.found = best.score >= MATCH_THRESHOLD
    return best


def _number_variants(value: float) -> list[str]:
    variants = {f"{value:,.2f}", f"{value:,.0f}", f"{value:.0f}", f"{value:.2f}"}
    return [v for v in variants if v not in {"0", "0.00"}]


def locate_number(document: ParsedDocument, value: float, hints: list[str]) -> SourceRef:
    """Find the line that states a number, preferring lines that contain a hint keyword."""
    fallback: SourceRef | None = None
    for page in document.pages:
        for idx, line in enumerate(page.lines):
            if not any(v in line for v in _number_variants(value)):
                continue
            ref = SourceRef(page=page.number, section=page.headings.get(idx) or None, text=line, score=100, found=True)
            if any(h in line.lower() for h in hints):
                return ref
            fallback = fallback or ref
    return fallback or SourceRef()


_PREMIUM_HINTS = {
    "base_rate": ["rate", "base"],
    "base_premium": ["base", "property"],
    "terrorism_premium": ["terror", "sabotage"],
    "net_premium": ["net"],
    "vat": ["vat", "tax"],
    "fees": ["fee"],
    "gross_premium": ["gross", "total", "payable"],
}


def attach_sources(quote: Quote, document: ParsedDocument) -> Quote:
    """Return a copy of the quote with SourceRefs on deductibles, clauses and premium figures."""
    q = quote.model_copy(deep=True)
    for d in q.deductibles:
        d.source = locate(document, f"{d.peril} {d.term.wording}")
        if not d.source.found:
            d.source = locate(document, d.term.wording) if len(d.term.wording) > 12 else d.source
    for c in q.clauses:
        ref = locate(document, f"{c.name} {c.wording}" if c.wording.lower() != "included" else c.name)
        if not ref.found:
            ref = locate(document, c.name)
        c.source = ref
    if q.premium:
        for field, hints in _PREMIUM_HINTS.items():
            value = getattr(q.premium, field)
            if value is None or value == 0:
                continue
            if field == "base_rate":
                pct = value * 100
                ref = SourceRef()
                for fmt in (f"{pct:.3f}%", f"{pct:.2f}%", f"{pct:.4f}%"):
                    ref = locate(document, fmt)
                    if ref.found:
                        break
            else:
                ref = locate_number(document, float(value), hints)
            q.premium_sources[field] = ref
    return q


def unlocated(quote: Quote) -> list[str]:
    names = [f"Deductible '{d.peril}'" for d in quote.deductibles if not (d.source and d.source.found)]
    names += [f"'{c.name}'" for c in quote.clauses if not (c.source and c.source.found)]
    names += [f"premium field '{k}'" for k, v in quote.premium_sources.items() if not v.found]
    return names
