"""Agent performance evaluation.

Measures the Document Agent and the retrieval it produces:
  1. Ingestion performance : success rate, per-stage time, parsing speed (pages/second)
  2. Parsing quality       : text coverage, words per page, table rows kept, chunk statistics
  3. Retrieval accuracy    : Hit@1 / Hit@3 / Hit@5 / MRR and latency on
        a) an automatic known-item test (queries built from each document's own rare terms, page must be found)
        b) optional custom test cases supplied by the user ("query | page")
Everything is computed from the data already stored, so it is repeatable and needs no LLM."""
import html
import json
import math
import random
import time
from datetime import datetime

from app import db
from app.agents import document_agent
from app.services import audit, bm25, statements, store

K = 10   # results requested per test query


def _label(d: dict) -> str:
    return f"{d.get('company') or d['filename']} {d.get('fiscal_year') or ''}".strip()


def _pct(a: float, b: float) -> float:
    return round(100.0 * a / b, 1) if b else 0.0


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    v = sorted(values)
    return v[min(len(v) - 1, math.ceil(0.95 * len(v)) - 1)]


# ---------------- 1. ingestion ----------------
def ingestion_stats(docs: list[dict]) -> list[dict]:
    out = []
    for d in docs:
        t = json.loads(d["timings_json"]) if d.get("timings_json") else {}
        parse = t.get("parse") or 0
        out.append({"doc_id": d["id"], "label": _label(d), "filename": d["filename"], "status": d["status"],
                    "error": d["error"], "pages": d["page_count"], "chunks": d["chunk_count"],
                    "search_mode": d["search_mode"], "timings": t, "total_s": t.get("total"),
                    "pages_per_s": round(d["page_count"] / parse, 1) if parse > 0 and d["page_count"] else None})
    return out


# ---------------- 2. parsing quality ----------------
def parsing_quality(doc: dict) -> dict:
    rows = db.rows("SELECT text, section FROM chunks WHERE document_id=?", (doc["id"],))
    words = [len(r["text"].split()) for r in rows]
    pages, empty = doc["page_count"], doc["empty_pages"]
    with_text = max(pages - empty, 0)
    return {"doc_id": doc["id"], "label": _label(doc), "pages": pages, "pages_with_text": with_text,
            "text_coverage_pct": _pct(with_text, pages), "words": doc["word_count"],
            "words_per_page": round(doc["word_count"] / with_text) if with_text else 0,
            "table_rows": doc["table_lines"], "table_rows_per_page": round(doc["table_lines"] / with_text, 1) if with_text else 0,
            "chunks": len(rows), "avg_chunk_words": round(sum(words) / len(words)) if words else 0,
            "min_chunk_words": min(words) if words else 0, "max_chunk_words": max(words) if words else 0,
            "section_coverage_pct": _pct(sum(1 for r in rows if r["section"]), len(rows))}


# ---------------- 3. retrieval ----------------
def _make_query(chunk, df: dict[str, int]) -> str | None:
    """Mixed-difficulty query: one very distinctive term plus a few moderately rare ones from the chunk."""
    terms = [t for t in chunk.tf if len(t) >= 3 and not t.isdigit()]
    if len(terms) < 3:
        return None
    terms.sort(key=lambda t: (df[t], -chunk.tf[t], t))
    unique = [t for t in terms if df[t] == 1][:1]
    rest = [t for t in terms if df[t] >= 2][:4 - len(unique)]
    picked = unique + rest or terms[:4]
    return " ".join(picked[:4])


def _rank_of(results: list[dict], doc_id: int | None, page: int, company: str | None = None) -> int | None:
    for i, r in enumerate(results, start=1):
        if r["page"] == page and (doc_id is None or r["document_id"] == doc_id) and \
                (not company or company.lower() in (r["company"] or "").lower()):
            return i
    return None


def parse_custom(text: str) -> list[dict]:
    """Lines of 'query | page' (optionally 'query | page | company')."""
    cases = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) >= 2 and parts[1].isdigit() and parts[0]:
            cases.append({"query": parts[0], "page": int(parts[1]), "company": parts[2] if len(parts) > 2 and parts[2] else None})
    return cases


