# Insurance Quote Comparator

AI-assisted comparison of **Property All Risks** insurance quotations, built for insurance brokers.

A broker sends a client's risk to several insurers and receives quotation PDFs, each in its own layout, with
different clause names, limits and deductibles. Comparing them by hand is slow and error-prone. Quote Comparator
reads the PDFs, extracts every figure **with the page it came from**, checks the arithmetic and comparability of
the quotes, lines up equivalent clauses across insurers, and drafts:

- an **Excel comparison**: covers with their exact limit wording, deductible scenarios, recalculated premiums and
  a source for every value;
- an editable **Word summary** with a recommendation against the client's requirements.

Brokers can also **ask questions** about the quotes and get answers with citations, each checked against the PDF
text. All output is marked **DRAFT** until a reviewer and a separate approver sign it off.

> The bundled demo data is synthetic: 4 buildings, 7 fictional insurers and 16 quotes in several layouts, including a
> decline letter.

![Comparison results: AI recommendation, one card per insurer, flag chips and downloads](docs/screenshots/04-results-1366-tall.png)

| Upload | Ask the quotes | Phone |
|---|---|---|
| ![Upload](docs/screenshots/01-upload-1366x768.png) | ![Questions with cited answers](docs/screenshots/05-ask-the-quotes-1366x768.png) | ![Results on a phone](docs/screenshots/06-results-mobile.png) |

## Live demo

