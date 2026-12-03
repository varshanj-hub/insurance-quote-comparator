# Model card - Quote Comparator

| | |
|---|---|
| Purpose | Draft comparisons and recommendations of Property All Risks quotations for broker staff |
| Not for | Automated decisions, direct client advice, scanned PDFs, lines of business other than PAR |
| Models | Gemini Flash (extraction, recommendation), Gemini Flash-Lite (matching, chat); offline deterministic demo model |
| Inputs | Text-based quotation PDFs, client requirements form |
| Outputs | Excel comparison, Word summary (DRAFT until approved), cited answers |
| Risk rating | Medium: decision support with mandatory human review |
| Human oversight | Review interrupt, maker-checker approval, corrections with audit trail |
| Evaluation | `qc eval`: extraction field accuracy (seen vs held-out layout), source location, planted-issue detection, clause-match precision/recall, chat accuracy and citation validity |
| Known limits | Synthetic evaluation data written alongside the answer key (optimistic); offline mode reads the answer key, so extraction must be measured with a real LLM; PDFs only, no OCR; single line of business |
| Owner | System owner (see governance.md) |
