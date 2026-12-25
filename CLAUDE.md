# CLAUDE.md: Financial Research Workspace

Multi-agent system that reads annual-report PDFs, extracts figures, flags risks, answers questions, compares companies and writes a PDF report. **Every number must point to a line on a page of the source document.** Read `docs/TECHNICAL_DOCUMENTATION.md` for the full picture.

## Commands
```
pip install -r requirements.txt && python check_env.py     # setup (reportlab is optional: PDF export)
python run.py                                              # app at http://localhost:8000
python -m pytest tests                                     # 251 tests, about 30 s, no network, no API key
python -m scripts.e2e_validate                             # 13 end-to-end checks (add --seed for real PDFs)
python -m scripts.hallucination_eval                       # 43 adversarial questions
python -m scripts.retrieval_eval                           # retrieval before/after
python -m scripts.prompt_eval [--live]                     # needs GEMINI_API_KEY for --live
python -m scripts.fetch_seed                               # download the four FY2025 seed PDFs (the app auto-loads them at start-up)
python -m scripts.ingest_seed / validate_seed              # load them now / score extraction against your ground truth
cd frontend && npm install && npm run build                # only after editing frontend/src (writes static/app.js)
```

## Layout
- `app/agents/` document, extraction, redflag, research, comparison, report. `app/orchestrator.py` runs the upload pipeline.
- `app/services/` shared logic. Start with `facts.py` (the one read layer every downstream agent uses), `guard.py` (question guard), `sourcebook.py` (citation ids), `statements.py` (extraction), `report_render.py` and `report_pdf.py` (report outputs), `e2e.py` (validation).
- `app/prompts.py` every model instruction, versioned. `app/server.py` Flask API. `frontend/src` React UI. `tests/` synthetic PDFs are built in code (`tests/reports.py`, `tests/format_pdfs.py`, `tests/pdfmaker.py`).

## Rules that must not be broken
1. **Numbers come from code, never from a model.** Extraction, ratios, ranking and comparison are deterministic Python. A model may only reword findings.
2. **Every claim needs a source.** Each sentence cites a valid `[S#]` and each number must appear in the cited evidence. Do not weaken `_check` or `_assess` in `research_agent.py` to make a test pass; fix the cause.
3. **Corrections and refusals are written by code**, not by the model (guard messages, premise checks).
4. **Never state "no red flags" unless the Red Flag Agent actually ran.** Use `facts.has_flags(doc)` and `facts.has_figures(doc)`; a document can be `partial`.
5. **No outside knowledge, no forecasts, no advice.** The Outlook section quotes the report and lists what moved; it never projects.
6. **Do not guess ambiguous data.** Extraction marks unclear rows `low` confidence and `usable_metric` ignores them.

## Conventions
- Amounts are rescaled only within one currency (`facts.to_millions`). Different currencies are shown but not ranked.
- Values within rounding distance are ties (`comparison_agent._tie`), not wins.
- New model instructions go in `app/prompts.py` with a bumped version; keep worked examples passing `tests/test_prompts.py`.
- Tests set `settings.sync_pipeline = True` and use a temporary database (see `tests/conftest.py`). Never write tests that need network or a real key; fake the model with `llm.generate` (see `tests/test_hallucination.py`).
- Windows laptop is the target: avoid new dependencies unless optional.

## When you change something
- **New hallucination or false-premise case found:** add it to `tests/hallucination_cases.py` first, then fix `services/guard.py`.
- **New report layout that extracts badly:** add a case to `tests/test_formats.py` first, then fix `statements.py` (column plan, labels, section handling).
- **New agent or pipeline step:** log it in `agent_runs`, make failure explicit (`partial` or `skipped`), and add it to `e2e.py` checks.
- Run `python -m pytest tests` and `python -m scripts.e2e_validate` before finishing.

## Known limits (do not claim otherwise)
Tested on synthetic reports and one real report (TCS FY2025 statements, `tests/test_real_tcs.py`); the other real seed PDFs are not yet validated. The local embedder is lexical, not neural. No OCR. Banks fit the ratio logic poorly. Optional AI paths were tested against a stand-in model, not live Gemini. Retrieval and adversarial sets were written by the developers.
