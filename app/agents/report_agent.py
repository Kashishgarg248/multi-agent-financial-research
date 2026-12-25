"""Report Agent (started in Milestone 3).

A report is a fixed structure of sections, each built only from figures the Extraction and Red Flag agents stored for the
chosen documents. Milestone 3 implements the first two sections plus the references list; the rest of the structure is
defined here so the UI and later milestones share one contract.

  1. Executive summary   one short block per company (headline numbers, profitability, balance sheet, cash, red flags and a
                         red-flag level) plus, for several companies, the strongest cross-company findings
  2. Key financials      a table of the main statement lines (latest vs previous year, change, page) and of the key ratios
                         (with the calculation), per company, and a side-by-side ratio table when several companies are chosen
  3. References          every [S#] citation with its page and the verbatim row

Every sentence carries a [S#] citation; the same checker the Research Agent uses rejects anything uncited or any number that is not
in the cited evidence. With a Gemini key the executive summary can be re-written as flowing prose, and the rewrite is used only if it
passes that check, otherwise the code-built summary stays."""
import html
import json
import re
from datetime import datetime, timezone

from app import db, prompts
from app.agents import comparison_agent
from app.agents.comparison_agent import _lower
from app.agents import research_agent
from app.agents.research_agent import Run, _check, _finding, _first_row
from app.services import facts, guard, llm

STRUCTURE = [
    {"id": "executive_summary", "title": "Executive summary", "status": "implemented", "milestone": 3,
     "description": "Headline performance, profitability, balance sheet, cash generation and red-flag level for each company."},
    {"id": "key_financials", "title": "Key financials", "status": "implemented", "milestone": 3,
     "description": "Statement lines and ratios for the latest and previous year, each with its page and calculation."},
    {"id": "red_flags", "title": "Red flags", "status": "implemented", "milestone": 4,
     "description": "Every red flag by severity with its page and evidence, and a statement on the auditor's report."},
    {"id": "company_comparison", "title": "Company comparison", "status": "implemented", "milestone": 4,
     "description": "Scorecard, side-by-side measures, momentum and indexed trends across the chosen companies."},
    {"id": "outlook", "title": "Outlook", "status": "implemented", "milestone": 4,
     "description": "What each report says about the future, and which measures strengthened or weakened. Never a forecast."},
    {"id": "references", "title": "References", "status": "implemented", "milestone": 3,
     "description": "Every citation used in the report with its page and the verbatim line."},
]
DISCLAIMER = "This report is generated automatically from the uploaded documents and is not investment advice."
SNAPSHOT_METRICS = ["revenue", "operating_profit", "profit_before_tax", "net_profit", "eps", "total_assets", "total_equity", "borrowings_total",
                    "current_assets", "current_liabilities", "cash", "operating_cash_flow", "capex", "contingent_liabilities"]
SNAPSHOT_RATIOS = ["revenue_growth_pct", "net_profit_growth_pct", "net_margin_pct", "operating_margin_pct", "roe_pct", "roa_pct",
                   "debt_to_equity", "current_ratio", "interest_coverage", "ocf_to_net_profit", "free_cash_flow"]


def _change(cur: float, prev: float) -> str | None:
    return f"{(cur - prev) / abs(prev) * 100:+.1f}%" if prev else None


def red_flag_level(flags: list[dict]) -> tuple[str, str]:
    """(level, why). A transparent rule, not a prediction: the count and severity of what the Red Flag Agent found."""
    h = sum(1 for f in flags if f["severity"] == "high")
    m = sum(1 for f in flags if f["severity"] == "medium")
    if h >= 3:
        return "High", f"{h} high-severity flags"
    if h >= 1:
        return "Elevated", f"{h} high-severity flag{'s' if h > 1 else ''}"
    if m >= 2:
        return "Moderate", f"{m} medium-severity flags"
    return "Low", "no high-severity flags" if not m else "one medium-severity flag"


