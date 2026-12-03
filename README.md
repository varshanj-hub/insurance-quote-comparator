# Insurance Quote Comparator

AI-assisted comparison of **Property All Risks** insurance quotations for broker staff.

A broker sends a client's risk to several insurers and gets back quotation PDFs, each in a different layout with
different clause names, limits and deductibles. Comparing them by hand takes time for every building of every
client. This system reads the PDFs, extracts every value **with its source page**, checks the arithmetic and
comparability, lines up equivalent clauses, and drafts:

- an **Excel comparison** (✓/✗ with exact limit wording, deductible scenarios, live premium checks, sources), and
- an editable **Word summary** with a draft recommendation against the client's requirements,

for a broker to review, correct and approve. Staff can also **ask questions** about the quotes and get answers
with citations that are checked against the PDF text.

> Demo data is synthetic: 4 buildings, 6 fictional insurers, 14 quotes in 4 layouts plus a decline letter.

## Results (offline demo, `qc eval`)

| Check | Result |
|---|---|
| Planted issues detected (premium error, SI mismatch, USD quote, hidden prompt injection, revision, decline, short validity) | 7 / 7 |
| Values traced to their source line in the PDF | 100% |
| Equivalent-name matching (precision / recall vs gold groups) | 100% / 100% |
| Chat answers correct / citations verified (13 questions incl. refusals) | 100% / 100% |
| Tests | 73 passing (unit, integration, API, end-to-end) |

Extraction accuracy in offline mode reads the answer key, so it is not a real measurement. Run
`LLM_PROVIDER=gemini qc eval` (or the *Evals* GitHub workflow) for real extraction numbers, which are reported
separately for seen layouts and the held-out letter layout.

## Features

- **Extraction** with a LangGraph per-quote branch: parse -> extract -> validate -> corrective retry once.
- **Provenance**: Python (rapidfuzz) finds every value's page, section and exact source text.
- **Validation**: premium arithmetic, sums insured, rate ranges, "to be advised" wording, short validity.
- **Comparability** before ranking: currency, total sum insured, period, valuation basis; revisions supersede
  older versions; declines are shown.
- **Equivalent clause names**: saved library first, LLM suggestions for the rest, **broker confirms**, and
  confirmed matches are reused automatically next time.
- **Broker review pause**: LangGraph `interrupt()`; resumes with the broker's decisions. Checkpoints are stored in
  PostgreSQL when `DATABASE_URL` is PostgreSQL (any API instance can resume) and in a SQLite file for local runs.
- **Deductible scenarios**: what the client actually bears on 100k / 1M / 5M losses.
- **Recommendation** against client requirements (budget, must-have covers, deductible tolerance, financing), with
  a **number checker** that flags any figure not found in the verified data.
- **Cited Q&A**, **verify a cell against the PDF**, **corrections** (logged, re-validated, outputs rebuilt).
- **Governance**: maker-checker approval, critical flags block approval, audit trail, kill switches, commission
  deliberately excluded from AI inputs, DRAFT marking until approved.
- **Guardrails**: hidden PDF text removed before the LLM and flagged, injection patterns, chat scope check,
  wording rules, safe calculator.
- **Operations**: LLM cache and duplicate-file reuse, daily LLM call cap, metrics, audit, client portfolio view.

## Quick start

