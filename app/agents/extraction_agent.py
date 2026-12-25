"""Extraction Agent: key figures + revenue/profit trends + key performance numbers, each with page and verbatim row.
Ratios (including growth and CAGR) are calculated in Python from the figures that passed the sanity checks."""
import json

from app import db
from app.services import statements, store
from app.services.ratios import cagr, compute_ratios

_MARGIN_NEEDS = ("revenue", "net_profit")


def _trend_rows(doc_id: int, series: list[dict], figures: list[tuple]) -> tuple[list[tuple], list[dict]]:
    """Table series from multi-year summaries, two-point series from the statements, and a computed net-margin series."""
    rows, have = [], {s["metric"] for s in series}
    out = list(series)
    cur = {(f[1], f[2]): f for f in figures if f[7] != "low" and f[3] is not None}
    for metric in statements.TREND_METRICS:                          # fall back to latest vs previous year (two points)
        if metric in have or (metric, "current") not in cur or (metric, "previous") not in cur:
            continue
        c, p = cur[(metric, "current")], cur[(metric, "previous")]
        out.append({"metric": metric, "labels": ["Previous year", "Latest year"], "values": [p[3], c[3]], "unit": c[4], "page": c[5],
                    "quote": c[6], "basis": c[8], "kind": "two-point"})
    by = {s["metric"]: s for s in out}
    if all(m in by for m in _MARGIN_NEEDS):                          # computed net-margin series when both series share the same years
        r, n = by["revenue"], by["net_profit"]
        if r["labels"] == n["labels"] and r["unit"] == n["unit"] and all(v for v in r["values"]):
            out.append({"metric": "net_margin_pct", "labels": r["labels"], "values": [round(a / b * 100, 2) for a, b in zip(n["values"], r["values"])],
                        "unit": "%", "page": None, "quote": "computed: net_profit / revenue * 100", "basis": r["basis"], "kind": "computed"})
    for s in out:
        for i, (lab, val) in enumerate(zip(s["labels"], s["values"])):
            rows.append((doc_id, s["metric"], lab, i, val, s["unit"], s["page"], s["quote"], s.get("kind", "table")))
    return rows, out


def run(doc_id: int) -> dict:
    pages = store.pages(doc_id)
    res = statements.extract(pages)
    db.execute("DELETE FROM metrics WHERE document_id=?", (doc_id,))
    db.execute("DELETE FROM ratios WHERE document_id=?", (doc_id,))
    db.execute("DELETE FROM trends WHERE document_id=?", (doc_id,))
    rows = []
    for m in res["metrics"]:
        warning, conf = m["warning"], m["confidence"]
        if not statements.quote_contains(m["quote"], m["value"]):     # integrity: the number must be in its source line
            warning, conf = "The number could not be found in its source line.", "low"
        rows.append((doc_id, m["metric"], m["period"], m["value"], m["unit"], m["page"], m["quote"], conf, m["basis"], warning))
    with db.tx() as c:
        c.executemany("INSERT INTO metrics(document_id, metric, period, value, unit, page, quote, confidence, basis, warning) "
                      "VALUES (?,?,?,?,?,?,?,?,?,?)", rows)

    trend_rows, series = _trend_rows(doc_id, statements.extract_trends(pages), rows)
    with db.tx() as c:
        c.executemany("INSERT INTO trends(document_id, metric, label, ord, value, unit, page, quote, kind) VALUES (?,?,?,?,?,?,?,?,?)", trend_rows)

    usable = {(r[1], r[2]): {"value": r[3], "unit": r[4]} for r in rows if r[7] != "low" and r[3] is not None}
    ratios = compute_ratios(usable)
    for s in series:                                                 # multi-year growth: compound annual growth rate
        if s["kind"] == "table" and len(s["values"]) >= 3 and s["metric"] in ("revenue", "net_profit"):
            g = cagr(s["values"][0], s["values"][-1], len(s["values"]) - 1)
            if g is not None:
                ratios.append({"name": f"{s['metric']}_cagr_pct", "period": "current", "value": round(g, 4),
                               "formula": f"({s['metric']}_{s['labels'][-1]} / {s['metric']}_{s['labels'][0]})^(1/{len(s['values']) - 1}) - 1",
                               "inputs": [["trend", s["metric"]]]})
    with db.tx() as c:
        c.executemany("INSERT INTO ratios(document_id, name, period, value, formula, inputs_json) VALUES (?,?,?,?,?,?)",
                      [(doc_id, r["name"], r["period"], r["value"], r["formula"], json.dumps(r["inputs"])) for r in ratios])
    cur_rows = [r for r in rows if r[2] == "current"]
    found_core = [m for m in statements.CORE if any(r[1] == m for r in cur_rows)]
    return {"metrics_found": len(cur_rows), "core_found": len(found_core), "core_total": len(statements.CORE),
            "missing_core": [m for m in statements.CORE if m not in found_core],
            "confidence": {k: sum(1 for r in rows if r[7] == k) for k in ("high", "medium", "low")},
            "warnings": sum(1 for r in cur_rows if r[9]), "ratios": len(ratios),
            "trend_series": sum(1 for s in series if s["kind"] == "table"), "trend_points": len(trend_rows),
            "statement_pages": res["statement_pages"]}
