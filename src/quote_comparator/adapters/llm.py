"""Language model adapters.

- GeminiModel:  real LLM calls via LangChain (structured output into Pydantic models).
- OfflineModel: deterministic demo model. Reads only the bundled synthetic quotes (answer key) and uses
                rule-based matching, scoring and retrieval. Lets the whole system run with no API key.
- CachedModel:  wraps either one: disk cache (never pay twice for the same input) + daily call cap + metrics.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import threading
import time
from collections.abc import Callable
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError
from rapidfuzz import fuzz

from quote_comparator import observability
from quote_comparator.domain.models import (
    ChatAnswer,
    Citation,
    ClientRequirements,
    ExtractedQuote,
    InsurerAssessment,
    InsurerSnapshot,
    MatchSuggestion,
    MatchSuggestions,
    ParsedDocument,
    Recommendation,
)
from quote_comparator.domain.ports import LanguageModel

T = TypeVar("T", bound=BaseModel)
log = observability.get_logger(__name__)


class LLMError(RuntimeError):
    pass


@lru_cache
def load_prompt(name: str) -> str:
    return resources.files("quote_comparator.resources.prompts").joinpath(name).read_text(encoding="utf-8")


def _json(obj: Any) -> str:
    return json.dumps(obj, indent=1, default=str)


# Tags that fence untrusted data in the prompts. Untrusted text must not be able to open or close them.
PROMPT_TAGS = ("quote_document", "context", "client_requirements", "verified_comparison")
_TAG_RE = re.compile(r"<(\s*/?\s*(?:" + "|".join(PROMPT_TAGS) + r")\b)", re.IGNORECASE)


def fence(text: str) -> str:
    """Neutralise prompt delimiter tags inside untrusted text (PDF text, file names, user notes)."""
    return _TAG_RE.sub(r"&lt;\1", text)


def extraction_message(document: ParsedDocument, feedback: str | None = None) -> str:
    name = re.sub(r"[<>'\"\r\n]", "_", document.file_name)
    user = f"<quote_document file='{name}'>\n{fence(document.full_text)}\n</quote_document>"
    if feedback:
        user += f"\n\nA previous extraction failed these checks. Fix them:\n{fence(feedback)}"
    return user


def recommendation_message(requirements: ClientRequirements, comparison_text: str) -> str:
    return (
        f"<client_requirements>\n{fence(requirements.model_dump_json(indent=1))}\n</client_requirements>\n"
        f"<verified_comparison>\n{fence(comparison_text)}\n</verified_comparison>"
    )


def chat_message(question: str, context: str) -> str:
    return f"<context>\n{fence(context)}\n</context>\n\nQuestion: {fence(question)}"


# =========================================================================== Gemini
# Overload / rate-limit / timeout answers from the API are temporary: retry them with exponential backoff
# (5 attempts: ~4, 8, 16, 32 s). Permanent errors (bad request, unknown model, auth) fail immediately.
TRANSIENT_ATTEMPTS = 5
EXTRACT_PROMPT = "extract_quote.v2.md"  # v2: exclusions are "Excluded", not "Included"
TRANSIENT_BASE_DELAY_S = 4.0
_TRANSIENT_RE = re.compile(
    r"\b(429|500|502|503|504)\b|RESOURCE_EXHAUSTED|UNAVAILABLE|DEADLINE_EXCEEDED|high demand|overloaded", re.I
)
_sleep = time.sleep


def is_transient(exc: BaseException) -> bool:
    seen: BaseException | None = exc
    while seen is not None:  # the LangChain error wraps the google-genai one
        if _TRANSIENT_RE.search(f"{type(seen).__name__} {seen}"):
            return True
        seen = seen.__cause__
    return False


class GeminiModel:
    name = "gemini"

    def __init__(self, api_key: str, extract_model: str, chat_model: str) -> None:
        if not api_key:
            raise LLMError("GOOGLE_API_KEY is required when LLM_PROVIDER=gemini")
        from langchain_google_genai import ChatGoogleGenerativeAI

        self.extract_model, self.chat_model = extract_model, chat_model
        # identifies everything that shapes an answer, so cached results are not reused across models or prompts
        prompts = [load_prompt(p) for p in (EXTRACT_PROMPT, "match_clauses.v1.md", "recommend.v1.md", "chat.v1.md")]
        prompt_hash = hashlib.sha256("\n".join(prompts).encode()).hexdigest()[:16]
        self.fingerprint = f"gemini|{extract_model}|{chat_model}|{prompt_hash}"
        self._strong = ChatGoogleGenerativeAI(
            model=extract_model, temperature=0, google_api_key=api_key, max_retries=3, timeout=120
        )
        self._light = ChatGoogleGenerativeAI(
            model=chat_model, temperature=0, google_api_key=api_key, max_retries=3, timeout=60
        )

    def _structured(self, llm: Any, schema: type[T], system: str, user: str) -> T:
        from langchain_core.messages import HumanMessage, SystemMessage

        runnable = llm.with_structured_output(schema)
        messages = [SystemMessage(content=system), HumanMessage(content=user)]
        for attempt in range(1, TRANSIENT_ATTEMPTS + 1):
            try:
                result = runnable.invoke(messages)
                break
            except Exception as exc:
                if attempt == TRANSIENT_ATTEMPTS or not is_transient(exc):
                    raise
                delay = TRANSIENT_BASE_DELAY_S * 2 ** (attempt - 1) * (0.75 + random.random() / 2)
                log.warning(
                    "llm_transient_error_retrying", attempt=attempt, delay_s=round(delay, 1), error=str(exc)[:200]
                )
                _sleep(delay)
        if isinstance(result, dict):
            result = schema.model_validate(result)
        if not isinstance(result, schema):
            raise LLMError(f"Model returned no {schema.__name__}")
        return result

    def extract_quote(self, document: ParsedDocument, feedback: str | None = None) -> ExtractedQuote:
        user = extraction_message(document, feedback)
        return self._structured(self._strong, ExtractedQuote, load_prompt(EXTRACT_PROMPT), user)

    def suggest_matches(self, unmatched: dict[str, list[str]], category: str) -> MatchSuggestions:
        user = f"Category: {category}\nClause names by insurer:\n{_json(unmatched)}"
        return self._structured(self._light, MatchSuggestions, load_prompt("match_clauses.v1.md"), user)

    def recommend(
        self, snapshots: list[InsurerSnapshot], requirements: ClientRequirements, comparison_text: str
    ) -> Recommendation:
        user = recommendation_message(requirements, comparison_text)
        return self._structured(self._strong, Recommendation, load_prompt("recommend.v1.md"), user)

    def answer(self, question: str, context: str) -> ChatAnswer:
        user = chat_message(question, context)
        return self._structured(self._light, ChatAnswer, load_prompt("chat.v1.md"), user)


# =========================================================================== Offline demo model
@lru_cache
def load_demo_specs() -> list[dict[str, Any]]:
    root = resources.files("quote_comparator.resources.demo").joinpath("specs")
    specs = []
    for item in sorted(root.iterdir(), key=lambda p: p.name):
        if item.name.endswith(".json"):
            specs.append(json.loads(item.read_text(encoding="utf-8")))
    return specs


_SYNONYMS: list[set[str]] = [
    {"glass", "glazing"},
    {"brigade", "fire fighting", "firefighting", "extinguishing"},
    {"architects", "professional fees", "surveyors", "consulting engineers"},
    {"debris"},
    {"locks", "keys"},
    {"terrorism", "sabotage"},
    {"expediting", "express"},
    {"stock seasonal", "seasonal increase", "peak season"},
    {"automatic reinstatement", "reinstatement of sum insured"},
    {"capital additions", "new acquisitions"},
    {"temporary removal", "property temporarily removed"},
    {"public authorities", "local authorities"},
    {"mortgagee", "loss payee"},
    {"security", "watchman", "guard"},
    {"hot work", "hot works"},
    {"stillage", "pallet"},
    {"survey", "inspection"},
    {"premium payment"},
    {"claims experience", "loss history"},
    {"communicable disease"},
    {"cyber"},
    {"sanctions"},
    {"sprinkler"},
]
_STOP = {
    "the",
    "and",
    "for",
    "what",
    "which",
    "does",
    "is",
    "are",
    "of",
    "a",
    "an",
    "in",
    "on",
    "to",
    "do",
    "how",
    "much",
    "with",
    "this",
    "that",
    "quote",
    "quotes",
    "insurer",
    "insurers",
    "cover",
    "covered",
    "under",
    "any",
    "there",
    "their",
    "they",
    "its",
    "it",
    "about",
    "tell",
    "me",
    "please",
    "can",
    "you",
    "limit",
    "limits",
    "long",
    "each",
    "included",
    "include",
    "provide",
    "provided",
    "offer",
    "offered",
    "level",
    "give",
    "show",
    "list",
    "all",
    "have",
    "has",
    "get",
}


_WORD_SYNONYMS: dict[str, tuple[str, ...]] = {
    "deductible": ("deductible", "excess", "each and every loss"),
    "deductibles": ("deductible", "excess", "each and every loss"),
    "excess": ("deductible", "excess"),
    "flood": ("flood", "natural perils"),
    "storm": ("storm", "natural perils"),
    "terrorism": ("terror", "sabotage"),
    "glass": ("glass",),
    "warranty": ("warranty", "warranted"),
    "validity": ("valid", "validity"),
    "valid": ("valid", "validity"),
}


def _concept(name: str) -> int | None:
    low = name.lower()
    for i, words in enumerate(_SYNONYMS):
        if any(w in low for w in words):
            return i
    return None


class OfflineModel:
    """Deterministic stand-in for the LLM. Only understands the bundled demo quotes."""

    name = "offline"

    def extract_quote(self, document: ParsedDocument, feedback: str | None = None) -> ExtractedQuote:
        text = document.full_text
        matches = [s for s in load_demo_specs() if s["quote"].get("reference") and s["quote"]["reference"] in text]
        if matches:  # longest reference wins ("...-0815-R2" must not match the "...-0815" spec)
            best = max(matches, key=lambda s: len(s["quote"]["reference"]))
            return ExtractedQuote.model_validate(best["quote"])
        raise LLMError(
            "Offline demo mode can only read the bundled demo quotes. "
            "Set LLM_PROVIDER=gemini and GOOGLE_API_KEY to process other PDFs."
        )

    def suggest_matches(self, unmatched: dict[str, list[str]], category: str) -> MatchSuggestions:
        items = [(ins, n) for ins, names in unmatched.items() for n in names]
        used: set[str] = set()
        suggestions: list[MatchSuggestion] = []
        for i, (ins_a, a) in enumerate(items):
            if a in used:
                continue
            cluster, best = [a], 0.0
            for ins_b, b in items[i + 1 :]:
                if b in used or ins_b == ins_a or ins_b in {x for x, n in items if n in cluster and x != ins_a}:
                    continue
                score = fuzz.token_set_ratio(a.lower(), b.lower()) / 100
                same_concept = _concept(a) is not None and _concept(a) == _concept(b)
                if same_concept or score >= 0.85:
                    cluster.append(b)
                    best = max(best, 0.9 if same_concept else score)
            if len(cluster) > 1:
                used.update(cluster)
                suggestions.append(
                    MatchSuggestion(
                        category=category,  # type: ignore[arg-type]
                        canonical_name=min(cluster, key=len),
                        members=cluster,
                        confidence=round(best, 2),
                        reason="Names describe the same coverage (keyword and similarity match).",
                    )
                )
        return MatchSuggestions(suggestions=suggestions)

    def recommend(
        self, snapshots: list[InsurerSnapshot], requirements: ClientRequirements, comparison_text: str
    ) -> Recommendation:
        quoted = [s for s in snapshots if not s.declined and s.gross_calculated]
        if not quoted:
            return Recommendation(recommended_insurer="None", executive_summary="No usable quotes were received.")
        cheapest = min(s.gross_calculated or 0 for s in quoted)
        main_ccy = max({s.currency for s in quoted}, key=lambda c: sum(1 for s in quoted if s.currency == c))
        best_storm = min((s.scenario_deductibles.get("natural@1000000") or 1e12) for s in quoted)
        must_terror = any("terror" in m.lower() for m in requirements.must_have)

        def score(s: InsurerSnapshot) -> float:
            value = 0.35 * (cheapest / (s.gross_calculated or 1))
            value += 0.35 * (s.coverage_provided / max(s.coverage_total, 1))
            storm = s.scenario_deductibles.get("natural@1000000")
            value += 0.2 * (best_storm / storm if storm else 0.2)
            value -= 0.04 * s.warranties / 3
            value -= 0.15 * sum(1 for f in s.open_flags if "mismatch" in f.lower() or "differs" in f.lower())
            if s.currency != main_ccy:
                value -= 0.5
            if must_terror and not s.terrorism_covered:
                value -= 0.5
            if requirements.budget_max and (s.gross_calculated or 0) > requirements.budget_max:
                value -= 0.3
            return value

        ranked = sorted(quoted, key=score, reverse=True)
        top = ranked[0]
        alt = ranked[1] if len(ranked) > 1 else None
        cheap = min(quoted, key=lambda s: s.gross_calculated or 0)

        def money(s: InsurerSnapshot) -> str:
            return f"{s.currency} {s.gross_calculated:,.0f}"

        summary = (
            f"{len(quoted)} quotations were compared. {cheap.label} is the cheapest at {money(cheap)}. "
            f"{top.label} offers the best overall balance, providing {top.coverage_provided} of "
            f"{top.coverage_total} extensions for {money(top)}"
        )
        if top is not cheap:
            diff = (top.gross_calculated or 0) - (cheap.gross_calculated or 0)
            pct = diff / (cheap.gross_calculated or 1) * 100
            summary += f", which is {top.currency} {diff:,.0f} ({pct:.1f}%) more than the cheapest option."
        else:
            summary += "."
        rationale = [
            f"{top.label} provides {top.coverage_provided} of {top.coverage_total} extensions "
            f"and terrorism cover is {'included' if top.terrorism_covered else 'not included'}.",
            f"Storm/flood deductible: {top.storm_deductible or 'not stated'}.",
        ]
        if top.unique_coverages:
            rationale.append(f"Only {top.label} offers: {', '.join(top.unique_coverages)}.")
        if top.open_flags:
            rationale.append(f"Resolve before presenting: {'; '.join(top.open_flags)}")
        fit = []
        if requirements.budget_max:
            within = [s.label for s in quoted if (s.gross_calculated or 0) <= requirements.budget_max]
            fit.append(f"Within budget: {', '.join(within) or 'none'}.")
        if must_terror:
            fit.append(
                "Terrorism cover required; provided by: "
                + (", ".join(s.label for s in quoted if s.terrorism_covered) or "none")
                + "."
            )
        if requirements.financed:
            fit.append("Property is financed: confirm the Loss Payee / Mortgagee clause with the selected insurer.")
        assessments = []
        for s in quoted:
            strengths, weaknesses = [], []
            if s is cheap:
                strengths.append("Lowest premium.")
            if s.coverage_provided == max(x.coverage_provided for x in quoted):
                strengths.append("Broadest set of extensions.")
            if s.unique_coverages:
                strengths.append("Unique: " + ", ".join(s.unique_coverages) + ".")
            if s.missing_coverages:
                weaknesses.append("Missing: " + ", ".join(s.missing_coverages) + ".")
            if not s.terrorism_covered:
                weaknesses.append("No terrorism cover.")
            weaknesses.extend(s.open_flags)
            assessments.append(InsurerAssessment(insurer=s.label, strengths=strengths, weaknesses=weaknesses))
        steps = ["Resolve all open flags with the insurers concerned."]
        steps.append(
            f"Present {top.label} as the preferred option" + (f" with {alt.label} as the alternative." if alt else ".")
        )
        steps.append("On client instruction, return the signed slip with the subjectivity documents.")
        return Recommendation(
            recommended_insurer=top.label,
            alternative_insurer=alt.label if alt else None,
            executive_summary=summary,
            rationale=rationale,
            requirement_fit=fit,
            assessments=assessments,
            next_steps=steps,
        )

    def answer(self, question: str, context: str) -> ChatAnswer:
        blocks = _split_context(context)
        snaps = _snapshots_from_context(context)
        q = question.lower()
        if re.search(r"cheap|premium|cost|price|expensive|how much", q) and snaps:
            quoted = [s for s in snaps if not s.get("declined") and s.get("gross_calculated")]
            if quoted:
                cheapest = min(quoted, key=lambda s: s["gross_calculated"])
                lines = [f"- {s['label']}: {s['currency']} {s['gross_calculated']:,.0f}" for s in quoted]
                citations = []
                for s in quoted:
                    hit = _find_line(
                        blocks.get(s["label"], []), [f"{s['gross_stated']:,.2f}", f"{s['gross_stated']:,.0f}"]
                    )
                    if hit:
                        citations.append(Citation(insurer=s["label"], page=hit[0], quote=hit[1]))
                return ChatAnswer(
                    answer="Gross premium (calculated from each quote's own figures):\n"
                    + "\n".join(lines)
                    + f"\nCheapest: {cheapest['label']}.",
                    citations=citations,
                )
        target = [ins for ins in blocks if any(w in q for w in ins.lower().split() if len(w) > 3)]
        insurer_words = {w for ins in target for w in ins.lower().split()}
        tokens = [t for t in re.findall(r"[a-z]{3,}", q) if t not in _STOP and t not in insurer_words]
        if not tokens:
            return ChatAnswer(
                answer="Please ask about a specific cover, deductible, premium or condition.", not_found=True
            )
        needed = max(1, -(-len(tokens) * 3 // 5))  # at least 60% of the question's key words
        insurers = target or list(blocks)
        citations, parts = [], []
        for ins in insurers:
            best, best_score = None, 0.0
            for page, line in blocks[ins]:
                low = line.lower()
                overlap = sum(1 for t in tokens if any(syn in low for syn in _WORD_SYNONYMS.get(t, (t,))))
                if overlap < needed:
                    continue
                line_score = overlap + fuzz.partial_ratio(" ".join(tokens), low) / 200
                if line_score > best_score:
                    best, best_score = (page, line), line_score
            if best:
                citations.append(Citation(insurer=ins, page=best[0], quote=best[1]))
                parts.append(f"- {ins}: {best[1]}")
        if not citations:
            return ChatAnswer(answer="This is not stated in the uploaded quotations.", not_found=True)
        return ChatAnswer(answer="Here is what each quote says:\n" + "\n".join(parts), citations=citations)


_HEADER_RE = re.compile(r"^=== QUOTE \| insurer=(?P<ins>.+?) \| quote_id=")


def _split_context(context: str) -> dict[str, list[tuple[int, str]]]:
    blocks: dict[str, list[tuple[int, str]]] = {}
    current, page = None, 0
    for line in context.splitlines():
        m = _HEADER_RE.match(line)
        if m:
            current = m.group("ins")
            blocks[current] = []
            continue
        pm = re.match(r"^\[Page (\d+)\]$", line)
        if pm:
            page = int(pm.group(1))
            continue
        if current and line.strip():
            blocks[current].append((page, line.strip()))
    return blocks


def _snapshots_from_context(context: str) -> list[dict[str, Any]]:
    lines = context.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("VERIFIED COMPARISON SNAPSHOT") and i + 1 < len(lines):
            try:
                data = json.loads(lines[i + 1])
                return data if isinstance(data, list) else []
            except json.JSONDecodeError:
                return []
    return []


def _find_line(lines: list[tuple[int, str]], needles: list[str]) -> tuple[int, str] | None:
    for page, line in lines:
        if any(n in line for n in needles):
            return page, line
    return None


# =========================================================================== caching / quota wrapper
def _write_atomic(path: Path, text: str) -> None:
    """Write via a temporary file + rename so readers never see a half-written cache entry."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    try:
        os.replace(tmp, path)
    except OSError:  # Windows: target briefly open by a reader; the cache is optional, so skip this write
        tmp.unlink(missing_ok=True)