def _metrics(ranks: list[int | None], latencies: list[float]) -> dict:
    n = len(ranks)
    hit = lambda k: _pct(sum(1 for r in ranks if r is not None and r <= k), n)
    return {"queries": n, "hit1": hit(1), "hit3": hit(3), "hit5": hit(5),
            "mrr": round(sum(1.0 / r for r in ranks if r) / n, 3) if n else 0.0,
            "avg_ms": round(sum(latencies) / len(latencies), 1) if latencies else 0.0,
            "p95_ms": round(_p95(latencies), 1)}


def retrieval_eval(doc_ids: list[int], per_doc: int, custom: list[dict]) -> dict:
    ranks_all, lat_all, per_doc_rows, failures = [], [], [], []
    labels = {d["id"]: _label(document_agent.get_document(d["id"])) for d in [{"id": i} for i in doc_ids]}
    for doc_id in doc_ids:
        chunks = store._load(doc_id)
        df: dict[str, int] = {}
        for c in chunks:
            for t in c.tf:
                df[t] = df.get(t, 0) + 1
        eligible = [c for c in chunks if c.length >= 25]
        sample = random.Random(doc_id).sample(eligible, min(per_doc, len(eligible)))
        ranks, lats = [], []
        for c in sample:
            q = _make_query(c, df)
            if not q:
                continue
            t0 = time.perf_counter()
            results = store.search(q, doc_ids, K, use_embeddings=False)
            lats.append((time.perf_counter() - t0) * 1000)
            rank = _rank_of(results, doc_id, c.page)
            ranks.append(rank)
            if rank != 1:
                top = results[0] if results else None
                failures.append({"doc": labels[doc_id], "query": q, "expected_page": c.page, "rank": rank,
                                 "top": f"{top['company'] or 'doc'} p.{top['page']}" if top else None})
        per_doc_rows.append({"doc_id": doc_id, "label": labels[doc_id], **_metrics(ranks, lats)})
        ranks_all += ranks
        lat_all += lats

    custom_rows, c_ranks, c_lats = [], [], []
    for case in custom:
        t0 = time.perf_counter()
        results = store.search(case["query"], doc_ids, K, use_embeddings=False)
        c_lats.append((time.perf_counter() - t0) * 1000)
        rank = _rank_of(results, None, case["page"], case["company"])
        c_ranks.append(rank)
        top = results[0] if results else None
        custom_rows.append({**case, "rank": rank, "top": f"{top['company'] or 'doc'} p.{top['page']}" if top else None})
    failures.sort(key=lambda f: (f["rank"] is not None, f["rank"] or 0))
    return {"overall": _metrics(ranks_all, lat_all), "per_doc": per_doc_rows, "failures": failures[:12],
            "custom": {**_metrics(c_ranks, c_lats), "cases": custom_rows} if custom else None}


# ---------------- 4. extraction + red flag agents ----------------
def extraction_stats(doc: dict) -> dict:
    ms = db.rows("SELECT metric, period, value, quote, confidence, warning FROM metrics WHERE document_id=?", (doc["id"],))
    cur = [m for m in ms if m["period"] == "current"]
    found = [c for c in statements.CORE if any(m["metric"] == c for m in cur)]
    conf = {k: sum(1 for m in ms if m["confidence"] == k) for k in ("high", "medium", "low")}
    traceable = sum(1 for m in ms if statements.quote_contains(m["quote"] or "", m["value"]))
    flags = db.rows("SELECT severity, detected_by FROM red_flags WHERE document_id=?", (doc["id"],))
    runs = {r["agent"]: r["duration_s"] for r in db.rows("SELECT agent, duration_s FROM agent_runs WHERE document_id=? ORDER BY id", (doc["id"],))}
    ratios = db.one("SELECT COUNT(*) AS n FROM ratios WHERE document_id=?", (doc["id"],))["n"]
    trend_series = db.one("SELECT COUNT(DISTINCT metric) AS n FROM trends WHERE document_id=? AND kind='table'", (doc["id"],))["n"]
    faith = audit.faithfulness(doc["id"])
    return {"doc_id": doc["id"], "label": _label(doc), "trend_series": trend_series, "faithfulness_pct": faith["faithfulness_pct"],
            "faithfulness_failures": faith["failures"], "faithfulness": faith, "analysis_status": doc.get("analysis_status"), "metrics": len(ms),
            "current_metrics": len(cur), "core_found": len(found), "core_total": len(statements.CORE),
            "core_coverage_pct": _pct(len(found), len(statements.CORE)), "missing_core": [c for c in statements.CORE if c not in found],
            "confidence": conf, "low_confidence_pct": _pct(conf["low"], len(ms)), "traceable_pct": _pct(traceable, len(ms)),
            "warnings": sum(1 for m in cur if m["warning"]), "ratios": ratios,
            "flags": {"total": len(flags), "high": sum(f["severity"] == "high" for f in flags), "medium": sum(f["severity"] == "medium" for f in flags),
                      "low": sum(f["severity"] == "low" for f in flags), "rule": sum(f["detected_by"] == "rule" for f in flags),
                      "text": sum(f["detected_by"] == "text" for f in flags)},
            "extraction_s": runs.get("extraction"), "red_flag_s": runs.get("red_flag")}


