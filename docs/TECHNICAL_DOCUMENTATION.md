# Technical documentation

Financial Research Workspace: a multi-agent system that ingests annual reports, extracts figures, flags risks, answers questions and writes a PDF report, where **every number points to a line on a page of the source document**.

## 1. Design principles

1. **Grounded or silent.** An answer is built from stored figures and retrieved text, each with its page and verbatim line. If the documents do not support something, the system says so.
2. **Numbers come from code, not models.** Extraction, ratios, ranking and comparison are deterministic Python. A language model (optional) may only reword findings, and its text is accepted only if it passes the checks in section 6.
3. **Every claim is checkable.** Citations (`[S1]`) resolve to a document, page and line, and the checks that enforce this are themselves tested and can fail.
4. **Works on a locked-down laptop.** Flask, pypdf and SQLite run offline. reportlab (PDF) and a Gemini key (AI wording, semantic search) are optional.

## 2. Architecture

```
 upload ──> Document Agent ──> Extraction Agent ──> Red Flag Agent        (Orchestrator, sequential, retried, logged)
              parse, chunk,       statements, ratios,   rules + auditor
              index (BM25)        trends (with source)  text scan
                                          │                  │
                                  facts.py (shared read layer: figures + ratios + flags + trends)
                          ┌───────────────┼──────────────────┐
                  Research Agent   Comparison Agent     Report Agent ──> HTML / Markdown / PDF
                  (guard, retrieve,  (scorecard,        (6 sections, every sentence
                   synthesise,        momentum, peers)   and table row cited)
                   verify)
```

| Layer | Files |
|---|---|
| Agents | `app/agents/` document, extraction, redflag, research, comparison, report |
| Orchestration | `app/orchestrator.py`, `app/graph.py` (small LangGraph-style runner) |
| Shared services | `app/services/` facts, statements, ratios, redflag_rules, textflags, bm25, store, guard, nlq, sourcebook, report_render, report_pdf, e2e, audit, evaluation |
| Prompts | `app/prompts.py` (all model instructions, versioned) |
| API and UI | `app/server.py` (Flask), `frontend/src` (React, bundled to `static/app.js`) |
| Storage | SQLite (`app/db.py`) |

## 3. The agents

**Document Agent.** Validates the PDF (size, encryption, readable text), parses it page by page with pypdf in layout mode (wide gaps become ` | ` columns), chunks it (about 250 words, 40 overlap, never across a page), indexes it with BM25, and embeds every chunk into the vector index (section 7). Scanned PDFs are rejected (no OCR).

**Extraction Agent.** Finds the profit and loss, balance sheet and cash flow pages, prefers consolidated over standalone, and reads each row. Header-aware column selection handles layouts with a US-dollar translation column, quarter plus full-year columns and three-year statements in either order; a bare "Borrowings" row is resolved by its section heading. Each figure stores unit, basis, page, verbatim row and a confidence; ambiguous rows are marked low and never used. Ratios (margins, ROE, ROA, current ratio, debt to equity, interest coverage, free cash flow, CAGR and balance-sheet structure ratios) are computed in Python with their formula and inputs.

**Red Flag Agent.** Twenty-plus threshold rules on ratios and trends, plus a scan of the auditor's report and notes for qualified or adverse opinions, going-concern doubt, emphasis of matter, restatements and regulatory actions. Standard auditor boilerplate is ignored. Each flag has a severity, page and quote.

**Research Agent.** `plan -> retrieve -> compare -> synthesize -> verify`. It splits multi-part questions, runs the question guard (section 6), reads stored figures first and document text second, hands comparison questions to the Comparison Agent, and verifies the answer.

**Comparison Agent.** Side-by-side figures with momentum (change from the previous year and whether it is an improvement), peer median and outliers (three or more companies), an equal-weight scorecard with the method stated and ties for rounding-sized differences, indexed multi-year series, per-company coverage, and warnings for mismatched years, bases and currencies. Amounts are rescaled only within one currency.

**Report Agent.** Builds executive summary, key financials, red flags, company comparison, outlook and references. The outlook quotes what each report says about the future and lists which measures strengthened or weakened; it never forecasts. Output goes through one block model to Markdown, HTML and PDF, so the three always agree.

## 4. Data model (SQLite)

`sessions`, `companies`, `documents` (status, analysis_status), `chunks` (text, page, tf, optional vector), `metrics` (value, unit, page, quote, confidence, basis), `ratios` (value, formula, inputs), `trends`, `red_flags` (severity, page, quote), `agent_runs` (agent, status, attempts, duration, error), `research_messages`, `reports`. Analysis status is `done`, `partial` (figures but no red flags) or `failed`.

## 5. Orchestration and reliability

Sequential pipeline with one retry (exponential backoff) for analysis agents. If extraction fails, the Red Flag Agent is **skipped** and recorded as skipped, because "no flags" without figures would be false assurance. If only the Red Flag Agent fails the document is `partial`; every downstream agent checks which agents finished before claiming anything. At start-up `recover_interrupted()` re-runs work a restart cut off. At most `MAX_PIPELINES` (default 2) documents are analysed at once. `GET /api/agents/health` reports per-agent success rate, retries and timing.

## 6. Grounding and hallucination defence

