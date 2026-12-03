# Governance and controls

Context: in the UAE, insurance brokers are supervised by the Central Bank (CBUAE). Its February 2026 guidance note
on responsible AI applies to licensed financial institutions, treats LLMs as AI, keeps accountability with the
institution and expects an inventory of AI models. Onshore personal data falls under Federal Decree-Law No. 45 of
2021 (PDPL); DIFC/ADGM have their own regimes. This is design context, not legal advice.

**Classification:** decision support. The AI drafts, a licensed broker decides, nothing reaches a client automatically.

## Roles
| Role | Responsibility |
|---|---|
| Business owner (Head of Broking) | Accountable for outcomes; approves recommendation criteria |
| System owner | Prompts, models, evaluations, monitoring |
| Reviewer | Confirms matches, resolves flags, corrects values, marks reviewed |
| Approver | Final approval (must differ from the reviewer) |
| Compliance / DPO | Periodic review, audit, data protection |

## Controls implemented
| Control | Where |
|---|---|
| Maker-checker: draft -> reviewed -> approved by a different person | `governance.py`, API `/mark-reviewed`, `/approve` |
| Critical flags block approval; resolutions need a reason | `governance.approve`, `resolve_flag` |
| Every correction logged (old, new, reason, who, when) and re-review required | `application.correct`, `audit_events` |
| Commission excluded from AI inputs (no field exists; unit-tested) | `tests/unit/test_governance_llm.py` |
| Equivalent-name matches only become reusable after broker confirmation | `services/matching.py` |
| Number checker on AI narrative; unverified figures flagged | `services/recommendation.py` |
| Prompt-injection defences | `services/parsing.py`, `guardrails.py`, prompts |
| Kill switches | `PIPELINE_ENABLED`, `AI_RECOMMENDATION_ENABLED` |
| Daily LLM call cap | `MAX_LLM_CALLS_PER_DAY` (`llm_usage` table) |
| Versioned prompts | `resources/prompts/*.vN.md` (extraction is v2; earlier versions are kept) |
| Draft marking until approved | Excel title, Word banner, download file names |

## Risk register
| Risk | Likelihood | Impact | Control | Owner |
|---|---|---|---|---|
| Wrong value extracted | Medium | High | Source location, validation, verify, corrections, evals | System owner |
| Misleading "not provided" due to clause naming | Medium | High | Equivalent-name groups, exact names shown | Reviewer |
| Invented figure in recommendation | Low | High | Number checker, broker review | System owner |
| Prompt injection in a PDF | Low | High | Hidden text stripped, critical flag, data delimiters | System owner |
| Non-comparable quotes ranked | Medium | Medium | Comparability check before ranking | Reviewer |
| Client data used for model training | Medium | High | Synthetic data only on free tier; paid/no-training terms in production | DPO |
| LLM quota exhausted during use | Medium | Low | Cache, dedupe, daily cap, offline demo mode | System owner |
