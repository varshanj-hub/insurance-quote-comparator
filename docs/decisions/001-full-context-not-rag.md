# ADR 001: Full-context Q&A instead of RAG for one submission

**Status:** accepted

**Context.** Brokers ask questions about the 2-6 quotes of one building. Three quotes are ~7-10k tokens.

**Decision.** Send all quote text (with page/section labels) plus the verified snapshot in one cached prompt. One
LLM call per question; citations are verified in Python.

**Consequences.** No retrieval misses, simpler system, cheap with prompt caching. RAG (pgvector) becomes necessary
only for questions across a client's whole portfolio or history; that is the documented path to scale.