# ---------------------------------------------------------------- executive summary
def _company_summary(run: Run, doc: dict) -> dict:
    """Sentences for one company; each is a dict {text, source_ids}. Returns {'document_id','heading','items'}."""
    f = run.facts[doc["id"]]
    items: list[dict] = []

    def add(text: str, sids: list[str], exempt: str | None = None):
        items.append(_finding(run, "summary", doc, text, [s for s in dict.fromkeys(sids) if s], exempt=exempt))

    def cite(key: str, period: str = "current"):
        m = facts.usable_metric(f, key, period)
        return (m, run.cite(doc, m["page"], m["quote"])) if m else (None, None)

    def moved(key: str):
        c, p = facts.usable_metric(f, key), facts.usable_metric(f, key, "previous")
        if not c:
            return None
        sid = run.cite(doc, c["page"], c["quote"])
        text = facts.fmt_amount(c["value"], c["unit"])
        ch = _change(c["value"], p["value"]) if p and p["unit"] == c["unit"] else None
        if p and ch:
            text += f" ({ch} from {facts.fmt_amount(p['value'], p['unit'])})"
        return text, [sid] + ([run.cite(doc, p["page"], p["quote"])] if p and p["quote"] != c["quote"] else [])

    rev, npf = moved("revenue"), moved("net_profit")
    if rev or npf:
        bits, ids = [], []
        for label, got in (("revenue of", rev), ("net profit of", npf)):
            if got:
                bits.append(f"{label} {got[0]}")
                ids += got[1]
        add(f"{facts.label(doc)} reported " + " and ".join(bits) + "." + "".join(f" [{i}]" for i in dict.fromkeys(ids)), ids)

    def ratio_line(names: list[str], lead: str):
        parts, ids = [], []
        for n in names:
            r = f["ratios"].get((n, "current"))
            if not r:
                continue
            prev = f["ratios"].get((n, "previous"))
            page_ids = []
            for key in r["inputs"]:
                m = f["metrics"].get(tuple(key))
                if m and m["quote"]:
                    page_ids.append(run.cite(doc, m["page"], m["quote"]))
            if not page_ids and n.endswith("_cagr_pct"):
                continue
            ids += page_ids
            tail = f" (previous year {facts.fmt_ratio(n, prev['value'])})" if prev else ""
            parts.append(f"{_lower(facts.RATIO_INFO[n][0])} of {facts.fmt_ratio(n, r['value'])}{tail}")
        if parts:
            add(f"{lead} " + ", ".join(parts) + "." + "".join(f" [{i}]" for i in dict.fromkeys(ids)), ids)

    ratio_line(["net_margin_pct", "operating_margin_pct", "roe_pct"], "Profitability:")
    ratio_line(["debt_to_equity", "current_ratio", "interest_coverage"], "Balance sheet:")
    bor = moved("borrowings_total")
    if bor:
        add(f"Total borrowings stand at {bor[0]}." + "".join(f" [{i}]" for i in dict.fromkeys(bor[1])), bor[1])
    ocf = f["ratios"].get(("ocf_to_net_profit", "current"))
    ocfm, ocfs = cite("operating_cash_flow")
    if ocfm:
        extra = f", which is {facts.fmt_ratio('ocf_to_net_profit', ocf['value'])} of net profit" if ocf else ""
        ids = [ocfs] + [run.cite(doc, m["page"], m["quote"]) for key in (ocf["inputs"] if ocf else []) if (m := f["metrics"].get(tuple(key))) and m["quote"]]
        add(f"Cash generation: operating cash flow was {facts.fmt_amount(ocfm['value'], ocfm['unit'])}{extra}." + "".join(f" [{i}]" for i in dict.fromkeys(ids)), ids)

    flags = f["flags"]
    if not facts.has_flags(doc):
        msg = f"The Red Flag Agent has not finished for {facts.label(doc)}, so no red-flag level is shown."
        add(msg, [], exempt=msg)
    elif not flags:
        msg = f"The Red Flag Agent found no red flags in {facts.label(doc)}."
        add(msg, [], exempt=msg)
    else:
        level, why = red_flag_level(flags)
        top = [x for x in flags if x["page"]][:2]
        ids = [run.cite(doc, x["page"], _first_row(x["quote"]) or x["description"], "red_flag") for x in top]
        n_h, n_m, n_l = (sum(1 for x in flags if x["severity"] == s) for s in ("high", "medium", "low"))
        lead = "; ".join(x["description"].rstrip(".") for x in top)
        cites = "".join(f" [{i}]" for i in ids)
        add(f"Red-flag level: {level} ({why}){cites}. The Red Flag Agent raised {len(flags)} flag{'s' if len(flags) != 1 else ''} "
            f"({n_h} high, {n_m} medium, {n_l} low); the most serious: {lead}.{cites}", ids)
    return {"document_id": doc["id"], "heading": facts.label(doc), "items": [{"text": i["text"], "source_ids": i["source_ids"]} for i in items],
            "level": red_flag_level(flags)[0] if flags and facts.has_flags(doc) else ("Low" if facts.has_flags(doc) else None)}


