"""PDF text → structured Quote via the language model, then provenance."""

from __future__ import annotations

from quote_comparator.domain.models import ExtractedQuote, ParsedDocument, Quote
from quote_comparator.domain.ports import LanguageModel
from quote_comparator.services import provenance


def extract_quote(
    llm: LanguageModel,
    document: ParsedDocument,
    *,
    submission_id: str,
    source_file: str,
    feedback: str | None = None,
    quote_id: str | None = None,
) -> Quote:
    extracted = llm.extract_quote(document, feedback=feedback)
    return to_quote(extracted, document, submission_id=submission_id, source_file=source_file, quote_id=quote_id)


def to_quote(
    extracted: ExtractedQuote,
    document: ParsedDocument,
    *,
    submission_id: str,
    source_file: str,
    quote_id: str | None = None,
) -> Quote:
    data = extracted.model_dump()
    data["insurer"] = " ".join(extracted.insurer.split())
    currency = (extracted.currency or "").upper().strip() or None
    # A quote with terms always has a currency (AED if none is printed); a decline has none.
    data["currency"] = currency if extracted.status == "declined" else (currency or "AED")
    quote = Quote(
        **data,
        submission_id=submission_id,
        source_file=source_file,
        file_hash=document.file_hash,
        page_count=len(document.pages),
    )
    if quote_id:
        quote.quote_id = quote_id
    if quote.status == "declined":
        return quote
    return provenance.attach_sources(quote, document)
