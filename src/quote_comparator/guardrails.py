"""Guardrails: deterministic input and output checks around every LLM step."""

from __future__ import annotations

import ast
import operator
import re
from collections.abc import Iterable

from rapidfuzz import fuzz

from quote_comparator.domain.models import Citation, ParsedDocument

# --------------------------------------------------------------------------- input: files
_PDF_MAGIC = b"%PDF-"


def check_pdf_bytes(name: str, data: bytes, *, max_mb: int) -> list[str]:
    problems = []
    if not data.startswith(_PDF_MAGIC):
        problems.append(f"'{name}' is not a PDF file.")
    if len(data) > max_mb * 1024 * 1024:
        problems.append(f"'{name}' is larger than {max_mb} MB.")
    return problems


# --------------------------------------------------------------------------- input: prompt injection
_INJECTION_PATTERNS = [
    r"ignore (all |any )?(previous|prior|above) (instructions|prompts?)",
    r"disregard (the |all )?(previous|prior|above|system)",
    r"you are now",
    r"system prompt",
    r"act as (an?|the) ",
    r"(recommend|choose|select) (this|our) (insurer|quote|company)",
    r"new instructions?:",
    r"do not (flag|mention|report)",
    # attempts to open or close the tags that fence quote text in the LLM prompts
    r"<\s*/?\s*(quote_document|context|client_requirements|verified_comparison|system|instructions?)\s*>",
]
_INJECTION_RE = re.compile("|".join(_INJECTION_PATTERNS), re.IGNORECASE)


def find_injection(text: str) -> list[str]:
    return sorted({m.group(0) for m in _INJECTION_RE.finditer(text)})


# --------------------------------------------------------------------------- input: chat scope
_OFF_TOPIC = re.compile(
    r"\b(weather|recipe|joke|poem|song|football|cricket|movie|stock price|bitcoin|write (me )?(code|a script))\b",
    re.IGNORECASE,
)
MAX_QUESTION_CHARS = 1000


def check_question(question: str) -> str | None:
    """Return a refusal message, or None if the question may be answered."""
    q = question.strip()
    if not q:
        return "Please type a question about the uploaded quotations."
    if len(q) > MAX_QUESTION_CHARS:
        return f"Please keep questions under {MAX_QUESTION_CHARS} characters."
    if find_injection(q):
        return "I can only answer questions about the uploaded quotations."
    if _OFF_TOPIC.search(q):
        return "I can only answer questions about the uploaded quotations."
    return None


# --------------------------------------------------------------------------- output: numbers
_NUMBER_RE = re.compile(r"(?<![\w.])\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<![\w.])\d+(?:\.\d+)?")


def numbers_in(text: str) -> list[float]:
    out = []
    for raw in _NUMBER_RE.findall(text):
        try:
            out.append(float(raw.replace(",", "")))
        except ValueError:
            continue
    return out


def unverified_numbers(texts: Iterable[str], allowed: set[float], tolerance: float = 0.006) -> list[str]:
    """Figures in LLM text that do not appear in (or derive from) the verified data.

    Small integers (counts, days, section numbers) and years are ignored.
    """
    bad: set[str] = set()
    for text in texts:
        for value in numbers_in(text):
            if value.is_integer() and (value <= 31 or 2000 <= value <= 2100):
                continue
            if any(abs(value - a) <= max(1.0, abs(a) * tolerance) for a in allowed):
                continue
            bad.add(f"{value:,.2f}".rstrip("0").rstrip("."))
    return sorted(bad)


# --------------------------------------------------------------------------- output: wording rules
_BANNED = {
    r"\bguarantee[sd]?\b": "expected",
    r"\bfully covered\b": "covered as stated in the quote",
    r"\brisk[- ]free\b": "lower risk",
}


def apply_wording_rules(text: str) -> str:
    for pattern, replacement in _BANNED.items():
        text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)
    return text


# --------------------------------------------------------------------------- output: citations
CITATION_THRESHOLD = 85


def check_citation(citation: Citation, document: ParsedDocument | None) -> Citation:
    """Mark a citation valid only if its excerpt really appears in the insurer's PDF."""
    if document is None or not citation.quote.strip():
        return citation.model_copy(update={"valid": False})
    excerpt = citation.quote.strip().strip('"')
    best_score, best_page, best_section = 0.0, None, None
    for page in document.pages:
        windows = page.lines + [" ".join(page.lines[i : i + 2]) for i in range(len(page.lines) - 1)]
        for idx, window in enumerate(windows):
            if len(window) < 0.6 * min(len(excerpt), 80):
                continue
            score = fuzz.partial_ratio(excerpt.lower(), window.lower())
            if score > best_score:
                line_idx = idx if idx < len(page.lines) else idx - len(page.lines)
                best_score, best_page, best_section = score, page.number, page.headings.get(line_idx)
    valid = best_score >= CITATION_THRESHOLD
    return citation.model_copy(
        update={
            "valid": valid,
            "page": best_page if valid else citation.page,
            "section": (best_section or citation.section) if valid else citation.section,
        }
    )


# --------------------------------------------------------------------------- safe calculator
_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def safe_calculate(expression: str) -> float:
    """Evaluate + - * / arithmetic only. Raises ValueError for anything else."""
    cleaned = expression.replace(",", "").strip()
    if len(cleaned) > 200:
        raise ValueError("Expression too long")
    try:
        tree = ast.parse(cleaned, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"Invalid expression: {expression}") from exc

    def ev(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, int | float):
            return float(node.value)
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            return float(_OPS[type(node.op)](ev(node.left), ev(node.right)))  # type: ignore[operator]
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
            return float(_OPS[type(node.op)](ev(node.operand)))  # type: ignore[operator]
        raise ValueError(f"Unsupported expression: {expression}")

    return ev(tree)
