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

Everything happens on **one web page**: drop in the PDFs, watch the progress, read the comparison, download the
Excel and Word files, and ask questions underneath.

> Demo data is synthetic: 4 buildings, 7 fictional insurers, 16 quotes in 5 layouts plus a decline letter.

## Results

### Extraction accuracy with Gemini (`LLM_PROVIDER=gemini qc eval`, `gemini-3.5-flash-lite`)

Every extracted field is compared with the answer key (821 fields in 16 quotes). Run on 4 December 2026.

| Layout group | Fields | Accuracy | Values located in the PDF |
|---|---|---|---|
| **Overall** | 821 | **99.8%** | 98.2% |
| Seen layouts (classic, tabular, parts, decline) | 603 | 100% | 100% |
| Held-out `letter` layout (prose letter) | 104 | 100% | 100% |
| New held-out `columns` layout (two columns, tables split across pages, footnotes) | 114 | **98.2%** | **87.2%** |

How the numbers got here:

- **Prompt v1 → v2: 82.2% → 99.3%** (on the original 707 fields). Prompt v1 told the model to write "Included" for
  any clause printed by name only, so 121 exclusions were recorded as "Included". Prompt v2 says exclusions are
  "Excluded".
- **99.3% → 100% on the original quotes** came from fixing the answer key, not the model: a premium for cover that
  is not offered is now null (it was 0), and a declined quote has no currency. Gemini already returned these.
- **The `columns` layout was added after prompt v2 and never used to change a prompt.** Its two misses are cells
  that wrapped onto a second line in a narrow column ("Terrorism & Sabotage Cover" read as "Terrorism & Sabotage";
  "Errors & Omissions Clause" as "Errors & Omissions"). Values given only in footnotes (validity, currency) were
  read correctly. Source location is weaker on this layout (87.2%) because the PDF text extractor interleaves the
  two columns (see *Known limitations*).

Caveats:

- **The data is synthetic.** The quotes and their answer key were written together; real quotes will score lower.
- **The `letter` layout is no longer strictly unseen.** It was held out from prompt writing, but prompt v2 was
  written after seeing results that included it. `columns` is the strictly unseen layout, and it has only 2 quotes.
- Gemini 3 ignores `temperature`, so an uncached rerun can differ slightly; the result cache makes reruns repeatable.

### Rest of the evaluation (same Gemini run; offline in brackets)

| Check | Gemini | Offline demo model |
|---|---|---|
| Planted issues detected (premium error, SI mismatch, USD quote, hidden prompt injection, revision, decline, short validity) | 7 / 7 | 7 / 7 |
| Equivalent-name matching (precision / recall vs gold groups) | 92.3% / 92.3% | 100% / 100% |
| Chat answers correct / citations verified (13 questions incl. refusals) | 92.3% / 100% | 100% / 100% |
| Tests | 135 on SQLite (+3 PostgreSQL-only); last PostgreSQL run 119, before the web page (REPORT-3) | |

Matching precision is lower mainly because of the two shortened clause names above, which Gemini matched to their
equivalents but which are not in the gold set. The chat miss ("Which insurers cover terrorism?") named the three
insurers that cover terrorism but did not say Dune Line does not; the eval needs both.

In offline mode extraction reads the answer key, so its 100% only shows the wiring works.

## Screenshots

Taken in headless Chrome against `qc dev` with the offline model (the four `B1_*.pdf` demo quotes).

| Upload | Progress |
|---|---|
| ![Upload card with drop zone, client and building](docs/screenshots/01-upload-1366x768.png) | ![Step indicator while the quotes are read](docs/screenshots/03-progress-1366x768.png) |

![Results: AI recommendation, one card per insurer, flag chips, downloads](docs/screenshots/04-results-1366-tall.png)