* **Source book.** Every figure or quote gets an id (`S1`...) tied to document, page and verbatim line.
* **Guard** (`services/guard.py`, rule-based, fixed replies): corrects false premises with cited figures (wrong direction, size, value, comparison, or an event such as a loss or auditor qualification that did not happen), and declines forecasts, advice, market data, accusations, outside benchmarks, currency conversion, unknown or unselected companies, missing periods and attempts to change the rules.
* **Verification.** Every sentence must cite a valid source and every number must appear in the cited evidence.
* **AI text** (optional) is written per part from that part's findings only, at temperature 0, and accepted only if it also cites only its own sources, names only companies it cites, uses no speculation words, agrees with the figures in direction and is supported by the source wording. One retry with the reason; otherwise that part is shown as retrieved.

## 7. Retrieval

Hybrid search: BM25 (with a finance thesaurus and a phrase bonus) fused with a vector index by reciprocal rank fusion.

* **Embeddings.** Every chunk is embedded. With `GEMINI_API_KEY` set, Gemini embeddings are used; otherwise (and if Gemini fails) a deterministic local embedder hashes words, word pairs and character trigrams into a 512-number vector, and queries add the finance thesaurus. This is lexical-semantic, not neural: it matches word families and phrases but does not understand meaning. Each vector records the model that made it, and a query is embedded with the model of the chunks it is compared to.
* **Vector index.** Vectors are stored with their chunks in SQLite and searched by exact cosine similarity over a numpy matrix (cached by chunk ids, with a pure-Python fallback). `VECTOR_BACKEND=chroma` (with `pip install chromadb`) mirrors vectors into a persistent ChromaDB collection and searches there.
* **Measured** (`python -m scripts.retrieval_eval`, 20 questions, my own benchmark): recall@1 75% (plain BM25), 90% (with thesaurus), 95% (with vectors); recall@3 90%, 100%, 100%; MRR 0.82, 0.94, 0.97.

## 7b. Workspace, seed documents and the automatic benchmark

* **Sessions.** Named research sessions can be created, renamed and deleted (deleting removes the session's documents, vectors, uploaded files, chat, reports and benchmark). Documents are uploaded, viewed, re-analysed and deleted per session.
* **Seed documents.** Seed PDFs in `seed_docs/` are loaded in the background at start-up (`app/seed.py`; `AUTO_SEED=0` disables it) as shared documents with no session, so every session can use them and deleting a session never deletes them. `python -m scripts.fetch_seed` downloads the four official FY2025 reports.
* **Automatic benchmark.** When an upload finishes analysis, the Comparison Agent re-runs for that session's companies plus the shared seeds (two to six) and stores the result; `GET /api/sessions/<id>/benchmark` returns it and the Compare tab shows it immediately.

## 8. API

| Area | Endpoints |
|---|---|
| Sessions and documents | `POST/GET /api/sessions`, `PATCH/DELETE /api/sessions/<id>`, `GET /api/sessions/<id>/benchmark`, `POST /api/sessions/<id>/documents`, `GET/DELETE /api/documents/<id>`, `POST /api/documents/<id>/reanalyze` |
| Analysis and search | `GET /api/documents/<id>/analysis`, `GET /api/documents/<id>/pages/<n>`, `GET /api/search`, `POST /api/help/chat` |
| Research | `POST /api/research/ask`, `GET/DELETE /api/sessions/<id>/research` |
| Comparison | `POST /api/compare` |
| Reports | `POST/GET /api/sessions/<id>/reports`, `GET/DELETE /api/reports/<id>`, `GET /api/reports/<id>/download?format=pdf\|html\|md` |
| Quality | `POST /api/e2e/validate`, `GET /api/agents/health`, `POST /api/evaluation/run`, `POST /api/evaluation/report`, `GET /api/evaluation/truth-template`, `GET /api/health` |

## 9. Configuration and running

`pip install -r requirements.txt`, `python check_env.py`, `python run.py`. Environment: `GEMINI_API_KEY` (optional), `CHAT_MODEL`, `EMBED_MODEL`, `MAX_PIPELINES`, `RECOVER_ON_START`, `AUTO_SEED`, `VECTOR_BACKEND` (`sqlite` or `chroma`), `CHROMA_PATH`. Seed documents go in `seed_docs/` (see its README), then `python -m scripts.ingest_seed`. The UI bundle is prebuilt; Node is needed only to edit `frontend/` (`npm install && npm run build`).

## 10. Testing and evaluation

251 automated tests (`python -m pytest tests`): extraction layouts, the question guard, AI-text rejection, reliability, comparison, retrieval, reports, PDF text, and end-to-end.

| Script | Purpose |
|---|---|
| `scripts.e2e_validate` | 13 checks on a whole workspace: agent order, extraction faithfulness, every citation is a real line on its page, report completeness, PDF contents |
| `scripts.hallucination_eval` | 43 adversarial questions |
| `scripts.retrieval_eval` | retrieval: plain BM25, with thesaurus, with vectors |
| `scripts.fetch_seed` | download the four official FY2025 seed reports |
| `scripts.prompt_eval` | prompt acceptance rates; `--live` with a Gemini key |
| `scripts.validate_seed` | extraction accuracy against your own ground truth |

## 11. Limitations

* Tested on synthetic reports and layouts, plus one real report (TCS FY2025 consolidated statements: 12 of 12 figures correct). That real text exposed two defects (statement titles printed below the table, and unrecognised EPS and capex labels), now fixed, so expect the other real reports to find more. Measure them with `validate_seed`.
* The local embedder is lexical-semantic, not neural; set a Gemini key for neural embeddings.
* No OCR; banks and financial companies fit the ratio logic poorly; rule-based question understanding handles common finance phrasing only.
* The AI paths were tested against a stand-in model, not live Gemini.
* The retrieval and adversarial sets were written by the developers, so they are regression guards, not independent benchmarks.
* The scorecard is an equal-weight summary of the table, not a valuation or advice.
