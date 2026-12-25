"""End-to-end validation of a workspace: do the agents hand over to each other correctly, are the extracted figures right and faithful to
their pages, does every citation in answers and reports point at a real line on a real page, and is the report complete?

validate(doc_ids) runs the real agents (research, comparison, report, PDF) and returns a list of named checks, each with pass/fail and
the numbers behind it. Used by tests/test_e2e.py, `python -m scripts.e2e_validate` and POST /api/e2e/validate."""
import io
import re

from app import db
from app.agents import comparison_agent, report_agent, research_agent
from app.services import audit, evaluation, facts, report_pdf, statements, store

AGENT_ORDER = ["document", "extraction", "red_flag"]
SECTION_TITLES = ["Executive summary", "Key financials", "Red flags", "Company comparison", "Outlook", "References"]


def _check(area: str, cid: str, title: str, passed: bool, detail: str, **extra) -> dict:
    return {"area": area, "id": cid, "title": title, "passed": bool(passed), "detail": detail, **extra}


def source_on_page(src: dict, pages_cache: dict) -> bool:
    """True when the cited line really is on the cited page. Handles joined rows ('row || [p.4] row') and joined passages ('a / b')."""
    pages = pages_cache.setdefault(src["document_id"], store.pages(src["document_id"]))
    parts = []
    for chunk in (src["snippet"] or "").split(" || "):
        m = re.match(r"^\[p\.(\d+)\]\s*(.*)$", chunk)
        page, text = (int(m.group(1)), m.group(2)) if m else (src["page"], chunk)
        parts += [(page, t) for t in text.split(" / ") if t.strip()]
    return bool(parts) and all(audit._on_page(t, pages.get(p, "")) or audit._on_page(t.replace("'", "`"), pages.get(p, "")) for p, t in parts)


def _citation_rate(sources: list[dict], cache: dict) -> tuple[int, int, list[str]]:
    bad = [f"{s['id']} ({s['label']})" for s in sources if not source_on_page(s, cache)]
    return len(sources) - len(bad), len(sources), bad


def _questions(docs: list[dict]) -> list[str]:
    names = [d["company"] for d in docs if d.get("company")]
    qs = []
    for n in names[:2]:
        qs += [f"What is {n}'s revenue and net profit?", f"What is {n}'s net margin?", f"What are the red flags for {n}?"]
    if len(names) >= 2:
        qs.append(f"Compare net margin and debt to equity of {names[0]} and {names[1]}")
    qs.append("Is there an auditor qualification or emphasis of matter?")
    return qs