def _polish(run: Run, company: dict, doc: dict) -> dict | None:
    """Optional: rewrite one company's bullet findings as 4-6 sentences of prose; accepted only if it passes the citation check."""
    if not llm.enabled():
        return None
    facts_block = "\n".join(f"- {i['text']}" for i in company["items"])
    system = prompts.get("report.polish")
    try:
        raw = llm.generate(system, facts_block, max_tokens=500).strip()
    except llm.LLMError:
        return None
    return {"text": raw, "check": _check(run, raw)}


def executive_summary(run: Run, ai_polish: bool, cmp_: dict | None = None) -> dict:
    blocks, polished = [], []
    for doc in run.docs:
        comp = _company_summary(run, doc)
        blocks.append({"type": "company", "document_id": doc["id"], "heading": comp["heading"], "level": comp["level"], "items": comp["items"]})
        if ai_polish and (p := _polish(run, comp, doc)) and p["check"]["passed"]:
            blocks[-1]["prose"] = {"text": p["text"], "source_ids": sorted(set(re.findall(r"\[(S\d+)\]", p["text"])), key=lambda x: int(x[1:]))}
            polished.append(doc["id"])
    out = {"id": "executive_summary", "title": "Executive summary", "blocks": blocks, "polished_documents": polished}
    if cmp_ is not None:
        if cmp_["insights"]:
            items = []
            for ins in cmp_["insights"][:4]:
                text = ins["text"] + "".join(f" [{i}]" for i in ins["source_ids"])
                for sid in ins["source_ids"]:
                    run.note(sid, ins["text"])
                items.append({"text": text, "source_ids": ins["source_ids"]})
            blocks.append({"type": "cross", "heading": "Across the companies", "items": items})
            out["warnings"] = cmp_["warnings"]
    return out


# ---------------------------------------------------------------- key financials
def key_financials(run: Run, cmp_: dict | None = None) -> dict:
    tables = []
    for doc in run.docs:
        f = run.facts[doc["id"]]
        rows, units = [], set()
        for key in SNAPSHOT_METRICS:
            c, p = facts.usable_metric(f, key), facts.usable_metric(f, key, "previous")
            if not c:
                continue
            sid = run.cite(doc, c["page"], c["quote"])
            units.add(c["unit"])
            rows.append({"label": facts.METRIC_LABEL.get(key, key), "current": facts.fmt_num(c["value"]), "previous": facts.fmt_num(p["value"]) if p else "-",
                         "change": (_change(c["value"], p["value"]) if p and p["unit"] == c["unit"] else None) or "-", "unit": c["unit"], "page": c["page"], "source_ids": [sid]})
        ratios = []
        for name in SNAPSHOT_RATIOS:
            r = f["ratios"].get((name, "current"))
            if not r:
                continue
            prev = f["ratios"].get((name, "previous"))
            sids = [run.cite(doc, m["page"], m["quote"]) for key in r["inputs"] if (m := f["metrics"].get(tuple(key))) and m["quote"]]
            if not sids:
                continue
            kind = facts.RATIO_INFO[name][1]
            unit = (f["metrics"].get(tuple(r["inputs"][0])) or {}).get("unit") if kind == "amount" else None
            ratios.append({"label": facts.RATIO_INFO[name][0], "current": facts.fmt_ratio(name, r["value"]) + (f" {unit}" if unit else ""),
                           "previous": facts.fmt_ratio(name, prev["value"]) if prev else "-", "formula": r["formula"], "source_ids": list(dict.fromkeys(sids))})
        tables.append({"document_id": doc["id"], "heading": facts.label(doc), "unit_note": ", ".join(sorted(u for u in units if u)) or None,
                       "statement_lines": rows, "ratios": ratios, "basis": next((m["basis"] for (k, per), m in f["metrics"].items() if k == "revenue" and per == "current"), None)})
    out = {"id": "key_financials", "title": "Key financials", "tables": tables, "side_by_side": None, "warnings": []}
    if cmp_ is not None:
        out["side_by_side"] = {"columns": cmp_["columns"], "sections": [x for x in cmp_["sections"] if x["id"] in ("profitability", "growth", "leverage", "structure", "cash", "scale")]}
        out["warnings"] = cmp_["warnings"]
    return out