**Live demo: link coming soon.** <!-- after deploying, replace with [Open the live demo](https://<your-subdomain>.streamlit.app) -->

A one-page public demo built with Streamlit (`streamlit_app.py`). Click **Try with sample quotes** to compare four
synthetic quotes with the built-in offline model, or upload 2-6 synthetic quotation PDFs. Uploads and results are
temporary and reset when the app restarts; never upload real client documents. To deploy your own copy, see
[DEPLOY-STREAMLIT.md](DEPLOY-STREAMLIT.md). To run it locally: `uv run streamlit run streamlit_app.py`.

## Features

- **One-page web app**: drag-and-drop upload of 2-6 PDFs with optional client requirements, live progress, one
  card per insurer (AI recommendation and cheapest quote marked, open issues as flags), Excel and Word downloads,
  and cited Q&A. Plain HTML, CSS and JavaScript served by the API: no build step and no external resources.
- **Extraction with provenance**: one LLM call per quote into a typed schema; Python then locates every value's
  page, section and exact source text.
- **Validation**: premium arithmetic, sums insured, rate ranges, "to be advised" wording and short validity,
  with one corrective retry of the extraction when checks fail.
- **Comparability before ranking**: currency, total sum insured, policy period and valuation basis; revised quotes
  supersede older versions; declines are shown, not dropped.
- **Equivalent clause names**: a clause library first, LLM suggestions for the rest; confirmed matches are reused
  automatically for later submissions.
- **Deductible scenarios**: what the client actually bears on losses of 100k, 1M and 5M.
- **Recommendation** against the client's budget, must-have covers, deductible tolerance and financing, with a
  number checker that flags any figure not found in the verified data.
- **Governance**: maker-checker approval, critical flags block approval, corrections are logged and re-validated,
  full audit trail, kill switches, and commission deliberately excluded from AI inputs.
- **Guardrails**: hidden PDF text is removed and flagged, prompt-injection checks, a chat scope check, and a safe
  calculator; the LLM reads, code calculates.

## Getting started

### Requirements

- Python 3.11 or later
- [uv](https://docs.astral.sh/uv/)

No API key is needed: by default the app runs with a deterministic offline model built for the demo data.

### Run

```bash
uv sync
uv run qc dev
```

`qc dev` starts the server on `127.0.0.1` and prints the address to open:

```
  Open http://127.0.0.1:8010
```

Upload the demo quotes from `src/quote_comparator/resources/demo/pdfs/` (for example the four `B1_*.pdf` files),
optionally set client requirements, and press **Compare quotes**. Press Ctrl+C to stop the server.

The interactive API documentation is at `/docs` and the health check at `/health`.

**Notes**

- If port 8010 is in use, `qc dev` picks the next free port and prints it. Set `API_PORT` in `.env` to change
  the default.
- Use `127.0.0.1` rather than `localhost`. On Windows, `localhost` can resolve to IPv6 or to a WSL service on
  the same port, and so reach a different program.
- To process all demo buildings from the command line: `uv run qc demo`.

### Configuration

Settings are read from environment variables or a `.env` file (copy `.env.example`).

| Variable | Default | Purpose |
|---|---|---|
| `LLM_PROVIDER` | `offline` | `offline` (demo model) or `gemini` |
| `GOOGLE_API_KEY` | | Required for `gemini` |
| `EXTRACT_MODEL`, `CHAT_MODEL` | `gemini-3.5-flash-lite` | Gemini model IDs |
| `MAX_LLM_CALLS_PER_DAY` | `200` | Daily cap on LLM calls |
| `LLM_CACHE_ENABLED` | `true` | Reuse results for identical requests |
| `DATA_DIR` | `data` | Uploaded files, outputs, cache and the SQLite database |
| `DATABASE_URL` | SQLite in `DATA_DIR` | PostgreSQL URL for shared deployments |
| `PIPELINE_ENABLED`, `AI_RECOMMENDATION_ENABLED` | `true` | Kill switches |
| `API_PORT` | `8010` | Port used by `qc dev` and `qc serve` |
| `LOG_LEVEL` | `INFO` | API log level (`qc dev` uses `WARNING` unless set) |

Uploads are limited to 2-6 PDFs of at most 10 MB and 40 pages each.

### Using Gemini

```bash
# .env
LLM_PROVIDER=gemini
GOOGLE_API_KEY=your-key
```

Model IDs change over time; copy current ones from Google AI Studio. The free tier has request limits and may use
submitted data to improve Google's products, so use it with the synthetic demo quotes only.

### Docker

The full stack runs with PostgreSQL, database migrations and the app:

```bash
cp .env.example .env
docker compose up --build        # http://localhost:8000
```

For a production-style deployment, Caddy adds HTTPS and basic authentication in front of the app, which is then
reachable only through Caddy:

```bash
DOMAIN=quotes.example.com DEMO_PASSWORD_HASH='<hash>' \
  docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
```

Create the password hash with `docker run --rm caddy caddy hash-password --plaintext 'your-password'`.

## How it works

```
web page --HTTP--> api / cli  ->  pipeline (LangGraph)  ->  services (business logic)  ->  domain (models + ports)
                                                ^
                            adapters (Gemini / offline LLM, SQL, file store, checkpointer)
```

1. **Per quote**, in parallel: parse the PDF -> extract with the LLM -> validate -> retry the extraction once
   with the validation feedback if needed.
2. **Consolidate**: apply revisions and check comparability across the quotes.
3. **Match clauses**: clause library, exact names, then LLM suggestions for the remainder.
4. **Review pause**: if matches or critical flags need a decision, the pipeline pauses (LangGraph `interrupt()`)
   and resumes from its checkpoint. The web page confirms the suggested matches automatically; through the API a
   reviewer can confirm or reject each one and resolve flags.
5. **Finalize**: comparison matrix, deductible scenarios, recommendation and number check, then Excel and Word.

Questions are answered from the full text of the quotes plus the verified figures, and every citation is checked
against the PDF text before it is shown.

Layer rules are enforced in CI with import-linter. More detail: [docs/architecture.md](docs/architecture.md),
[docs/governance.md](docs/governance.md) and the design decisions in [docs/decisions/](docs/decisions/).

### Review and sign-off

The web page produces a **draft** and leaves every open flag visible. Sign-off uses the API:

1. A reviewer resolves critical flags (`POST /submissions/{id}/flags/{flag_id}/resolve`).
2. The reviewer marks the submission reviewed (`POST /submissions/{id}/mark-reviewed`).
3. A **different** person with the approver role approves it (`POST /submissions/{id}/approve`).

Outputs lose the DRAFT marking once approved. Identity is taken from the `X-User` and `X-Role` headers; the web
page acts as `demo.broker` with the reviewer role.

## API

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/` | Web app (assets under `/static`) |
| `POST` | `/submissions` | Upload 2-6 PDFs and client requirements; processed in the background |
| `GET` | `/submissions/{id}` | Status, flags, clause matches, comparison and recommendation |
| `POST` | `/submissions/{id}/review` | Confirm or reject clause matches, resolve flags; resumes processing |
| `POST` | `/submissions/{id}/retry` | Process a failed submission again |
| `POST` | `/submissions/{id}/chat` | Ask a question; answer with checked citations |
| `POST` | `/submissions/{id}/verify` | Re-check one value against the PDF |
| `POST` | `/submissions/{id}/corrections` | Correct a value (logged and re-validated) |
| `POST` | `/submissions/{id}/mark-reviewed`, `/approve` | Maker-checker sign-off |
| `GET` | `/submissions/{id}/files/{excel,word}` | Download the outputs |
| `GET` | `/clients/{name}/portfolio`, `/ops/summary`, `/audit` | Client portfolio, metrics, audit trail |

The complete, interactive reference is at `/docs`.

## Evaluation

Extraction with Gemini (`gemini-3.5-flash-lite`), compared field by field with the answer key of the 16 demo
quotes:

| Layout group | Fields | Accuracy | Values located in the PDF |
|---|---|---|---|
| **Overall** | 821 | **99.8%** | 98.2% |
| Layouts used while writing the prompts | 603 | 100% | 100% |
| Held-out prose-letter layout | 104 | 100% | 100% |
| Held-out two-column layout (never used for prompts) | 114 | 98.2% | 87.2% |

| Check | Gemini | Offline model |
|---|---|---|
| Planted issues detected (premium error, sum insured mismatch, USD quote, hidden prompt injection, revision, decline, short validity) | 7 / 7 | 7 / 7 |
| Equivalent clause names (precision / recall) | 92.3% / 92.3% | 100% / 100% |
| Chat answers correct / citations verified (13 questions, including refusals) | 92.3% / 100% | 100% / 100% |

The quotes and their answer key were written together, so accuracy on real quotations will be lower. The offline
model reads the answer key, so its scores only show that the system is wired correctly. Run the evaluation with
`uv run qc eval`.

## Project structure

```
src/quote_comparator/
  domain/        models and ports
  services/      parsing, extraction, provenance, validation, comparability, matching, comparison,
                 recommendation, chat, portfolio, Excel and Word rendering
  pipeline/      LangGraph graphs: processing and Q&A
  adapters/      LLM, database, repositories, file store
  api/           FastAPI app and routers
  web/           the web app (index.html, static/app.css, static/app.js)
  resources/     versioned prompts, clause library seed, demo specs and PDFs
streamlit_app.py the public demo for Streamlit Community Cloud (config in .streamlit/)
tools/           synthetic data generator; page_flow.py (the web app's API calls, used in tests)
tests/           unit, integration and end-to-end tests
evals/           evaluation datasets
migrations/      Alembic database migrations
docs/            architecture, governance, model card, runbook, design decisions, screenshots
```

## Development

```bash
uv sync --all-extras   # include the PostgreSQL drivers
make check             # ruff, format check, mypy, import-linter and the tests
make eval              # evaluation report
make data              # regenerate the synthetic specs and PDFs
```

The tests run offline on SQLite. To run them against PostgreSQL, point `TEST_DATABASE_URL` at a disposable
database (all tables are dropped after each test):

```bash
TEST_DATABASE_URL=postgresql+psycopg://app:password@localhost:5432/quotes_test uv run pytest
```

## Limitations

- **Synthetic data only so far.** Evaluate on real, redacted quotations before any production use.
- **Text PDFs only** (no OCR), and Property All Risks only.
- **Two-column PDFs**: text from the two columns is interleaved, so a few source locations are missed.
- **Identity headers are not authentication.** Production use needs SSO in front of the app, with roles taken
  from verified tokens.
- **The web page confirms every suggested clause match without review**, and confirmed matches are reused for
  later submissions. A confidence threshold or a separate review step is advisable for real use.
- **One API process**: the per-submission lock and the startup recovery assume a single process.
- **No per-user rate limiting**: one user's questions can use up the daily LLM cap.

See [SECURITY.md](SECURITY.md) for security notes.

## License

MIT. See [LICENSE](LICENSE).
