"""Upload checks and fingerprinting."""

from __future__ import annotations

import hashlib

from quote_comparator import guardrails
from quote_comparator.services import parsing


class IngestionError(ValueError):
    pass


def file_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def check_upload(
    files: list[tuple[str, bytes]], *, max_mb: int, min_files: int, max_files: int, max_pages: int | None = None
) -> None:
    """Raise IngestionError with every problem found, so the broker can fix them in one go."""
    problems: list[str] = []
    if not min_files <= len(files) <= max_files:
        problems.append(f"Upload between {min_files} and {max_files} quotation PDFs (got {len(files)}).")
    seen: set[str] = set()
    for name, data in files:
        file_problems = guardrails.check_pdf_bytes(name, data, max_mb=max_mb)
        problems.extend(file_problems)
        if max_pages is not None and not file_problems:
            try:
                pages = parsing.count_pages(data)
            except parsing.ParsingError:
                problems.append(f"'{name}' could not be opened as a PDF.")
            else:
                if pages > max_pages:
                    problems.append(f"'{name}' has {pages} pages; the limit is {max_pages} (MAX_PAGES).")
        digest = file_hash(data)
        if digest in seen:
            problems.append(f"'{name}' is a duplicate of another uploaded file.")
        seen.add(digest)
    if problems:
        raise IngestionError(" ".join(problems))