# ---------------------------------------------------------------- red flags
AUDITOR_CATEGORIES = {"auditor_opinion", "going_concern", "emphasis_of_matter", "restatement", "regulatory_action"}
SEV_ORDER = {"high": 0, "medium": 1, "low": 2}


def red_flags(run: Run) -> dict:
    """Every red flag per company with severity, the page and the verbatim line, plus a plain statement about the auditor's report."""
    blocks = []
    for doc in run.docs:
        f, lab = run.facts[doc["id"]], facts.label(doc)
        if not facts.has_flags(doc):
            msg = f"The Red Flag Agent has not finished for {lab}, so no red flags are listed."
            _finding(run, "summary", doc, msg, [], exempt=msg)
            blocks.append({"document_id": doc["id"], "heading": lab, "available": False, "level": None, "counts": None, "summary": [{"text": msg, "source_ids": []}], "auditor": [], "rows": []})
            continue
        flags = sorted(f["flags"], key=lambda x: (SEV_ORDER.get(x["severity"], 3), x["category"]))
        counts = {s: sum(1 for x in flags if x["severity"] == s) for s in ("high", "medium", "low")}
        level, why = red_flag_level(flags)
        rows = []
        for x in flags:
            row = _first_row(x["quote"]) or x["description"]
            sid = run.cite(doc, x["page"], row, "red_flag") if x["page"] else None
            rows.append({"severity": x["severity"], "category": x["category"].replace("_", " "), "description": x["description"], "page": x["page"],
                         "detected_by": x["detected_by"], "source_ids": [sid] if sid else []})
        summary, auditor = [], []
        if flags:
            top = [r for r in rows if r["source_ids"]][:2]
            cites = [i for r in top for i in r["source_ids"]]
            text = (f"{lab}: the Red Flag Agent raised {len(flags)} flag{'s' if len(flags) != 1 else ''} ({counts['high']} high, {counts['medium']} medium, "
                    f"{counts['low']} low), which gives a red-flag level of {level} ({why})." + "".join(f" [{i}]" for i in cites))
            summary.append(_finding(run, "summary", doc, text, cites))
        else:
            msg = f"The Red Flag Agent found no red flags in {lab}."
            summary.append(_finding(run, "summary", doc, msg, [], exempt=msg))
        for r in rows:
            if r["category"].replace(" ", "_") in AUDITOR_CATEGORIES and r["source_ids"]:
                auditor.append(_finding(run, "summary", doc, f"Auditor's report and disclosures: {r['description']}" + f" [{r['source_ids'][0]}]", r["source_ids"]))
        if not auditor:
            msg = f"No qualified opinion, going-concern doubt, emphasis of matter, restatement or regulatory action was found in {lab}."
            auditor.append(_finding(run, "summary", doc, msg, [], exempt=msg))
        blocks.append({"document_id": doc["id"], "heading": lab, "available": True, "level": level, "counts": counts,
                       "summary": [{"text": i["text"], "source_ids": i["source_ids"]} for i in summary],
                       "auditor": [{"text": i["text"], "source_ids": i["source_ids"]} for i in auditor], "rows": rows})
    return {"id": "red_flags", "title": "Red flags", "blocks": blocks,
            "method": "Numeric rules (falling margins, rising debt, weak liquidity, profit and cash mismatches) plus a scan of the auditor's report and notes for qualifications, "
                      "going-concern doubt, emphasis of matter, restatements and regulatory actions. Severity reflects how far a measure is past its threshold."}


# ---------------------------------------------------------------- company comparison
def compare(run: Run) -> dict | None:
    if len(run.docs) < 2:
        return None
    try:
        return comparison_agent.run([d["id"] for d in run.docs], book=run.book)
    except ValueError:
        return None


def company_comparison(run: Run, cmp_: dict | None) -> dict:
    if not cmp_:
        note = "A comparison needs two or more companies; select more than one document to include it."
        return {"id": "company_comparison", "title": "Company comparison", "applicable": False, "note": note}
    insights = []
    for ins in cmp_["insights"][:8]:
        text = ins["text"] + "".join(f" [{i}]" for i in ins["source_ids"])
        for sid in ins["source_ids"]:
            run.note(sid, ins["text"])
        insights.append({"text": text, "source_ids": ins["source_ids"]})
    return {"id": "company_comparison", "title": "Company comparison", "applicable": True, "columns": cmp_["columns"], "scorecard": cmp_["scorecard"],
            "insights": insights, "sections": cmp_["sections"], "series": cmp_["series"], "warnings": cmp_["warnings"]}