def parse_truth(text: str) -> list[dict]:
    """Lines of 'metric | current|previous | value' (optionally '| company'). The period may be left out (= current)."""
    names = {k: k for k in statements.METRICS} | {v.lower(): k for k, v in statements.LABELS.items()}
    cases = []
    for line in (text or "").splitlines():
        line = line.split("#", 1)[0].strip()                 # text after # is a comment
        if not line:
            continue
        parts = [p.strip() for p in line.split("|")]
        metric = names.get(parts[0].lower().replace(" ", "_")) or names.get(parts[0].lower())
        if not metric or len(parts) < 2:
            continue
        period = parts[1].lower() if parts[1].lower() in ("current", "previous") else "current"
        raw = parts[2] if period == parts[1].lower() and len(parts) > 2 else parts[1]
        value = statements.to_number(raw)
        if value is None:
            continue
        company = parts[3] if len(parts) > 3 and parts[3] else (parts[2] if len(parts) > 2 and parts[1].lower() not in ("current", "previous") else None)
        cases.append({"metric": metric, "period": period, "value": value, "company": company})
    return cases


def truth_template(doc_ids: list[int]) -> str:
    """A fill-in sheet for the true figures. It shows where each figure was found (page and row) so the user can check
    the PDF, but leaves the value EMPTY on purpose: copying our own numbers back would make the accuracy test meaningless."""
    out = ["# Fill in the TRUE value from the PDF after each second '|'. Lines with an empty value are ignored.",
           "# Format:  figure | current or previous | value | company      (text after # is a comment)"]
    wanted = list(statements.CORE) + ["eps"]
    for did in doc_ids:
        d = document_agent.get_document(did)
        if not d:
            continue
        out.append(f"# ---- {_label(d)} ----")
        rows = {(m["metric"], m["period"]): m for m in db.rows("SELECT metric, period, page, quote FROM metrics WHERE document_id=?", (did,))}
        for metric in wanted:
            for period in ("current", "previous"):
                if period == "previous" and metric not in ("revenue", "net_profit"):
                    continue
                m = rows.get((metric, period))
                hint = f"   # found on p.{m['page']}: {m['quote'][:80]}" if m else "   # not found by the agent"
                out.append(f"{metric} | {period} |  | {d.get('company') or ''}{hint}")
    return "\n".join(out)


def extraction_accuracy(docs: list[dict], truth: list[dict]) -> dict | None:
    if not truth:
        return None
    rows, correct = [], 0
    for d in docs:
        for t in truth:
            if t["company"] and t["company"].lower() not in (d.get("company") or "").lower():
                continue
            got = db.one("SELECT value, page, confidence FROM metrics WHERE document_id=? AND metric=? AND period=?", (d["id"], t["metric"], t["period"]))
            value = got["value"] if got else None
            ok = value is not None and abs(value - t["value"]) <= max(0.005 * abs(t["value"]), 0.5)
            correct += ok
            rows.append({"doc": _label(d), "metric": t["metric"], "label": statements.LABELS[t["metric"]], "period": t["period"],
                         "expected": t["value"], "got": value, "page": got["page"] if got else None,
                         "confidence": got["confidence"] if got else None, "correct": ok})
    return {"cases": len(rows), "correct": correct, "accuracy_pct": _pct(correct, len(rows)), "rows": rows,
            "mismatches": [r for r in rows if not r["correct"]][:15]} if rows else None


