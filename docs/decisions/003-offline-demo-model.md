# ADR 003: Offline demo model

**Status:** accepted

**Decision.** `LLM_PROVIDER=offline` (the default) runs the whole system without an API key: extraction reads the
bundled answer key for the 14 synthetic quotes; matching, recommendation and chat use deterministic rules.

**Consequences.** CI, tests and live demos never depend on a free-tier quota. Extraction accuracy must be measured
with a real LLM (`.github/workflows/evals.yml`), which is stated in every eval report.
