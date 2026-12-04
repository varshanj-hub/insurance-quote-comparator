# Architecture

## Layers (enforced by import-linter in CI)

```
api / cli               adapters: HTTP (also serves the web page), command line
pipeline                LangGraph orchestration only - nodes call services
services                business logic, depends on domain ports only
domain                  Pydantic models + ports (Protocols); no I/O, no frameworks
adapters                implementations of the ports: LLM, SQL repositories, file store, checkpointer
```
The web page (`src/quote_comparator/web/`: one HTML, one CSS and one JS file, no build step) is served by the API
at `/` and `/static` and talks only to the public endpoints, like any other client.

`bootstrap.py` is the composition root that wires adapters into the pipeline; `application.py` holds the use
cases shared by the API and the CLI.

## Graph 1 - quote processing (one run per upload)

```
START --Send per PDF--> [parse -> extract -> validate --retry once--> extract] --> consolidate
      --> match clauses --> review (interrupt if pending matches / critical flags) --> finalize --> END
```
| Node | What it does | LLM? |
|---|---|---|
| parse | pdfplumber text, headings; hidden text removed and reported | no |
| extract | structured extraction into `ExtractedQuote`; identical files reuse earlier results | yes (1 call) |
| validate | premium maths, sums insured, ranges, placeholders, source located; retry with feedback | no |
| consolidate | revisions supersede older versions; comparability (currency, SI, period, basis) | no |
| match | saved clause library -> exact names -> LLM suggestions for leftovers | sometimes (1 call) |
| review | LangGraph `interrupt()`; resumes from the checkpoint (PostgreSQL with a PostgreSQL `DATABASE_URL`, else a SQLite file in `DATA_DIR`) with broker decisions | no |
| finalize | matrix, deductible scenarios, snapshots, recommendation, number check, Excel + Word | yes (1 call) |

## Graph 2 - Q&A (one run per question)

`guard` (scope + injection) -> `answer` (one call, full context: quote text with page labels + verified
snapshot) -> citation check in Python -> retry once -> fallback "not stated in the quotes".
Full context is used instead of RAG because one submission is ~10k tokens; see ADR 001.

## Data

PostgreSQL (SQLite in development): relational columns for what is filtered or joined (client, building, status,
insurer, file hash) and JSON/JSONB documents for nested quote data. Tables: submissions, quotes, documents,
clause_library, audit_events, metrics, llm_usage. Alembic owns the schema.

## Provenance

The LLM returns values only. `services/provenance.py` finds each value's source line in the PDF text with
rapidfuzz (page, section heading, exact text). Excel cells carry this as comments; the `Sources` sheet lists all.