# ---------------------------------------------------------------- outlook (what the documents say and what to watch; never a forecast)
OUTLOOK_QUERY = "outlook future expectations strategy priorities opportunities challenges guidance way forward"
OUTLOOK_LINE = re.compile(r"\b(outlook|expect\w*|going forward|way forward|priorit\w+|focus(?:ed|es)? on|plans? to|opportunit\w+|challeng\w+|headwinds?|tailwinds?|"
                          r"pipeline|guidance|anticipat\w+|aim(?:s|ed)? to|commit(?:ted|s)? to|strateg\w+|demand|visibility)\b", re.I)
WATCH = [("net_margin_pct", True, "pct"), ("operating_margin_pct", True, "pct"), ("roe_pct", True, "pct"), ("revenue_growth_pct", True, "pct"),
         ("debt_to_equity", False, "x"), ("current_ratio", True, "x"), ("interest_coverage", True, "x"), ("ocf_to_net_profit", True, "x"), ("debt_to_assets_pct", False, "pct")]
OUTLOOK_NOTE = ("This section reports what each document itself says about the future and which measures moved in which direction last year. "
                "It is not a forecast: no figure here is projected.")


FORWARD_CUE = re.compile(r"\b(coming|next|ahead|going forward|future|medium term|long term|expect\w*|anticipat\w+|outlook|priorit\w+|plans? to|aim\w* to|guidance|way forward)\b", re.I)


def _stated_outlook(run: Run, doc: dict, limit: int = 3) -> list[dict]:
    """The lines in the report that look ahead: what management expects, plans or prioritises. Scored by how many distinct outlook words a line
    uses (at least two, one of them forward-looking), so a stray 'challenges' in a risk table is not taken for an outlook. Quoted, never rephrased."""
    from app.services import store
    scored = []
    for page, text in store.pages(doc["id"]).items():
        for line in text.split("\n"):
            line = line.strip()
            if not (45 <= len(line) <= 280) or line.count("|") > 1 or line.isupper() or re.search(r"\d[\d,]{4,}", line):
                continue
            words = {m.group(0).lower()[:6] for m in OUTLOOK_LINE.finditer(line)}
            if len(words) >= 2 and FORWARD_CUE.search(line):
                scored.append((-len(words), page, line))
    out, seen = [], set()
    for _, page, line in sorted(scored):
        if line in seen:
            continue
        seen.add(line)
        clean = line.replace("`", "'")
        sid = run.cite(doc, page, clean, "passage")
        out.append(_finding(run, "summary", doc, f"On page {page} the report states: `{clean}` [{sid}]", [sid]))
        if len(out) >= limit:
            break
    return out


def _watch_items(run: Run, doc: dict) -> tuple[list[dict], list[dict]]:
    f, lab = run.facts[doc["id"]], facts.label(doc)
    moves = []
    for name, hb, kind in WATCH:
        m = guard._measure(f, name)
        if not m or m["prev"] is None or comparison_agent._tie(m["cur"], m["prev"], kind):
            continue
        d = m["cur"] - m["prev"]
        moves.append(((d > 0) == hb, abs(d) / max(abs(m["prev"]), 1e-9), name, m, d))
    watch, strong = [], []
    for improved, size, name, m, d in sorted(moves, key=lambda x: -x[1]):
        sids = research_agent._cite_measure(run, doc, m)
        if not sids:
            continue
        delta = f"{d:+.1f} points" if m["kind"] == "pct" else f"{d:+.2f}x"
        word = "strengthened" if improved else "weakened"
        text = f"{m['label']} {word} from {research_agent._show(m, m['prev'])} to {research_agent._show(m, m['cur'])} ({delta}) at {lab}." + "".join(f" [{i}]" for i in sids)
        (strong if improved else watch).append(_finding(run, "summary", doc, text, sids))
    return watch[:4], strong[:3]