# ---------------- recommendations ----------------
def recommendations(ing: list[dict], parsing: list[dict], retr: dict, ext: dict | None = None) -> list[dict]:
    recs = []
    failed = [i for i in ing if i["status"] == "failed"]
    if failed:
        recs.append({"level": "warn", "text": f"{len(failed)} document(s) failed to index: "
                     + "; ".join(f"{f['label']} ({f['error']})" for f in failed[:3]) + ". Fix or replace these files."})
    for p in parsing:
        if p["pages"] and p["text_coverage_pct"] < 85:
            recs.append({"level": "warn", "text": f"{p['label']}: only {p['text_coverage_pct']}% of pages had extractable text. "
                         "Some pages are probably scanned images; use a text version of the report or add OCR."})
        if p["pages_with_text"] and p["table_rows_per_page"] < 1:
            recs.append({"level": "info", "text": f"{p['label']}: few table rows detected ({p['table_rows']}). "
                         "Financial statements may not be laid out as tables in this PDF; check a statement page with View full page."})
        if p["chunks"] and p["section_coverage_pct"] < 40:
            recs.append({"level": "info", "text": f"{p['label']}: only {p['section_coverage_pct']}% of chunks have a detected section heading."})
    speeds = [i["pages_per_s"] for i in ing if i["pages_per_s"]]
    if speeds and sum(speeds) / len(speeds) < 3:
        recs.append({"level": "info", "text": f"Parsing speed averages {sum(speeds) / len(speeds):.1f} pages/s (pure-Python pypdf). "
                     "For demos use financial-statements-only PDFs; on an unrestricted machine PyMuPDF is several times faster."})
    o = retr["overall"]
    if o["queries"]:
        if o["hit1"] < 60:
            recs.append({"level": "warn", "text": f"Hit@1 is {o['hit1']}%. Consider enabling semantic (hybrid) search with a Gemini key, "
                         "or increasing chunk overlap."})
        elif o["hit5"] >= 90:
            recs.append({"level": "good", "text": f"Retrieval is reliable: the correct page is in the top 5 for {o['hit5']}% of known-item queries."})
        if o["p95_ms"] > 500:
            recs.append({"level": "info", "text": f"95th-percentile search time is {o['p95_ms']} ms; searching fewer documents at once is faster."})
    if ext:
        for e in ext["per_doc"]:
            if e["analysis_status"] == "failed":
                recs.append({"level": "warn", "text": f"{e['label']}: the analysis agents reported an error. Open the Analysis tab for details and use Re-run analysis."})
            elif e["analysis_status"] == "done" and e["core_coverage_pct"] < 70:
                recs.append({"level": "warn", "text": f"{e['label']}: only {e['core_found']} of {e['core_total']} core figures were found "
                             f"(missing: {', '.join(e['missing_core'][:5])}). The statements may not be laid out as tables in this PDF, or use unusual labels."})
            if e["faithfulness_pct"] is not None and e["faithfulness_pct"] < 100:
                recs.append({"level": "warn", "text": f"{e['label']}: source faithfulness is {e['faithfulness_pct']}%. "
                             f"{len(e['faithfulness_failures'])} item(s) could not be traced back to the document text: "
                             + "; ".join(f"{x['item']} ({x['problem']})" for x in e["faithfulness_failures"][:3]) + "."})
            if e["analysis_status"] == "done" and e["low_confidence_pct"] > 25:
                recs.append({"level": "info", "text": f"{e['label']}: {e['low_confidence_pct']}% of extracted figures are low confidence. Check them in the Analysis tab before relying on them."})
        acc = ext.get("accuracy")
        if acc:
            recs.append({"level": "good" if acc["accuracy_pct"] >= 90 else "warn",
                         "text": f"Extraction accuracy against your values: {acc['correct']} of {acc['cases']} correct ({acc['accuracy_pct']}%)."})
    if not recs:
        recs.append({"level": "good", "text": "No problems detected."})
    return recs