Requirements: Python 3.11+ and [uv](https://docs.astral.sh/uv/). No API key is needed for the demo.

```bash
uv sync --all-extras      # install
uv run qc demo            # process the 4 demo buildings from the command line
uv run pytest             # run the tests
```

Run the app (two terminals):

```bash
uv run uvicorn quote_comparator.api.main:app --port 8000      # API + docs at http://localhost:8000/docs
cd ui && uv run streamlit run app.py                          # UI at http://localhost:8501
```

Or the full stack with Docker (PostgreSQL, migrations, API, UI):

```bash
cp .env.example .env
docker compose up --build        # UI http://localhost:8501, API http://localhost:8000/docs
```

On a machine with little free memory, build without precompiling bytecode: `UV_COMPILE_BYTECODE=0 docker compose up --build`.

To run the tests against PostgreSQL instead of SQLite, point `TEST_DATABASE_URL` at a disposable database
(every table is dropped after each test):

```bash
TEST_DATABASE_URL=postgresql+psycopg://app:app_dev_password@localhost:5432/quotes_test uv run pytest
```

### Using Gemini

```bash
# in .env
LLM_PROVIDER=gemini
GOOGLE_API_KEY=your-key
EXTRACT_MODEL=<model id from Google AI Studio>
CHAT_MODEL=<model id from Google AI Studio>
```
The free tier has request limits and may use submitted data to improve Google's products: use it with the
synthetic demo quotes only. `MAX_LLM_CALLS_PER_DAY`, the result cache and duplicate-file reuse keep usage low.

## Demo walkthrough (UI)

1. **Upload**: `src/quote_comparator/resources/demo/pdfs/B1_*.pdf` (3 files) with must-have "Terrorism".
2. **Review**: confirm suggested matches (e.g. *Removal of Debris* = *Debris Removal & Demolition Costs*) and
   resolve the critical flag (Oasis Shield's stated premium is AED 60 off).
3. **Results**: download the Excel/Word drafts, verify a cell against the PDF, correct a value.
4. **Ask the quotes**: "What is the flood deductible for Dune Line?" (answer with page citation).
5. **Sign-off**: mark reviewed, then switch the sidebar role to *approver* with a different name and approve.
6. Upload building 4 (`B4_*.pdf`) to see the hidden prompt injection and the USD quote being caught.

## Architecture

```
api / cli / ui   ->   pipeline (LangGraph)   ->   services (business logic)   ->   domain (models + ports)
                                                         ^
                                     adapters (Gemini/offline LLM, SQL, files, checkpointer)
```
Layer rules are enforced in CI with import-linter. Details: [docs/architecture.md](docs/architecture.md).
Decisions: [full context instead of RAG](docs/decisions/001-full-context-not-rag.md),
[LLM reads, code calculates](docs/decisions/002-llm-reads-code-calculates.md),
[offline demo model](docs/decisions/003-offline-demo-model.md).

## API (selection)

| Method | Path | Purpose |
|---|---|---|
| POST | `/submissions` | Upload 2-6 PDFs + requirements (202, processed in background) |
| GET | `/submissions/{id}` | Status, flags, matches, comparison, recommendation |
| POST | `/submissions/{id}/review` | Confirm/reject matches, resolve flags; resumes the pipeline |
| POST | `/submissions/{id}/retry` | Re-process a failed submission (e.g. interrupted by a restart) |
| POST | `/submissions/{id}/corrections` | Correct a value (logged, re-validated) |
| POST | `/submissions/{id}/chat` | Cited Q&A |
| POST | `/submissions/{id}/verify` | Re-check one item against the PDF |
| POST | `/submissions/{id}/mark-reviewed`, `/approve` | Maker-checker sign-off |
| GET | `/submissions/{id}/files/{excel,word}` | Downloads |
| GET | `/clients/{name}/portfolio`, `/ops/summary`, `/audit` | Portfolio, metrics, audit trail |

Identity is taken from `X-User` / `X-Role` headers for the demo; production would sit behind SSO.

## Project layout

```
src/quote_comparator/
  domain/        models.py, ports.py
  services/      ingestion, parsing, extraction, provenance, validation, comparability, matching,
                 comparison, recommendation, chat, portfolio, rendering/{excel,word}
  pipeline/      processing.py (Graph 1), chat.py (Graph 2), deps.py
  adapters/      llm.py, db.py, repositories.py, files.py
  api/           main.py, deps.py, schemas.py, routers/
  resources/     prompts/ (versioned), config/ (clause library seed), demo/ (specs + PDFs)
  application.py, bootstrap.py, guardrails.py, governance.py, observability.py, evals.py, settings.py, cli.py
ui/              Streamlit app, typed API client, pages
tools/synthetic/ spec builder (answer key) + PDF generator + tests
tests/           unit, integration, e2e
evals/datasets/  chat questions, clause-matching gold set
migrations/      Alembic
docs/            architecture, governance (controls + risk register), model card, runbook, ADRs
```

## Development

```bash
make check     # ruff, format, mypy, import-linter, pytest
make eval      # evaluation report
make data      # regenerate synthetic specs + PDFs
```

## Limitations (honest)

- Synthetic quotes and the answer key are written together, so real-world accuracy will be lower; one layout is
  held out to give a fairer number. Real redacted quotes would be the next step.
- Text PDFs only (no OCR); Property All Risks only.
- The offline model is a deterministic stand-in for demos and CI, not a substitute for the LLM.
- Demo identity headers are not authentication.
- Docker images were not built in the authoring environment (registry access was blocked there); the same
  dependency set, migrations and CLI were verified from a clean install.

See [SECURITY.md](SECURITY.md) and [docs/governance.md](docs/governance.md).