def _track_record(run: Run, doc: dict) -> list[dict]:
    out = []
    for key, label in (("revenue", "Revenue"), ("net_profit", "Net profit")):
        t = run.facts[doc["id"]]["trends"].get(key)
        if not t or t["kind"] != "table" or len(t["points"]) < 3:
            continue
        g = research_agent._cagr(t["points"])
        if g is None:
            continue
        sid = run.cite(doc, t["page"], t["quote"], "trend")
        first, last = t["points"][0], t["points"][-1]
        out.append(_finding(run, "summary", doc, f"{label} at {facts.label(doc)} moved from {facts.fmt_num(first['value'])} in {first['label']} to {facts.fmt_num(last['value'])} in "
                            f"{last['label']}, a compound annual rate of {g:.1f}% over the years shown. [{sid}]", [sid]))
    return out


def outlook(run: Run) -> dict:
    blocks = []
    for doc in run.docs:
        lab = facts.label(doc)
        stated = _stated_outlook(run, doc)
        watch, strong = _watch_items(run, doc) if facts.has_figures(doc) else ([], [])
        record = _track_record(run, doc) if facts.has_figures(doc) else []
        open_flags = []
        if facts.has_flags(doc):
            for x in [x for x in run.facts[doc["id"]]["flags"] if x["severity"] == "high" and x["page"]][:2]:
                sid = run.cite(doc, x["page"], _first_row(x["quote"]) or x["description"], "red_flag")
                open_flags.append(_finding(run, "summary", doc, f"Open red flag to monitor at {lab}: {x['description']} [{sid}]", [sid]))
        empty = None
        if not stated:
            empty = f"The text of {lab} contains no clear statement of outlook or priorities that the search could find."
            _finding(run, "summary", doc, empty, [], exempt=empty)
        pack = lambda items: [{"text": i["text"], "source_ids": i["source_ids"]} for i in items]
        blocks.append({"document_id": doc["id"], "heading": lab, "stated": pack(stated), "stated_empty": empty, "watch": pack(watch + open_flags),
                       "strengths": pack(strong), "track_record": pack(record)})
    _finding(run, "summary", None, OUTLOOK_NOTE, [], exempt=OUTLOOK_NOTE)
    return {"id": "outlook", "title": "Outlook", "blocks": blocks, "note": OUTLOOK_NOTE}


# ---------------------------------------------------------------- completeness and build
def completeness(rep: dict) -> dict:
    """Which parts of the report are present and filled. 'complete' means every applicable section has content for every company."""
    by = {s["id"]: s for s in rep["sections"]}
    out, ok = {}, True
    for st in rep["structure"]:
        sec = by.get(st["id"])
        if st["id"] == "references":
            n, applicable = len(rep["sources"]), True
        elif sec is None:
            n, applicable = 0, True
        elif st["id"] == "executive_summary":
            n, applicable = sum(len(b["items"]) for b in sec["blocks"] if b["type"] == "company"), True
        elif st["id"] == "key_financials":
            n, applicable = sum(len(t["statement_lines"]) + len(t["ratios"]) for t in sec["tables"]), True
        elif st["id"] == "red_flags":
            n, applicable = sum(1 for b in sec["blocks"] if b["available"]), True
        elif st["id"] == "company_comparison":
            applicable = sec.get("applicable", False)
            n = sum(len(s["rows"]) for s in sec.get("sections", [])) if applicable else 0
        else:
            n, applicable = sum(len(b["stated"]) + len(b["watch"]) + len(b["strengths"]) + len(b["track_record"]) for b in sec["blocks"]), True
        out[st["id"]] = {"title": st["title"], "applicable": applicable, "items": n, "filled": (n > 0) if applicable else None}
        ok = ok and (not applicable or n > 0)
    return {"sections": out, "complete": ok}


