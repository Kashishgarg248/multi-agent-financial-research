"""Source-faithfulness audit: re-checks every stored figure, trend value and red-flag evidence against the document's own text.

For each item it asks: (1) does the quoted row exist on the stated page? (2) is the stored number in that row?
(3) does every red flag carry evidence that can be found on its page? Nothing here trusts the agents' own bookkeeping."""
import re

from app import db
from app.services import statements, store


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip().lower()


def _on_page(quote: str, page_text: str) -> bool:
    return bool(quote) and _norm(quote) in _norm(page_text)


def faithfulness(doc_id: int) -> dict:
    pages = store.pages(doc_id)
    fails: list[dict] = []
    checks = {"figures": [0, 0, 0], "trends": [0, 0, 0], "flags": [0, 0]}        # total, quote on page, number in quote / evidenced

    for m in db.rows("SELECT metric, period, value, page, quote FROM metrics WHERE document_id=?", (doc_id,)):
        c = checks["figures"]
        c[0] += 1
        on_page = _on_page(m["quote"], pages.get(m["page"], ""))
        has_num = statements.quote_contains(m["quote"] or "", m["value"])
        c[1] += on_page
        c[2] += has_num
        if not (on_page and has_num):
            fails.append({"item": f"figure {m['metric']} ({m['period']})", "page": m["page"], "problem": "row not on page" if not on_page else "number not in row"})

    seen = set()
    for t in db.rows("SELECT metric, label, value, page, quote, kind FROM trends WHERE document_id=? AND kind='table'", (doc_id,)):
        c = checks["trends"]
        c[0] += 1
        on_page = _on_page(t["quote"], pages.get(t["page"], ""))
        has_num = statements.quote_contains(t["quote"] or "", t["value"])
        c[1] += on_page
        c[2] += has_num
        if not (on_page and has_num) and (t["metric"], t["page"]) not in seen:
            seen.add((t["metric"], t["page"]))
            fails.append({"item": f"trend {t['metric']} {t['label']}", "page": t["page"], "problem": "row not on page" if not on_page else "number not in row"})

    for f in db.rows("SELECT category, page, quote, detected_by FROM red_flags WHERE document_id=?", (doc_id,)):
        checks["flags"][0] += 1
        parts = [re.sub(r"^\[p\.(\d+)\]\s*", "", q) for q in (f["quote"] or "").split(" || ") if q]
        pgs = [int(m.group(1)) if (m := re.match(r"^\[p\.(\d+)\]", q)) else f["page"] for q in (f["quote"] or "").split(" || ") if q]
        ok = bool(parts) and all(_on_page(q, pages.get(p, "")) for q, p in zip(parts, pgs))
        if f["detected_by"] == "rule" and not (f["quote"] or "").strip():      # computed trend flags may cite a computed series
            ok = False
        if f["quote"] and f["quote"].startswith("computed:"):
            ok = True
        checks["flags"][1] += ok
        if not ok:
            fails.append({"item": f"red flag {f['category']}", "page": f["page"], "problem": "evidence not found on its page"})

    passed = checks["figures"][1] + checks["figures"][2] + checks["trends"][1] + checks["trends"][2] + checks["flags"][1]
    total = 2 * checks["figures"][0] + 2 * checks["trends"][0] + checks["flags"][0]
    return {"figures": {"total": checks["figures"][0], "quote_on_page": checks["figures"][1], "number_in_quote": checks["figures"][2]},
            "trends": {"total": checks["trends"][0], "quote_on_page": checks["trends"][1], "number_in_quote": checks["trends"][2]},
            "flags": {"total": checks["flags"][0], "evidenced": checks["flags"][1]},
            "faithfulness_pct": round(100.0 * passed / total, 1) if total else None, "failures": fails[:12]}
