# Multi-Agent Financial Research System

Upload company annual reports (PDF) and a team of specialised agents reads them, extracts the key figures, flags risks, answers questions, benchmarks companies against each other and writes an analyst-style PDF report. **Every number points to a line on a page of the source document**, and the system says "I couldn't find that in the selected documents" rather than guess.

Backend: Python (Flask, SQLite, pypdf). Frontend: React (prebuilt, no Node.js needed to run it). Works offline; an AI key is optional.

## What it does

| Agent | Job |
|---|---|
| **Document** | Validates and parses the PDF page by page, chunks it, indexes it for keyword (BM25) and vector search |
| **Extraction** | Reads the profit and loss, balance sheet and cash flow; computes ratios and multi-year trends, each with its page and exact line |
| **Red Flag** | Applies 20+ rules (falling margins, rising debt, weak liquidity, profit/cash mismatch) and scans the auditor's report for qualifications, going-concern doubt and restatements |
| **Research** | Answers multi-part questions step by step with clickable citations; corrects false premises and declines forecasts, advice and outside facts |
| **Comparison** | Side-by-side benchmarking with scorecard, year-on-year momentum, peer median and indexed growth charts |
| **Report** | Executive summary, key financials, red flags, company comparison, outlook and references, exported as PDF, HTML or Markdown |

Uploading a document runs Document, Extraction and Red Flag automatically, then refreshes the benchmark. Failures are handled explicitly: a document can be `partial`, and no agent ever claims "no red flags" if the Red Flag Agent did not run.

## Quick start

Requires **Python 3.11 or newer**.

```bash
git clone https://github.com/Kashishgarg248/multi-agent-financial-research.git
cd <repo-name>

python -m venv .venv
# Windows:        .venv\Scripts\activate
# macOS / Linux:  source .venv/bin/activate

pip install -r requirements.txt
python check_env.py        # confirms every library loads
python run.py              # then open http://localhost:8000
```

Create a session, upload a report, and wait for *Indexed · Analyzed*. Then try the **Research**, **Compare** and **Report** tabs.

### Seed company reports (optional)

The four FY2025 reports (Infosys, TCS, Reliance, Wipro) are not stored in this repository because they are large and copyrighted. Download them from the companies' own sites with:

```bash
python -m scripts.fetch_seed        # add --statements-only for the smaller files
```

The app loads any PDFs in `seed_docs/` by itself at start-up and shares them with every session. See `seed_docs/README.md` for the links and file names.

### Optional features

Copy `.env.example` to `.env` (it is git-ignored) and set what you want:

| Setting | Effect |
|---|---|
| `GEMINI_API_KEY` | Neural embeddings for search and AI-worded answers. AI text is accepted only if it passes the grounding checks; otherwise the code-composed answer is shown |
| `VECTOR_BACKEND=chroma` | Use ChromaDB as the vector store (`pip install chromadb`) |
| `AUTO_SEED=0` | Do not load seed PDFs at start-up |
| `MAX_PIPELINES` | Documents analysed at once (default 2) |

PDF export needs `reportlab` (already in `requirements.txt`). Everything else works without it.

## How answers stay grounded

* Numbers come from deterministic code and stored rows, never from a language model.
* Each cited line gets an id (`[S1]`) tied to a document, page and verbatim text; clicking it opens the highlighted page.
* Every sentence must cite a valid source and every number must appear in the cited text, or it is rejected.
* A rule-based question guard corrects false premises with the real figures and declines forecasts, investment advice, market data, accusations and questions about companies that were never uploaded.

Details: [`docs/TECHNICAL_DOCUMENTATION.md`](docs/TECHNICAL_DOCUMENTATION.md).

## Tests and evaluation

```bash
python -m pytest tests                  # about 250 tests, no network or API key needed
python -m scripts.e2e_validate          # 13 end-to-end checks across all agents (add --seed for your real PDFs)
python -m scripts.hallucination_eval    # adversarial question set
python -m scripts.retrieval_eval        # retrieval quality: BM25, thesaurus, vectors
python -m scripts.prompt_eval           # prompt behaviour (--live needs GEMINI_API_KEY)
python -m scripts.validate_seed         # extraction accuracy against your own ground truth
```

GitHub Actions runs the tests, the end-to-end validation and the adversarial set on every push (`.github/workflows/tests.yml`).

`tests/data/tcs_fy25_consolidated.txt` is an abridged excerpt of the published TCS FY2025 consolidated statements, used as a real-world extraction test.

## Project layout

```
app/
  agents/        document, extraction, redflag, research, comparison, report
  services/      facts (shared read layer), statements (extraction), guard, bm25, vector_index,
                 report_render / report_pdf, e2e (validation), ...
  orchestrator.py  upload pipeline, retries, recovery, health
  prompts.py     every model instruction, versioned
  server.py      Flask API
frontend/src/    React UI (build with `npm install && npm run build`; output goes to static/app.js)
scripts/         fetch_seed, ingest_seed, validate_seed, e2e_validate, evaluations
tests/           pytest suite; synthetic PDFs are generated in code
seed_docs/       where the seed PDFs go (not committed)
docs/            technical documentation
```

Editing the UI needs Node.js; running the app does not, because the built bundle `static/app.js` is committed.

## Limitations

* No OCR: scanned PDFs are rejected.
* Banks and insurers fit the ratio logic poorly.
* Extraction has been checked on synthetic reports and one real report (TCS FY2025); other real reports may expose layouts that are not handled yet.
* Without a Gemini key, vectors come from a local embedder that matches word families and phrases but is not a neural model.
* This is a research aid, not investment advice. The scorecard is an equal-weight summary of the comparison table.