| Ask the quotes | Phone |
|---|---|
| ![Chat answer with citation chips, one expanded to the quoted text](docs/screenshots/05-ask-the-quotes-1366x768.png) | ![Results on a 390 px wide screen](docs/screenshots/06-results-mobile.png) |

More in [docs/screenshots/](docs/screenshots/) (selected files and requirements; upload on a phone).

## Features

- **One-page web app** served by the API at `/`: upload (drag and drop, 2-6 PDFs, optional client requirements),
  live progress, one card per insurer (AI recommendation and cheapest marked, flags as chips), downloads, and cited
  Q&A. Plain HTML/CSS/JavaScript inside the package: no build step, no CDN, works offline.
- **Extraction** with a LangGraph per-quote branch: parse -> extract -> validate -> corrective retry once.
- **Provenance**: Python (rapidfuzz) finds every value's page, section and exact source text.
- **Validation**: premium arithmetic, sums insured, rate ranges, "to be advised" wording, short validity.
- **Comparability** before ranking: currency, total sum insured, period, valuation basis; revisions supersede
  older versions; declines are shown.
- **Equivalent clause names**: saved library first, LLM suggestions for the rest, then a confirmation, and
  confirmed matches are reused automatically next time. The web page confirms every suggestion itself; through
  the API (`/review`) a broker can confirm or reject each one.
- **Review pause**: LangGraph `interrupt()`; resumes with the review decisions. Checkpoints are stored in
  PostgreSQL when `DATABASE_URL` is PostgreSQL (any API instance can resume) and in a SQLite file for local runs.
- **Deductible scenarios**: what the client actually bears on 100k / 1M / 5M losses.
- **Recommendation** against client requirements (budget, must-have covers, deductible tolerance, financing), with
  a **number checker** that flags any figure not found in the verified data.
- **Cited Q&A** on the page; **verify a cell against the PDF** and **corrections** (logged, re-validated, outputs
  rebuilt) through the API.
- **Governance**: maker-checker approval, critical flags block approval, audit trail, kill switches, commission
  deliberately excluded from AI inputs, DRAFT marking until approved.
- **Guardrails**: hidden PDF text removed before the LLM and flagged, injection patterns, chat scope check,
  wording rules, safe calculator.
- **Operations**: LLM cache and duplicate-file reuse, daily LLM call cap, metrics, audit, client portfolio (API).

## Quick start