METHODOLOGY = [
    "Ingestion figures come from timings the Document Agent records for every upload (validate, parse, chunk, embed, index).",
    "Parsing quality is computed from the stored page and chunk data: pages with text, words per page, table rows kept on one line, chunk sizes.",
    "Known-item retrieval test: for each document a reproducible random sample of chunks is chosen; a 3-4 word query is built from "
    "terms in that chunk (one distinctive term plus moderately rare ones) and the test checks whether the chunk's page is returned, "
    "searching across ALL selected documents.",
    "Extraction: figures are read from statement table rows (no AI). The report measures coverage of 10 core figures, the share of figures whose number really "
    "appears in the stored source row (traceability), the confidence mix, and, when you supply true values, accuracy within 0.5%.",
    "Source faithfulness audit: every stored figure, trend value and red-flag evidence row is re-checked against the document's own text "
    "(is the row on the stated page? is the number in the row? can each flag's evidence be found?). Nothing relies on the agents' own bookkeeping.",
    "Red flags: ratio rules and strict text patterns; every flag keeps its page and evidence. Thresholds are rules of thumb and suit non-financial companies better than banks.",
    "Hit@k = share of queries whose correct page is in the top k results. MRR = mean of 1/rank (0 when not found in the top 10).",
    "Limitations: queries come from the document's own words, so scores are optimistic compared with free-form human questions. "
    "Add custom test cases (query | page) for a more realistic measurement. Keyword (BM25) search only is evaluated; semantic search is excluded to keep runs fast and free.",
]

AGENTS = [("Document Agent", "Parse, chunk and index PDFs", "Implemented and evaluated here"),
          ("Orchestrator", "Run agents in order, record every run, keep going when one agent fails", "Implemented (success rate below)"),
          ("Extraction Agent", "Key metrics and ratios", "Implemented and evaluated here"),
          ("Red Flag Agent", "Anomalies and risks", "Implemented and evaluated here"),
          ("Comparison Agent", "Peer benchmarking", "Planned: Milestone 3"),
          ("Research Agent", "Cited answers", "Planned: Milestone 3"),
          ("Report Agent", "PDF analyst report", "Planned: Milestone 4")]


def run(doc_ids: list[int], per_doc: int = 25, custom_text: str = "", truth_text: str = "") -> dict:
    docs = [d for d in (document_agent.get_document(i) for i in doc_ids) if d]
    if not docs:
        raise ValueError("Choose at least one document")
    per_doc = max(5, min(int(per_doc), 100))
    indexed = [d for d in docs if d["status"] == "indexed"]
    ing = ingestion_stats(docs)
    parsing = [parsing_quality(d) for d in indexed]
    retr = retrieval_eval([d["id"] for d in indexed], per_doc, parse_custom(custom_text)) if indexed else \
        {"overall": _metrics([], []), "per_doc": [], "failures": [], "custom": None}
    analysed = [d for d in indexed if d.get("analysis_status") in ("done", "partial", "failed")]
    ext_docs = [extraction_stats(d) for d in analysed]
    ext = {"per_doc": ext_docs, "accuracy": extraction_accuracy(analysed, parse_truth(truth_text)),
           "avg_core_coverage_pct": round(sum(e["core_coverage_pct"] for e in ext_docs) / len(ext_docs), 1) if ext_docs else None,
           "avg_faithfulness_pct": round(sum(e["faithfulness_pct"] or 0 for e in ext_docs) / len(ext_docs), 1) if ext_docs else None} if ext_docs else None
    totals = [i["total_s"] for i in ing if i["total_s"]]
    speeds = [i["pages_per_s"] for i in ing if i["pages_per_s"]]
    o = retr["overall"]
    summary = {"documents": len(docs), "indexed": len(indexed), "failed": len(docs) - len(indexed),
               "success_rate": _pct(len(indexed), len(docs)),
               "avg_total_s": round(sum(totals) / len(totals), 1) if totals else None,
               "avg_pages_per_s": round(sum(speeds) / len(speeds), 1) if speeds else None,
               "pages": sum(i["pages"] for i in ing), "chunks": sum(i["chunks"] for i in ing),
               "hit1": o["hit1"], "hit3": o["hit3"], "hit5": o["hit5"], "mrr": o["mrr"],
               "core_coverage": ext["avg_core_coverage_pct"] if ext else None,
               "source_faithfulness": ext["avg_faithfulness_pct"] if ext else None,
               "extraction_accuracy": ext["accuracy"]["accuracy_pct"] if ext and ext["accuracy"] else None,
               "avg_ms": o["avg_ms"], "p95_ms": o["p95_ms"], "queries": o["queries"]}
    return {"generated_at": datetime.now().strftime("%d %b %Y, %H:%M"), "per_doc_queries": per_doc,
            "documents": [_label(d) for d in docs], "summary": summary, "ingestion": ing, "parsing": parsing,
            "retrieval": retr, "extraction": ext, "recommendations": recommendations(ing, parsing, retr, ext),
            "agents": [{"agent": a, "role": r, "status": s} for a, r, s in AGENTS], "methodology": METHODOLOGY}


