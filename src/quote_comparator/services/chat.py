"""Q&A over one submission: full-context prompt (small enough, cacheable), citations checked in Python."""

from __future__ import annotations

import json

from quote_comparator import guardrails
from quote_comparator.domain.models import ChatAnswer, ParsedDocument, Quote, SourceRef, Submission
from quote_comparator.services import provenance

QUOTE_HEADER = "=== QUOTE | insurer={insurer} | quote_id={quote_id} | file={file} ==="


def build_context(submission: Submission, quotes: list[Quote], documents: dict[str, ParsedDocument]) -> str:
    parts = [
        f"CLIENT: {submission.client_name} | RISK: {submission.building_name}",
        "CLIENT REQUIREMENTS: " + submission.requirements.model_dump_json(),
        "VERIFIED COMPARISON SNAPSHOT (computed by the system, not by an LLM):",
        json.dumps([s.model_dump() for s in submission.snapshots], default=str),
    ]
    for q in quotes:
        if q.superseded:
            continue
        doc = documents.get(q.file_hash)
        if doc is None:
            continue
        parts.append(QUOTE_HEADER.format(insurer=q.label, quote_id=q.quote_id, file=q.source_file))
        for page in doc.pages:
            parts.append(f"[Page {page.number}]")
            parts.append(page.text)
    return "\n".join(parts)


def finalize_answer(
    raw: ChatAnswer, quotes: list[Quote], documents: dict[str, ParsedDocument]
) -> tuple[ChatAnswer, bool]:
    """Validate citations and run any calculation. Returns (answer, citations_ok)."""
    by_label = {q.label.lower(): q for q in quotes if not q.superseded}
    checked = []
    for c in raw.citations:
        q = by_label.get(c.insurer.lower()) or next(
            (v for k, v in by_label.items() if c.insurer.lower() in k or k in c.insurer.lower()), None
        )
        doc = documents.get(q.file_hash) if q else None
        checked.append(guardrails.check_citation(c, doc))
    answer = raw.model_copy(update={"citations": checked, "answer": guardrails.apply_wording_rules(raw.answer)})
    if raw.calculation:
        try:
            result = guardrails.safe_calculate(raw.calculation)
            answer.answer += f"\n\nCalculation: {raw.calculation} = {result:,.2f}"
        except ValueError:
            answer.answer += "\n\n(The requested calculation could not be evaluated safely.)"
    citations_ok = raw.not_found or (bool(checked) and all(c.valid for c in checked))
    return answer, citations_ok


NOT_FOUND = ChatAnswer(
    answer="I couldn't find support for that in the uploaded quotations, so I won't guess. "
    "Please check the source PDFs or rephrase the question.",
    not_found=True,
)


def verify_item(quote: Quote, document: ParsedDocument, item: str) -> dict[str, object]:
    """Re-check one comparison item (clause name or deductible peril) against the PDF."""
    target = item.lower().strip()
    stored: str | None = None
    for c in quote.clauses:
        if c.name.lower() == target:
            stored = f"{c.name}: {c.wording}"
    for d in quote.deductibles:
        if d.peril.lower() == target:
            stored = f"{d.peril}: {d.term.wording}"
    if stored is None:
        return {"status": "not_in_quote", "message": f"'{item}' is not in {quote.label}'s extracted quote."}
    ref: SourceRef = provenance.locate(document, stored)
    status = "match" if ref.found else "mismatch"
    return {
        "status": status,
        "stored_value": stored,
        "source": ref.model_dump(),
        "message": (
            f"Matches the PDF (page {ref.page}, {ref.section})."
            if ref.found
            else "The stored value could not be found in the PDF. Please correct it."
        ),
    }
