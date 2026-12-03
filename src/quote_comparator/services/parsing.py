"""PDF → pages, lines and section headings (pdfplumber). Hidden text is removed before any LLM sees it."""

from __future__ import annotations

import io
import re
from typing import Any

import pdfplumber

from quote_comparator.domain.models import ParsedDocument, ParsedPage

_HEADING_PATTERNS = [
    re.compile(r"^\d{1,2}\.\s+[A-Z][A-Za-z&/,'()\- ]{3,}$"),
    re.compile(r"^(PART|Part)\s+[A-H]\b.*$"),
    re.compile(r"^(SECTION|Section)\s+\d+\b.*$"),
    re.compile(r"^(Table|TABLE)\s+\d+\b.*$"),
]


class ParsingError(ValueError):
    """Raised when a PDF cannot be read or has no extractable text."""


def is_heading(line: str) -> bool:
    s = line.strip()
    if not s or len(s) > 80:
        return False
    if any(p.match(s) for p in _HEADING_PATTERNS):
        return True
    letters = [c for c in s if c.isalpha()]
    return len(letters) >= 6 and s.upper() == s and not any(ch.isdigit() for ch in s[:3])


def _is_hidden(obj: dict[str, Any]) -> bool:
    """Characters a human reader cannot see: tiny or white text."""
    if obj.get("object_type") != "char":
        return False
    if float(obj.get("size", 10)) < 3.0:
        return True
    color = obj.get("non_stroking_color")
    if color is None:
        return False
    values = color if isinstance(color, list | tuple) else [color]
    try:
        nums = [float(v) for v in values]
    except (TypeError, ValueError):
        return False
    if len(nums) == 4:  # CMYK white = all zeros
        return all(v <= 0.02 for v in nums)
    return bool(nums) and all(v >= 0.97 for v in nums)


def count_pages(data: bytes) -> int:
    """Number of pages, without extracting any text. Raises ParsingError if the file cannot be opened."""
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            return len(pdf.pages)
    except Exception as exc:  # pdfplumber raises several exception types
        raise ParsingError(str(exc)) from exc


def parse_pdf(data: bytes, file_name: str, file_hash: str) -> ParsedDocument:
    pages: list[ParsedPage] = []
    hidden: list[str] = []
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            current_heading = ""
            for number, page in enumerate(pdf.pages, start=1):
                hidden_chars = [c["text"] for c in page.chars if _is_hidden(c)]
                if hidden_chars:
                    hidden.append("".join(hidden_chars)[:500])
                visible = page.filter(lambda obj: not _is_hidden(obj))
                text = visible.extract_text() or ""
                lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
                headings: dict[int, str] = {}
                for i, ln in enumerate(lines):
                    if is_heading(ln):
                        current_heading = ln
                    headings[i] = current_heading
                pages.append(ParsedPage(number=number, text="\n".join(lines), lines=lines, headings=headings))
    except Exception as exc:  # pdfplumber raises several exception types
        raise ParsingError(f"Could not read PDF '{file_name}': {exc}") from exc

    if not any(p.text for p in pages):
        raise ParsingError(f"'{file_name}' has no extractable text (scanned PDFs are not supported).")
    return ParsedDocument(file_name=file_name, file_hash=file_hash, pages=pages, suspicious_text=hidden)