# ---------------- printable HTML report ----------------
_CSS = """
body{font-family:'Segoe UI',system-ui,Arial,sans-serif;color:#1c2433;margin:0;background:#eef1f6}
.page{max-width:900px;margin:24px auto;background:#fff;padding:40px 48px;border-radius:10px;box-shadow:0 2px 12px rgba(20,50,92,.12)}
h1{color:#14325c;margin:0 0 4px;font-size:26px} h2{color:#14325c;border-bottom:2px solid #14325c;padding-bottom:4px;margin-top:30px;font-size:18px}
.sub{color:#6b7587;margin:0 0 6px;font-size:13px}
.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:16px 0}
.card{border:1px solid #dde3ee;border-radius:8px;padding:10px 12px}.card b{display:block;font-size:22px;color:#14325c}.card span{font-size:12px;color:#6b7587}
table{width:100%;border-collapse:collapse;font-size:12.5px;margin:10px 0}th{background:#14325c;color:#fff;text-align:left;padding:6px 8px}
td{padding:6px 8px;border-bottom:1px solid #e6ebf4;vertical-align:top}tr:nth-child(even) td{background:#f6f8fc}
.bar{background:#e6ebf4;border-radius:99px;height:10px;overflow:hidden;min-width:80px}.bar i{display:block;height:100%;background:#2b6fd6}
.rec{padding:8px 12px;border-radius:6px;margin:6px 0;font-size:13px}.rec.warn{background:#fff3d6}.rec.info{background:#e8f0fd}.rec.good{background:#e4f5ea}
.stack{display:flex;height:12px;border-radius:99px;overflow:hidden;background:#e6ebf4}.stack i{display:block;height:100%}
.legend span{font-size:11px;margin-right:12px;color:#6b7587}.legend i{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:4px}
button{background:#1d4478;color:#fff;border:0;border-radius:6px;padding:8px 16px;font-weight:600;cursor:pointer}
ul{margin:6px 0;padding-left:20px;font-size:13px}.num{text-align:right}.muted{color:#6b7587}
@media print{body{background:#fff}.page{box-shadow:none;margin:0;max-width:none;padding:0}.noprint{display:none}h2{break-after:avoid}table,.card{break-inside:avoid}}
"""
_STAGES = [("validate", "#7aa7e6"), ("parse", "#2b6fd6"), ("chunk", "#1d4478"), ("embed", "#8e6fd6"), ("index", "#3aa776")]


def _e(x) -> str:
    return html.escape("" if x is None else str(x))


def _f(x, suffix="") -> str:
    return "-" if x is None else f"{x}{suffix}"