def validate(doc_ids: list[int], truth_text: str = "") -> dict:
    docs = facts.analysed_documents(doc_ids)
    checks: list[dict] = []
    if not docs:
        return {"checks": [_check("setup", "docs", "Indexed documents", False, "No indexed documents were chosen")], "summary": {"passed": 0, "total": 1}}
    cache: dict = {}

    # ---- 1. agent collaboration
    ok_all, notes = True, []
    for d in docs:
        runs = {r["agent"]: r for r in db.rows("SELECT agent, status, started_at, id FROM agent_runs WHERE document_id=? AND id IN (SELECT MAX(id) FROM agent_runs WHERE document_id=? GROUP BY agent)", (d["id"], d["id"]))}
        order = [runs[a]["id"] for a in AGENT_ORDER if a in runs]
        good = all(a in runs and runs[a]["status"] == "done" for a in AGENT_ORDER) and order == sorted(order)
        ok_all &= good
        if not good:
            notes.append(f"{facts.label(d)}: " + ", ".join(f"{a}={runs[a]['status'] if a in runs else 'missing'}" for a in AGENT_ORDER))
    checks.append(_check("collaboration", "pipeline", "Document, Extraction and Red Flag agents ran in order and finished", ok_all, "; ".join(notes) or f"{len(docs)} document(s), all agents done in order"))

    # ---- 2. extraction
    faith = [audit.faithfulness(d["id"]) for d in docs]
    worst = min(f["faithfulness_pct"] for f in faith)
    checks.append(_check("extraction", "faithfulness", "Every stored figure, trend and flag quotes a line that is on its page and contains the number", worst == 100.0,
                         f"lowest faithfulness {worst}% across {len(docs)} document(s)", failures=[x for f in faith for x in f["failures"]][:5]))
    cov = []
    for d in docs:
        rows = {(m["metric"]): m for m in db.rows("SELECT metric, confidence FROM metrics WHERE document_id=? AND period='current'", (d["id"],))}
        cov.append(round(100 * sum(1 for k in statements.CORE if k in rows and rows[k]["confidence"] != "low") / len(statements.CORE)))
    checks.append(_check("extraction", "coverage", "At least 70% of the core statement lines were found with confidence", min(cov) >= 70, f"core coverage per document: {cov}%"))
    truth = evaluation.parse_truth(truth_text) if truth_text else []
    if truth:
        acc = evaluation.extraction_accuracy(docs, truth)
        pct = acc["accuracy_pct"] if acc else 0
        checks.append(_check("extraction", "accuracy", "Extracted values match the ground truth you supplied (at least 90%)", pct >= 90, f"{acc['correct']} of {acc['cases']} correct ({pct}%)" if acc else "no matching cases",
                             mismatches=(acc or {}).get("mismatches", [])))

    # ---- 3. research answers
    asked, good_answers, src_ok, src_total, bad_src = 0, 0, 0, 0, []
    for q in _questions(docs):
        r = research_agent.run(q, [d["id"] for d in docs])
        asked += 1
        good_answers += bool(r["verification"]["passed"] and r["found"])
        a, b, bad = _citation_rate(r["sources"], cache)
        src_ok, src_total, bad_src = src_ok + a, src_total + b, bad_src + bad
    checks.append(_check("citations", "research_grounding", "Research answers pass their own grounding check and find evidence", good_answers == asked, f"{good_answers} of {asked} questions"))
    checks.append(_check("citations", "research_sources", "Every source cited in research answers is a real line on the cited page", src_total > 0 and src_ok == src_total,
                         f"{src_ok} of {src_total} cited sources verified" + (f"; not found: {bad_src[:3]}" if bad_src else "")))

    # ---- 4. comparison agrees with extraction
    if len(docs) >= 2:
        cmp_ = comparison_agent.run([d["id"] for d in docs])
        rev = next((r for s in cmp_["sections"] for r in s["rows"] if r["key"] == "revenue"), None)
        same = rev is not None and all(c["value"] == (facts.usable_metric(facts.load(c["document_id"]), "revenue") or {}).get("value") for c in rev["cells"] if c["value"] is not None)
        checks.append(_check("collaboration", "comparison_matches", "Comparison figures equal the extracted figures", same, "revenue row compared with stored metrics"))
        a, b, bad = _citation_rate(cmp_["sources"], cache)
        checks.append(_check("citations", "comparison_sources", "Every source in the comparison is a real line on its page", a == b, f"{a} of {b} verified" + (f"; not found: {bad[:3]}" if bad else "")))

    # ---- 5. report
    rep = report_agent.build([d["id"] for d in docs])
    v = rep["verification"]
    checks.append(_check("report", "grounding", "Every report sentence is cited and every number is in its cited text; every table row has a source", v["passed"],
                         f"{v['cited_sentences']}/{v['sentences']} sentences, {v['numbers_supported']}/{v['numbers_checked']} numbers, {v['table_rows_cited']}/{v['table_rows']} table rows"))
    a, b, bad = _citation_rate(rep["sources"], cache)
    checks.append(_check("report", "citations", "Every reference in the report is a real line on its page", a == b, f"{a} of {b} references verified" + (f"; not found: {bad[:3]}" if bad else "")))
    comp = rep["completeness"]
    empty = [x["title"] for x in comp["sections"].values() if x["applicable"] and not x["filled"]]
    checks.append(_check("report", "completeness", "All report sections are present and filled for every company", comp["complete"], "missing or empty: " + ", ".join(empty) if empty else "all applicable sections filled"))
    stored = {m["metric"]: m["value"] for m in db.rows("SELECT metric, value FROM metrics WHERE document_id=? AND period='current'", (docs[0]["id"],))}
    t0 = next(t for t in rep["sections"][1]["tables"] if t["document_id"] == docs[0]["id"])
    rev_row = next((r for r in t0["statement_lines"] if r["label"] == facts.METRIC_LABEL["revenue"]), None)
    checks.append(_check("collaboration", "report_matches_extraction", "Report key financials equal the extracted figures",
                         rev_row is not None and rev_row["current"] == facts.fmt_num(stored.get("revenue")), f"revenue shown {rev_row['current'] if rev_row else 'missing'} vs stored {facts.fmt_num(stored.get('revenue'))}"))
    md, html = report_agent.render_markdown(rep), report_agent.render_html(rep)
    checks.append(_check("report", "formats", "Markdown and HTML contain every section", all(t in md and t in html for t in SECTION_TITLES), "6 section titles in both"))
    if report_pdf.available():
        from pypdf import PdfReader
        pdf = report_pdf.render_pdf(rep)
        text = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(pdf)).pages)
        missing = [t for t in SECTION_TITLES if t not in text]
        refs = set(re.findall(r"\bS\d+\b", text.split("References")[-1]))
        cited = {s["id"] for s in rep["sources"]}
        checks.append(_check("report", "pdf", "The PDF is generated, has every section and lists every reference", pdf.startswith(b"%PDF") and not missing and cited <= refs,
                             f"{len(pdf) // 1024} KB, {len(PdfReader(io.BytesIO(pdf)).pages)} pages" + (f"; missing sections {missing}" if missing else "")))
    else:
        checks.append(_check("report", "pdf", "The PDF is generated", False, "reportlab is not installed (pip install reportlab)"))
    passed = sum(c["passed"] for c in checks)
    return {"checks": checks, "summary": {"passed": passed, "total": len(checks), "all_passed": passed == len(checks)}, "documents": [facts.label(d) for d in docs]}