def build(doc_ids: list[int], title: str | None = None, ai_polish: bool = False) -> dict:
    doc_ids = list(dict.fromkeys(doc_ids))
    docs = facts.analysed_documents(doc_ids)
    if not docs:
        raise ValueError("Choose at least one indexed document")
    if len(docs) > 6:
        raise ValueError("A report can cover up to six documents")
    run = Run(docs)
    names = ", ".join(facts.label(d) for d in docs)
    cmp_ = compare(run)
    es = executive_summary(run, ai_polish and llm.enabled(), cmp_)
    kf = key_financials(run, cmp_)
    rf = red_flags(run)
    cc = company_comparison(run, cmp_)
    ol = outlook(run)
    # every sentence in the report goes through the same grounding check as a chat answer
    sentences = []
    for b in es["blocks"]:
        sentences += [b["prose"]["text"]] if b.get("prose") else [i["text"] for i in b["items"]]
    for b in rf["blocks"]:
        sentences += [i["text"] for i in b["summary"] + b["auditor"]]
    if cc.get("applicable"):
        sentences += [i["text"] for i in cc["insights"]]
    for b in ol["blocks"]:
        sentences += [i["text"] for i in b["stated"] + b["watch"] + b["strengths"] + b["track_record"]]
        if b["stated_empty"]:
            sentences.append(b["stated_empty"])
    sentences.append(OUTLOOK_NOTE)
    check = _check(run, "\n".join(f"- {s}" for s in sentences))
    used = {s for b in es["blocks"] for i in (b.get("items") or []) for s in i["source_ids"]}
    for t in kf["tables"]:
        for r in t["statement_lines"] + t["ratios"]:
            used |= set(r["source_ids"])
    for b in es["blocks"]:
        if b.get("prose"):
            used |= set(b["prose"]["source_ids"])
    for b in rf["blocks"]:
        used |= {s for r in b["rows"] for s in r["source_ids"]} | {s for i in b["summary"] + b["auditor"] for s in i["source_ids"]}
    for b in ol["blocks"]:
        used |= {s for i in b["stated"] + b["watch"] + b["strengths"] + b["track_record"] for s in i["source_ids"]}
    if cc.get("applicable"):
        used |= {s for i in cc["insights"] for s in i["source_ids"]}
        used |= {c["source_id"] for s in cc["sections"] for r in s["rows"] for c in r["cells"] if c["source_id"]}
    if kf["side_by_side"]:
        used |= {c["source_id"] for s in kf["side_by_side"]["sections"] for r in s["rows"] for c in r["cells"] if c["source_id"]}
    sources = [s for s in run.book.items if s["id"] in used]
    # every table row must point at a source that exists in the reference list
    valid = {s["id"] for s in sources}
    table_rows = [r for t in kf["tables"] for r in t["statement_lines"] + t["ratios"]] + [r for b in rf["blocks"] for r in b["rows"]]
    cited_rows = sum(1 for r in table_rows if r["source_ids"] and set(r["source_ids"]) <= valid)
    warnings = list(dict.fromkeys(es.get("warnings", []) + kf["warnings"] + (cc.get("warnings", []) if cc.get("applicable") else [])))
    unready = [facts.label(d) for d in docs if not (facts.has_figures(d) and facts.has_flags(d))]
    if unready:
        warnings.append("Analysis has not finished for " + ", ".join(unready) + "; the report may be incomplete.")
    rep = {"title": (title or "").strip()[:120] or f"Financial research report: {names}", "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
           "documents": [{"id": d["id"], "label": facts.label(d), "filename": d["filename"]} for d in docs], "structure": STRUCTURE,
           "sections": [es, kf, rf, cc, ol], "sources": sources, "warnings": warnings, "disclaimer": DISCLAIMER,
           "verification": {"passed": check["passed"] and cited_rows == len(table_rows), "sentences": check["sentences"], "cited_sentences": check["cited_sentences"],
                            "numbers_checked": check["numbers_checked"], "numbers_supported": check["numbers_supported"], "table_rows": len(table_rows),
                            "table_rows_cited": cited_rows, "issues": check["issues"] + ([] if cited_rows == len(table_rows) else [f"{len(table_rows) - cited_rows} table row(s) without a valid source"])},
           "ai_polished": bool(es["polished_documents"])}
    rep["completeness"] = completeness(rep)
    return rep


# ---------------------------------------------------------------- storage
def save(session_id: int, report: dict) -> int:
    return db.execute("INSERT INTO reports(session_id, title, doc_ids_json, report_json) VALUES (?,?,?,?)",
                      (session_id, report["title"], json.dumps([d["id"] for d in report["documents"]]), json.dumps(report)))


def load(report_id: int) -> dict | None:
    row = db.one("SELECT id, session_id, report_json, created_at FROM reports WHERE id=?", (report_id,))
    if not row:
        return None
    rep = json.loads(row["report_json"])
    rep["id"], rep["session_id"], rep["created_at"] = row["id"], row["session_id"], row["created_at"]
    return rep


def list_for_session(session_id: int) -> list[dict]:
    return db.rows("SELECT id, title, doc_ids_json, created_at FROM reports WHERE session_id=? ORDER BY id DESC", (session_id,))


# ---------------------------------------------------------------- export (renderers live in report_render / report_pdf)
from app.services.report_render import render_html, render_markdown  # noqa: E402,F401