def render_html(r: dict) -> str:
    s = r["summary"]
    cards = [("Success rate", f"{s['success_rate']}%"), ("Avg processing time", _f(s["avg_total_s"], " s")),
             ("Parsing speed", _f(s["avg_pages_per_s"], " pages/s")), ("Pages / chunks", f"{s['pages']} / {s['chunks']}"),
             ("Hit@1", f"{s['hit1']}%"), ("Hit@5", f"{s['hit5']}%"), ("MRR", s["mrr"]), ("Avg search time", f"{s['avg_ms']} ms")]
    out = [f"<!doctype html><html><head><meta charset='utf-8'><title>Agent Performance Evaluation Report</title><style>{_CSS}</style></head><body><div class='page'>",
           "<p class='noprint'><button onclick='window.print()'>Print / Save as PDF</button></p>",
           "<h1>Agent Performance Evaluation Report</h1>",
           f"<p class='sub'>Multi-Agent Financial Research System &middot; Generated {_e(r['generated_at'])}</p>",
           f"<p class='sub'>Documents evaluated: {_e(', '.join(r['documents']))}</p>",
           "<div class='cards'>" + "".join(f"<div class='card'><b>{_e(v)}</b><span>{_e(k)}</span></div>" for k, v in cards) + "</div>"]

    out.append("<h2>1. Scope: agents in this report</h2><table><tr><th>Agent</th><th>Role</th><th>Status</th></tr>"
               + "".join(f"<tr><td>{_e(a['agent'])}</td><td>{_e(a['role'])}</td><td>{_e(a['status'])}</td></tr>" for a in r["agents"]) + "</table>")

    out.append("<h2>2. Ingestion performance (Document Agent)</h2>"
               "<table><tr><th>Document</th><th>Status</th><th class='num'>Pages</th><th class='num'>Chunks</th><th class='num'>Total (s)</th><th class='num'>Pages/s</th><th>Time split</th></tr>")
    for i in r["ingestion"]:
        t, total = i["timings"], (i["timings"].get("total") or 0)
        seg = "".join(f"<i style='width:{(t.get(k, 0) / total * 100) if total else 0:.1f}%;background:{c}'></i>" for k, c in _STAGES)
        out.append(f"<tr><td>{_e(i['label'])}</td><td>{_e(i['status'])}{('<br><span class=muted>' + _e(i['error']) + '</span>') if i['error'] else ''}</td>"
                   f"<td class='num'>{i['pages']}</td><td class='num'>{i['chunks']}</td><td class='num'>{_f(i['total_s'])}</td>"
                   f"<td class='num'>{_f(i['pages_per_s'])}</td><td><div class='stack'>{seg}</div></td></tr>")
    out.append("</table><p class='legend'>" + "".join(f"<span><i style='background:{c}'></i>{k}</span>" for k, c in _STAGES) + "</p>")

    out.append("<h2>3. Parsing quality</h2><table><tr><th>Document</th><th class='num'>Text coverage</th><th class='num'>Words/page</th>"
               "<th class='num'>Table rows</th><th class='num'>Avg chunk words</th><th class='num'>Section headings</th></tr>")
    for p in r["parsing"]:
        out.append(f"<tr><td>{_e(p['label'])}</td><td class='num'>{p['text_coverage_pct']}% ({p['pages_with_text']}/{p['pages']})</td>"
                   f"<td class='num'>{p['words_per_page']}</td><td class='num'>{p['table_rows']} ({p['table_rows_per_page']}/page)</td>"
                   f"<td class='num'>{p['avg_chunk_words']}</td><td class='num'>{p['section_coverage_pct']}%</td></tr>")
    out.append("</table>")

    rt = r["retrieval"]
    out.append(f"<h2>4. Retrieval accuracy</h2><p class='sub'>Known-item test, {r['per_doc_queries']} queries per document, all selected documents searched together.</p>"
               "<table><tr><th>Document</th><th class='num'>Queries</th><th>Hit@1</th><th>Hit@3</th><th>Hit@5</th><th class='num'>MRR</th><th class='num'>Avg ms</th></tr>")
    bar = lambda v: f"<div class='bar'><i style='width:{v}%'></i></div>{v}%"
    for d in rt["per_doc"] + [{"label": "Overall", **rt["overall"]}]:
        b, eb = ("<b>", "</b>") if d["label"] == "Overall" else ("", "")
        out.append(f"<tr><td>{b}{_e(d['label'])}{eb}</td><td class='num'>{d['queries']}</td><td>{bar(d['hit1'])}</td><td>{bar(d['hit3'])}</td>"
                   f"<td>{bar(d['hit5'])}</td><td class='num'>{d['mrr']}</td><td class='num'>{d['avg_ms']}</td></tr>")
    out.append("</table>")
    if rt["failures"]:
        out.append("<p><b>Queries where the correct page was not ranked first</b></p><table><tr><th>Document</th><th>Query</th><th class='num'>Expected page</th><th class='num'>Rank</th><th>Top result</th></tr>")
        out += [f"<tr><td>{_e(f['doc'])}</td><td>{_e(f['query'])}</td><td class='num'>{f['expected_page']}</td><td class='num'>{_f(f['rank'], '') if f['rank'] else 'not found'}</td><td>{_e(f['top'])}</td></tr>" for f in rt["failures"]]
        out.append("</table>")
    if rt["custom"]:
        c = rt["custom"]
        out.append(f"<p><b>Custom test cases:</b> {c['queries']} cases, Hit@1 {c['hit1']}%, Hit@5 {c['hit5']}%, MRR {c['mrr']}</p><table><tr><th>Query</th><th class='num'>Expected page</th><th class='num'>Rank</th><th>Top result</th></tr>")
        out += [f"<tr><td>{_e(x['query'])}</td><td class='num'>{x['page']}</td><td class='num'>{x['rank'] or 'not found'}</td><td>{_e(x['top'])}</td></tr>" for x in c["cases"]]
        out.append("</table>")

    ext = r.get("extraction")
    out.append("<h2>5. Extraction and Red Flag agents</h2>")
    if not ext:
        out.append("<p class='sub'>No analysed documents in this selection.</p>")
    else:
        out.append("<table><tr><th>Document</th><th class='num'>Core figures found</th><th class='num'>Confidence (high / med / low)</th>"
                   "<th class='num'>Traceable to source</th><th class='num'>Source faithfulness</th><th class='num'>Trend series</th><th class='num'>Ratios</th><th class='num'>Red flags (high / med / low)</th><th class='num'>Time (s)</th></tr>")
        for e in ext["per_doc"]:
            f = e["flags"]
            out.append(f"<tr><td>{_e(e['label'])}</td><td class='num'>{e['core_found']}/{e['core_total']} ({e['core_coverage_pct']}%)</td>"
                       f"<td class='num'>{e['confidence']['high']} / {e['confidence']['medium']} / {e['confidence']['low']}</td>"
                       f"<td class='num'>{e['traceable_pct']}%</td><td class='num'>{_f(e['faithfulness_pct'], '%')}</td><td class='num'>{e['trend_series']}</td><td class='num'>{e['ratios']}</td>"
                       f"<td class='num'>{f['total']} ({f['high']} / {f['medium']} / {f['low']})</td>"
                       f"<td class='num'>{_f(e['extraction_s'])} + {_f(e['red_flag_s'])}</td></tr>")
        out.append("</table>")
        acc = ext.get("accuracy")
        if acc:
            out.append(f"<p><b>Accuracy against supplied values:</b> {acc['correct']} of {acc['cases']} correct ({acc['accuracy_pct']}%)</p>"
                       "<table><tr><th>Document</th><th>Figure</th><th>Period</th><th class='num'>Expected</th><th class='num'>Extracted</th><th>Result</th></tr>")
            out += [f"<tr><td>{_e(x['doc'])}</td><td>{_e(x['label'])}</td><td>{_e(x['period'])}</td><td class='num'>{x['expected']:,.2f}</td>"
                    f"<td class='num'>{_f(None if x['got'] is None else format(x['got'], ',.2f'))}</td><td>{'correct' if x['correct'] else 'wrong or missing'}</td></tr>" for x in acc["rows"][:40]]
            out.append("</table>")
        else:
            out.append("<p class='sub'>No ground-truth values were supplied, so only coverage, confidence and traceability are reported.</p>")
    out.append("<h2>6. Findings and recommendations</h2>" + "".join(f"<div class='rec {_e(x['level'])}'>{_e(x['text'])}</div>" for x in r["recommendations"]))
    out.append("<h2>7. Methodology and limitations</h2><ul>" + "".join(f"<li>{_e(m)}</li>" for m in r["methodology"]) + "</ul></div></body></html>")
    return "".join(out)
