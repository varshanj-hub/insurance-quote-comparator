# Insurance Quote Comparator

AI-assisted comparison of **Property All Risks** insurance quotations for brokers.

Drop in 2-6 quotation PDFs from different insurers. The app extracts every value **with its source page**, checks
the arithmetic and comparability, lines up equivalent clauses, and produces a draft **Excel comparison** and
**Word summary** with a recommendation. You can also **ask questions** about the quotes and get answers with
citations checked against the PDF text.

> Demo data is synthetic: 4 buildings, 7 fictional insurers, 16 quotes.

![Results: AI recommendation, one card per insurer, flag chips, downloads](docs/screenshots/04-results-1366-tall.png)

More screenshots: [docs/screenshots/](docs/screenshots/).

## Quick start

Requirements: Python 3.11+ and [uv](https://docs.astral.sh/uv/). No API key is needed for the demo.

```bash
uv sync
uv run qc dev
```

Open the address it prints (`http://127.0.0.1:8010`). Drop in the demo PDFs from
`src/quote_comparator/resources/demo/pdfs/` (e.g. the `B1_*.pdf` files) and press **Compare quotes**.
Ctrl+C stops the app. The API docs are at `/docs`.

If port 8010 is busy, `qc dev` uses the next free port and says so. Use `127.0.0.1`, not `localhost`: on Windows,
`localhost` can reach a different program.

### Using Gemini

```bash
# in .env
LLM_PROVIDER=gemini
GOOGLE_API_KEY=your-key
```

Use the free tier with the synthetic demo quotes only. `MAX_LLM_CALLS_PER_DAY` caps usage.

### Docker (PostgreSQL)

```bash
cp .env.example .env
docker compose up --build        # http://localhost:8000
```

## How it works

```
web page --HTTP--> api / cli  ->  pipeline (LangGraph)  ->  services  ->  domain
                                                 ^
                             adapters (Gemini/offline LLM, SQL, files)
```

- **Pipeline:** parse -> extract (LLM) -> validate -> one corrective retry per quote, then comparability checks and
  clause matching. Python, not the LLM, locates sources and does all calculations.
- **Review and sign-off:** the page confirms suggested clause matches automatically and leaves flags open on the
  results. Resolving flags, marking reviewed and approving (maker-checker; critical flags block approval) are done
  through the API.
- **Guardrails:** hidden PDF text removed and flagged, prompt-injection checks, chat scope check, a number checker
  on the recommendation, audit trail, DRAFT marking until approved.

Details: [docs/architecture.md](docs/architecture.md), [docs/governance.md](docs/governance.md),
[SECURITY.md](SECURITY.md).

## Results

With Gemini (`gemini-3.5-flash-lite`, 821 fields in 16 synthetic quotes): **99.8%** extraction accuracy and
**98.2%** of values located in the PDF; 7/7 planted issues detected. On a two-column layout never used for prompt
writing, accuracy is 98.2% and source location 87.2%. The data is synthetic, so real quotes will score lower.

## Development

```bash
make check     # ruff, format, mypy, import-linter, pytest
make eval      # evaluation report
make data      # regenerate synthetic specs + PDFs
```

## Known limitations

- Synthetic data only; text PDFs only (no OCR); Property All Risks only.
- The demo identity (`X-User` / `X-Role` headers) is not authentication; the page always acts as `demo.broker`.
- The page confirms every suggested clause match without review, and confirmed matches are reused later.
- Run one API process (in-process lock and startup recovery).

Full lists with next steps: the verification reports (`REPORT*.md`).
