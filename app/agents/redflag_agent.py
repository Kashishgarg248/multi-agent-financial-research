"""Red Flag Agent: (1) rules on computed ratios, (2) multi-year trend rules, (3) strict phrase scan of the text.
Every flag keeps the page and the verbatim line(s) it is based on."""
import json

from app import db
from app.services import store, textflags
from app.services.redflag_rules import evaluate_rules

SEV = {"high": 0, "medium": 1, "low": 2}


def _rule_flags(doc_id: int) -> list[dict]:
    ratios = {(r["name"], r["period"]): r for r in db.rows("SELECT * FROM ratios WHERE document_id=?", (doc_id,))}
    metrics = {(m["metric"], m["period"]): m for m in db.rows(
        "SELECT * FROM metrics WHERE document_id=? AND confidence != 'low'", (doc_id,))}
    out = []
    for f in evaluate_rules(lambda n, p: ratios[(n, p)]["value"] if (n, p) in ratios else None):
        quotes, page = [], None
        for rk in f["ratios"]:
            for mk in json.loads(ratios[rk]["inputs_json"]):
                m = metrics.get(tuple(mk))
                if m:
                    quotes.append(f"[p.{m['page']}] {m['quote']}")
                    page = page or m["page"]
        out.append({"category": f["category"], "severity": f["severity"], "description": f["description"], "page": page,
                    "quote": " || ".join(dict.fromkeys(quotes)), "detected_by": "rule"})
    return out


def _series(doc_id: int) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in db.rows("SELECT metric, label, value, page, quote, kind FROM trends WHERE document_id=? ORDER BY metric, ord", (doc_id,)):
        s = out.setdefault(r["metric"], {"labels": [], "values": [], "page": r["page"], "quote": r["quote"], "kind": r["kind"]})
        s["labels"].append(r["label"])
        s["values"].append(r["value"])
    return out


def _trend_flags(doc_id: int) -> list[dict]:
    """Sustained declines over several years, from multi-year summary tables (and the computed margin series)."""
    out, series = [], _series(doc_id)

    def falling(vs, n):
        tail = vs[-n:]
        return len(tail) == n and all(a is not None and b is not None and b < a for a, b in zip(tail, tail[1:]))

    def evidence(s):
        return (f"[p.{s['page']}] {s['quote']}" if s["page"] else s["quote"]), s["page"]

    rules = [("revenue", 3, "sustained_revenue_decline", "medium", "Revenue fell in each of the last two years ({a} to {b})."),
             ("net_profit", 3, "sustained_profit_decline", "medium", "Net profit fell in each of the last two years ({a} to {b})."),
             ("net_margin_pct", 4, "sustained_margin_decline", "medium", "Net margin fell in each of the last three years ({a}% to {b}%).")]
    for metric, n, cat, sev, text in rules:
        s = series.get(metric)
        if s and s["kind"] in ("table", "computed") and len(s["values"]) >= n and falling(s["values"], n):
            quote, page = evidence(series["net_profit"] if metric == "net_margin_pct" and series.get("net_profit") else s)
            tail = s["values"][-n:]
            out.append({"category": cat, "severity": sev, "page": page, "quote": quote, "detected_by": "rule",
                        "description": text.format(a=f"{tail[0]:,.1f}".rstrip("0").rstrip("."), b=f"{tail[-1]:,.1f}".rstrip("0").rstrip("."))})
    return out


def run(doc_id: int) -> dict:
    flags = _rule_flags(doc_id) + _trend_flags(doc_id) + [{**f, "detected_by": "text"} for f in textflags.scan(store.pages(doc_id))]
    flags.sort(key=lambda f: SEV.get(f["severity"], 3))
    db.execute("DELETE FROM red_flags WHERE document_id=?", (doc_id,))
    with db.tx() as c:
        c.executemany("INSERT INTO red_flags(document_id, category, severity, description, page, quote, detected_by) VALUES (?,?,?,?,?,?,?)",
                      [(doc_id, f["category"], f["severity"], f["description"], f["page"], f["quote"], f["detected_by"]) for f in flags])
    return {"flags": len(flags), "high": sum(f["severity"] == "high" for f in flags), "rule": sum(f["detected_by"] == "rule" for f in flags),
            "text": sum(f["detected_by"] == "text" for f in flags)}