Requirements: Python 3.11+ and [uv](https://docs.astral.sh/uv/). No API key is needed for the demo.

```bash
uv sync                   # install (add --extra postgres to use PostgreSQL)
uv run qc dev             # start the app
```

`qc dev` prints one address; open it in a browser:

```
  Open http://127.0.0.1:8010
```

Drop in the demo quotes from `src/quote_comparator/resources/demo/pdfs/` (for example the three or four
`B1_*.pdf`) and press **Compare quotes**. Ctrl+C stops the app. The interactive API is at `/docs`, its health
check at `/health`.

Other commands: `uv run qc demo` processes the 4 demo buildings from the command line, `uv run pytest` runs the
tests, and `uv run qc serve` runs the server in the foreground (it stops with a message if the port is busy
instead of moving to the next one).

### Troubleshooting

- **"Port 8010 (api) is already in use; using port 8011 instead."** Another program has the port. Open the
  address `qc dev` prints, or set `API_PORT` in `.env` to a free port. On Windows, `netstat -ano | findstr :8010`
  shows the process ID that holds the port.
- **Use `127.0.0.1`, not `localhost`.** On Windows, `localhost` can resolve to IPv6 `::1` or be forwarded to a
  WSL service listening on the same port (for example another project on port 8000), so a `localhost` URL can
  reach a different program. `qc dev` binds to `127.0.0.1` only and prints that exact address.
- **The page says "Cannot reach the server".** The app stopped (or the page was opened from another address).
  Start it again with `uv run qc dev` and open the address it prints.
- **Is the app up?** `curl http://127.0.0.1:8010/health` (PowerShell: `Invoke-RestMethod http://127.0.0.1:8010/health`)
  should return `{"status":"ok", ...}`.

Or the full stack with Docker (PostgreSQL, migrations, app):

```bash
cp .env.example .env
docker compose up --build        # app http://localhost:8000, API docs http://localhost:8000/docs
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
EXTRACT_MODEL=gemini-3.5-flash-lite   # the default (accuracy: see Results)
CHAT_MODEL=gemini-3.5-flash-lite
```
Model IDs change over time (`gemini-2.5-*` returns 404 for new keys); copy current IDs from Google AI Studio.
The free tier has request limits and may use submitted data to improve Google's products: use it with the
synthetic demo quotes only. `MAX_LLM_CALLS_PER_DAY`, the result cache and duplicate-file reuse keep usage low.

## Demo walkthrough

1. **Upload**: drop `src/quote_comparator/resources/demo/pdfs/B1_*.pdf` (4 files) on the page; under *Client
   requirements* choose the must-have "Terrorism". Press **Compare quotes**.
2. **Progress**: Uploading -> Reading PDFs -> Extracting -> Checking -> Building report. When the pipeline pauses
   for review, the page confirms every suggested clause match (e.g. *Removal of Debris* = *Debris Removal &
   Demolition Costs*) and resolves no flags, so open flags stay visible on the results.
3. **Results**: one card per insurer; the AI recommendation and the cheapest quote are marked. Oasis Shield shows a
   red flag chip: its stated premium is AED 60 off the recalculated one. Download the Excel and Word drafts.
4. **Ask the quotes**: "What is the flood deductible for Dune Line?" (answer with a page citation; open the chip to
   see the quoted text and whether it was found in the PDF).
5. **Sign-off** (API, not the page): resolve critical flags, mark reviewed, then approve as a different person with
   the approver role (`/docs`, or `uv run python tools/page_flow.py <url>`, which does this as `ali` and `sara`).
6. Upload building 4 (`B4_*.pdf`) to see the hidden prompt injection and the USD quote being caught.

The page sends a fixed demo identity (`demo.broker`, role reviewer). Reload keeps the comparison: its id is in the
address (`/#s=<id>`).

## Architecture

```
web page --HTTP--> api / cli   ->   pipeline (LangGraph)   ->   services (business logic)   ->   domain (models + ports)
                                                                    ^
                                                adapters (Gemini/offline LLM, SQL, files, checkpointer)
```
The web page is three static files served by the API (`/` and `/static`); it holds no business logic and uses only
the public endpoints below.
Layer rules are enforced in CI with import-linter. Details: [docs/architecture.md](docs/architecture.md).
Decisions: [full context instead of RAG](docs/decisions/001-full-context-not-rag.md),
[LLM reads, code calculates](docs/decisions/002-llm-reads-code-calculates.md),
[offline demo model](docs/decisions/003-offline-demo-model.md).

## API (selection)

| Method | Path | Purpose |
|---|---|---|
| GET | `/` | The web page (assets under `/static`) |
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

Identity is taken from `X-User` / `X-Role` headers for the demo (the page sends `demo.broker` / `reviewer`);
production would sit behind SSO.

## Project layout

```
src/quote_comparator/
  domain/        models.py, ports.py
  services/      ingestion, parsing, extraction, provenance, validation, comparability, matching,
                 comparison, recommendation, chat, portfolio, rendering/{excel,word}
  pipeline/      processing.py (Graph 1), chat.py (Graph 2), deps.py
  adapters/      llm.py, db.py, repositories.py, files.py
  api/           main.py, deps.py, schemas.py, routers/
  web/           index.html, static/app.css, static/app.js (the page; no build step)
  resources/     prompts/ (versioned), config/ (clause library seed), demo/ (specs + PDFs)
  application.py, bootstrap.py, guardrails.py, governance.py, observability.py, evals.py, settings.py, cli.py
tools/synthetic/ spec builder (answer key) + PDF generator + tests
tools/page_flow.py  the page's API calls in Python (e2e test, and a live check against a running server)
tests/           unit, integration, e2e
evals/datasets/  chat questions, clause-matching gold set
migrations/      Alembic
docs/            architecture, governance (controls + risk register), model card, runbook, ADRs
```

## Development

```bash
make dev       # uv run qc dev
make check     # ruff, format, mypy, import-linter, pytest
make eval      # evaluation report
make data      # regenerate synthetic specs + PDFs
```

## Known limitations and path to scale

What the system does **not** do yet, from the open findings of the verification reports (REPORT.md to
REPORT-3.md section 7, REPORT-5.md section 6), with the suggested next step.

**Data and accuracy**

- **Synthetic data only.** The quotes and their answer key are written together, so real-world accuracy will be
  lower. Next: evaluate on real, redacted quotation PDFs before any production use.
- **Two-column PDFs.** pdfplumber reads a two-column page line by line across both columns, so text from the two
  columns is interleaved. Source location then misses a few values per two-column quote (see the results table).
  Next: column-aware text extraction (cluster words by x position before building lines).
- **Text PDFs only** (no OCR) and Property All Risks only.
- **Gemini 3 ignores `temperature`**, so uncached results vary between runs (e.g. clause-matching recall moved
  from 100% to 91.7% with no prompt change). Next: rely on the cache for repeatability, and run the eval several
  times before accepting a prompt change.
- **No automatic model fallback.** `gemini-3.5-flash` returned 503 "high demand" throughout testing; both models
  now default to `gemini-3.5-flash-lite`, and calls retry with backoff, but a busy day can still fail a quote.
  Next: fall back to the other model after repeated 503s.

**Web page**

- **The page confirms every suggested clause match without anyone looking at it**, and confirmed matches are
  saved to the shared clause library and reused for later submissions, so a wrong suggestion would be reused
  silently (the confirmation is audited). Next: auto-confirm only matches above a confidence threshold and leave
  the rest for a broker, or keep the page's confirmations out of the shared library.
- **Everyone using the page is the same demo user** (`demo.broker`) in the audit trail. Next: SSO (see below).
- Sign-off, corrections, "verify a cell", the client portfolio and the ops summary are API-only (`/docs`).
- Tested in Chromium only (headless Chrome 158); not yet in Firefox or Safari, or with a screen reader.

**Running more than one API process**

- **Startup recovery assumes one API process.** At startup the API marks every submission still "processing" as
  failed (retryable). With several workers or containers, or a `qc` run on the same database, a restarting worker
  would mark another process's live work as failed. Next: move processing to a job queue with heartbeats, or
  record the owning process and recover only its own work.
- **The per-submission lock is in-process.** It prevents lost updates inside one API process only. Next: a version
  column (optimistic locking) or `SELECT ... FOR UPDATE` on PostgreSQL. Run one API worker until then (as the
  Compose files do).
- The review **checkpoints are already shared**: with PostgreSQL they are stored in the database, so any API
  instance can resume a paused review.

**Security and operations**

- **Demo identity headers are not authentication** (`X-User` / `X-Role`). Next: SSO/OIDC in front of the API, with
  user and role taken from verified tokens.
- **No API rate limiting.** One user's chat questions can use up everyone's daily LLM cap. Next: per-user limits.
- **Prompt-injection detection is an English regex list.** Hidden text removal, data fencing, deterministic
  checks, the number checker and broker review still apply. Next: adversarial PDFs in the Gemini eval set, with a
  tracked detection rate.
- Chat citations are matched to insurers by substring (next: exact labels); the per-submission lock table grows
  for the life of the process (negligible at this scale).
- The offline model is a deterministic stand-in for demos and CI, not a substitute for the LLM.

See [SECURITY.md](SECURITY.md) and [docs/governance.md](docs/governance.md).
