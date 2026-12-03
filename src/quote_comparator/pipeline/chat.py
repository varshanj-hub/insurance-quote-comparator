"""Graph 2 - Q&A (LangGraph): guard -> answer (one LLM call, full context) -> citation check -> retry once."""

from __future__ import annotations

from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from quote_comparator import guardrails, observability
from quote_comparator.domain.models import ChatAnswer, ParsedDocument
from quote_comparator.pipeline.deps import PipelineDeps
from quote_comparator.services import chat

MAX_ATTEMPTS = 2
RETRY_NOTE = "\n(Your previous answer cited text that could not be found. Copy excerpts exactly from the quote.)"


class ChatState(TypedDict, total=False):
    submission_id: str
    question: str
    attempts: int
    ok: bool
    answer: dict[str, Any]


def build_chat_graph(deps: PipelineDeps) -> Any:
    def guard(state: ChatState) -> dict[str, Any]:
        refusal = guardrails.check_question(state["question"])
        if refusal:
            observability.record_metric("chat_refused", 1)
            return {"ok": True, "answer": ChatAnswer(answer=refusal, not_found=True).model_dump()}
        return {"attempts": 0}

    def answer(state: ChatState) -> dict[str, Any]:
        sub = deps.submissions.get(state["submission_id"])
        if sub is None:
            raise KeyError(state["submission_id"])
        quotes = deps.quotes.for_submission(sub.submission_id)
        docs: dict[str, ParsedDocument] = {}
        for q in quotes:
            d = deps.documents.get(q.file_hash)
            if d:
                docs[q.file_hash] = d
        attempts = state.get("attempts", 0)
        question = state["question"] + (RETRY_NOTE if attempts else "")
        raw = deps.llm.answer(question, chat.build_context(sub, quotes, docs))
        final, ok = chat.finalize_answer(raw, quotes, docs)
        observability.record_metric("chat_citations_valid", 1.0 if ok else 0.0)
        return {"answer": final.model_dump(), "ok": ok, "attempts": attempts + 1}

    def fallback(state: ChatState) -> dict[str, Any]:
        return {"answer": chat.NOT_FOUND.model_dump(), "ok": True}

    def after_guard(state: ChatState) -> str:
        return END if state.get("answer") else "answer"

    def after_answer(state: ChatState) -> str:
        if state.get("ok"):
            return END
        return "answer" if state.get("attempts", 0) < MAX_ATTEMPTS else "fallback"

    g = StateGraph(ChatState)
    g.add_node("guard", guard)
    g.add_node("answer", answer)
    g.add_node("fallback", fallback)
    g.add_edge(START, "guard")
    g.add_conditional_edges("guard", after_guard, ["answer", END])
    g.add_conditional_edges("answer", after_answer, ["answer", "fallback", END])
    g.add_edge("fallback", END)
    return g.compile()


def ask(graph: Any, submission_id: str, question: str) -> ChatAnswer:
    result = graph.invoke({"submission_id": submission_id, "question": question})
    return ChatAnswer.model_validate(result["answer"])
