# Changelog

## Unreleased
- Live demo for Streamlit Community Cloud: `streamlit_app.py` at the repository root is one page that calls the
  application layer in-process (no API server): sample quotes processed with the offline model (never Gemini),
  upload of 2-6 PDFs with optional client requirements, progress steps, insurer cards, Excel/Word downloads and
  cited Q&A. Suggested clause matches are confirmed automatically; no identity, approval, portfolio or ops views.
  Limits: 3 Gemini comparisons and 20 questions per session, 60 model calls per day by default. Settings come from
  `st.secrets` (then the environment and `.env`) and are never shown; error text hides the API key. Data goes to
  a temporary folder unless `DATA_DIR` is set. Streamlit is a regular dependency again, because Community Cloud
  installs from `uv.lock`. Deployment steps are in `DEPLOY-STREAMLIT.md`.
- Web UI: the multi-page Streamlit UI is replaced by one page served by the API at `/` (assets under `/static`):
  drag-and-drop upload with optional client requirements, a step indicator driven by the submission status,
  insurer cards (AI recommendation and cheapest marked, open flags as chips), Excel/Word downloads and cited Q&A.
  At `needs_review` the page confirms every suggested clause match and resolves no flags; sign-off stays in the
  API. Plain HTML/CSS/JS in the package, strict Content-Security-Policy, no CDN. Streamlit and pandas (and with
  them numpy) are no longer dependencies; the `ui` extra, the UI settings (`UI_PORT`, `API_URL`) and the
  Compose `ui` service are gone, and Caddy proxies to the API. `qc dev` starts one server and prints one URL.
- Second held-out layout `columns` (two-column pages, tables split across columns and pages, validity and
  currency given only in footnotes) for a new fictional insurer, Saffron Coast, quoting Buildings 1 and 3
  (16 quotes in total). `qc eval` marks it held out and reports accuracy and source location per layout, plus
  every held-out miss. Known limitation: source location finds 5-6 values per two-column PDF less than the
  other layouts (strict xfail test).
- Checkpointer: with a PostgreSQL `DATABASE_URL` the review checkpoints are stored in PostgreSQL
  (`langgraph-checkpoint-postgres`, in the `postgres` extra) instead of a SQLite file in `DATA_DIR`; local runs
  keep SQLite. Alembic ignores LangGraph's checkpoint tables.
- Chat eval: questions may list accepted alternative phrasings (`expect_any_of`); an answer is correct if it
  contains every string of `expect` or of one alternative set. No existing expectation was removed or relaxed.
- Answer key: a premium for cover that is not offered is null (not 0), and a declined quote has no currency
  (null). Extraction treats a blank currency as not stated; validation, comparison, the portfolio and the
  Excel/Word outputs show null as "-" and never as 0 or "None". The PDFs are unchanged (same rendered text).
- `tools/synthetic/build_specs.py` writes LF line endings on Windows too.
- Resilience: a quote whose PDF cannot be processed gets a critical QUOTE_FAILED flag and the other quotes
  continue; submissions left 'processing' by a restart are marked failed at startup; failed submissions can be
  retried (`POST /submissions/{id}/retry`, Review page button, `qc retry`).
- `qc eval` reuses the persistent LLM cache (`LLM_CACHE_DIR`) and counts calls against the shared daily cap.
- Default Gemini model is `gemini-3.5-flash-lite` for both extraction and chat (2.5 returns 404 for new keys;
  `gemini-3.5-flash` was overloaded throughout testing). The uv image in `docker/Dockerfile` is pinned (0.13.12).
- Docker: the image is built once (not three times in parallel) and uv install parallelism is capped;
  `UV_COMPILE_BYTECODE=0` skips bytecode precompilation on low-memory machines.
- Tests: `TEST_DATABASE_URL` runs the container-based tests against PostgreSQL (all 91 pass on PostgreSQL 16).
- Windows: `qc eval` no longer fails deleting its temporary SQLite files (connections are now closed); CLI output
  is UTF-8 when piped or redirected; `qc reset` reports locked files instead of claiming success; LF line endings
  enforced (`.gitattributes`, ruff `line-ending = "lf"`).
- Concurrency: mutating use cases are serialized per submission (no lost updates, no double resume); SQLite uses
  WAL + a 30 s busy timeout; the daily LLM call cap is enforced atomically in the database; LLM cache writes are
  atomic and corrupt entries are ignored.
- Security: uploads stored under unique, safe names (same-name uploads no longer overwrite each other); file-store
  containment check compares paths, not string prefixes; upload reads are bounded by MAX_FILE_MB; MAX_PAGES is
  now enforced; quote text can no longer become a live Excel formula; prompt delimiter tags in PDF text, file
  names and notes are neutralised and flagged as injection.
- Audit times are returned in UTC on SQLite as well as PostgreSQL.

## 0.1.0 - 2026-12-03
- First complete version: PDF parsing, LLM extraction (Gemini) with an offline demo model, source location,
  validation, comparability checks, equivalent-name matching with a learning clause library, broker review
  interrupt, Excel comparison and Word summary, cited Q&A, corrections, maker-checker approval, client
  portfolio view, audit trail, metrics, FastAPI, Streamlit UI, CLI, Docker, CI, evaluations.