class CachedModel:
    """Disk cache + daily quota + metrics around any LanguageModel."""

    def __init__(
        self,
        inner: LanguageModel,
        cache_dir: Path | None,
        consume_quota: Callable[[], None] | None = None,
    ) -> None:
        self.inner = inner
        self.name = inner.name
        self.fingerprint: str = getattr(inner, "fingerprint", inner.name)
        self.cache_dir = cache_dir
        self.consume_quota = consume_quota

    def _call(self, task: str, schema: type[T], payload: Any, fn: Callable[[], T]) -> T:
        key = hashlib.sha256(f"{self.fingerprint}|{task}|{_json(payload)}".encode()).hexdigest()
        path = self.cache_dir / task / f"{key}.json" if self.cache_dir else None
        if path and path.exists():
            try:
                cached = schema.model_validate_json(path.read_text(encoding="utf-8"))
                observability.record_metric("llm_cache_hit", 1, task=task)
                return cached
            except (OSError, ValidationError) as exc:  # unreadable or corrupt entry: treat as a miss
                log.warning("llm_cache_unreadable", task=task, error=str(exc))
        if self.consume_quota and self.name != "offline":
            self.consume_quota()
        start = time.perf_counter()
        try:
            result = fn()
        except Exception as exc:
            observability.record_metric("llm_error", 1, task=task, provider=self.name)
            log.warning("llm_call_failed", task=task, error=str(exc))
            raise
        observability.record_metric("llm_call_seconds", time.perf_counter() - start, task=task, provider=self.name)
        if path:
            _write_atomic(path, result.model_dump_json())
        return result

    def extract_quote(self, document: ParsedDocument, feedback: str | None = None) -> ExtractedQuote:
        payload = {"text": document.full_text, "feedback": feedback}
        return self._call(
            "extract_quote", ExtractedQuote, payload, lambda: self.inner.extract_quote(document, feedback)
        )

    def suggest_matches(self, unmatched: dict[str, list[str]], category: str) -> MatchSuggestions:
        return self._call(
            "suggest_matches",
            MatchSuggestions,
            {"u": unmatched, "c": category},
            lambda: self.inner.suggest_matches(unmatched, category),
        )

    def recommend(
        self, snapshots: list[InsurerSnapshot], requirements: ClientRequirements, comparison_text: str
    ) -> Recommendation:
        payload = {"r": requirements.model_dump(), "t": comparison_text}
        return self._call(
            "recommend",
            Recommendation,
            payload,
            lambda: self.inner.recommend(snapshots, requirements, comparison_text),
        )

    def answer(self, question: str, context: str) -> ChatAnswer:
        return self._call(
            "answer", ChatAnswer, {"q": question, "c": context}, lambda: self.inner.answer(question, context)
        )


def build_language_model(
    provider: str,
    *,
    api_key: str | None,
    extract_model: str,
    chat_model: str,
    cache_dir: Path | None,
    consume_quota: Callable[[], None] | None,
) -> LanguageModel:
    inner: LanguageModel
    if provider == "gemini":
        inner = GeminiModel(api_key or "", extract_model, chat_model)
    elif provider == "offline":
        inner = OfflineModel()
    else:
        raise LLMError(f"Unknown LLM provider '{provider}'")
    return CachedModel(inner, cache_dir, consume_quota)
