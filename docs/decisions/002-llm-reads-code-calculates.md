# ADR 002: The LLM reads and writes; code calculates, compares and checks

**Status:** accepted

**Decision.** LLM calls are limited to extraction, equivalent-name suggestions, the recommendation narrative and
chat answers. Arithmetic, comparability, the comparison matrix, deductible scenarios, provenance, citation checks
and rendering are deterministic Python.

**Consequences.** Numbers are reproducible and testable; the LLM cannot silently change a premium. The number
checker flags any figure in AI text that is not in the verified data.
