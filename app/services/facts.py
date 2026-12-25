"""Read-only access to everything the Extraction and Red Flag agents stored, with the source (page + verbatim row) attached.

The Research, Comparison and Report agents never read numbers from anywhere else, so every figure they show is traceable
to a page of an indexed document. Amounts are converted to a common scale only when the currency matches; a ratio
(percent or x) is always comparable."""
import json
import re

from app import db
from app.services import statements

# ---------------------------------------------------------------- units
# 1 crore = 10 million, 1 lakh = 0.1 million, 1 billion = 1000 million, 1 thousand = 0.001 million
SCALE_TO_MILLION = {"crore": 10.0, "lakh": 0.1, "million": 1.0, "billion": 1000.0, "thousand": 0.001}
CURRENCY_NAME = {"inr": "INR", "usd": "USD", "eur": "EUR"}


def parse_unit(unit: str | None) -> tuple[str | None, str | None]:
    """'inr crore' -> ('inr', 'crore'); 'inr per share' -> ('inr', 'per share'); None -> (None, None)."""
    if not unit:
        return None, None
    parts = unit.lower().split()
    if "per" in parts:
        return (parts[0] if parts[0] in CURRENCY_NAME else None), "per share"
    if len(parts) == 1:
        return (None, parts[0]) if parts[0] in SCALE_TO_MILLION else (parts[0], None)
    return parts[0], parts[1]


def to_millions(value: float | None, unit: str | None) -> tuple[float | None, str | None]:
    """Converts an amount to millions of its currency. Returns (value, currency) or (None, currency) when the scale is unknown."""
    cur, scale = parse_unit(unit)
    if value is None or scale not in SCALE_TO_MILLION:
        return None, cur
    return value * SCALE_TO_MILLION[scale], cur


def fmt_num(v: float | None) -> str:
    if v is None:
        return "-"
    return f"{v:,.2f}".rstrip("0").rstrip(".")


def fmt_amount(v: float | None, unit: str | None) -> str:
    return f"{fmt_num(v)} {unit or ''}".strip() if v is not None else "-"


# ---------------------------------------------------------------- ratio labels (shared by every agent)
RATIO_INFO = {   # name: (label, kind, higher_is_better)   kind: pct | x | amount
    "revenue_growth_pct": ("Revenue growth", "pct", True), "net_profit_growth_pct": ("Net profit growth", "pct", True),
    "net_margin_pct": ("Net margin", "pct", True), "operating_margin_pct": ("Operating (EBIT) margin", "pct", True),
    "roe_pct": ("Return on equity", "pct", True), "roa_pct": ("Return on assets", "pct", True),
    "current_ratio": ("Current ratio", "x", True), "debt_to_equity": ("Debt to equity", "x", False),
    "interest_coverage": ("Interest coverage", "x", True), "ocf_to_net_profit": ("Cash conversion (OCF / net profit)", "x", True),
    "revenue_cagr_pct": ("Revenue CAGR (multi-year)", "pct", True), "net_profit_cagr_pct": ("Net profit CAGR (multi-year)", "pct", True),
    "effective_tax_rate_pct": ("Effective tax rate", "pct", None), "contingent_to_equity_pct": ("Contingent liabilities / equity", "pct", False),
    "total_debt_growth_pct": ("Total borrowings growth", "pct", None), "free_cash_flow": ("Free cash flow", "amount", True),
    # derived at load time from stored statement lines (see DERIVED), so every agent can use them
    "equity_ratio_pct": ("Equity ratio (equity / assets)", "pct", True), "debt_to_assets_pct": ("Borrowings / total assets", "pct", False),
    "cash_to_assets_pct": ("Cash / total assets", "pct", None), "asset_turnover": ("Asset turnover (revenue / assets)", "x", True),
}
# name: (numerator metric, denominator metric, multiplier). Only built when both lines exist in the same unit and are trusted.
DERIVED = {"equity_ratio_pct": ("total_equity", "total_assets", 100.0), "debt_to_assets_pct": ("borrowings_total", "total_assets", 100.0),
           "cash_to_assets_pct": ("cash", "total_assets", 100.0), "asset_turnover": ("revenue", "total_assets", 1.0)}
# amounts that make sense side by side (absolute size), and whether bigger is better
AMOUNT_METRICS = [("revenue", True), ("profit_before_tax", True), ("net_profit", True), ("operating_cash_flow", True),
                  ("total_assets", None), ("total_equity", True), ("cash", None)]
PER_SHARE = {"eps", "dividend_per_share"}


def fmt_ratio(name: str, v: float | None) -> str:
    if v is None:
        return "-"
    kind = RATIO_INFO.get(name, ("", "amount", None))[1]
    return f"{v:.1f}%" if kind == "pct" else f"{v:.2f}x" if kind == "x" else fmt_num(v)


def label(d: dict) -> str:
    return f"{d.get('company') or d.get('filename') or 'Document'} {d.get('fiscal_year') or ''}".strip()


# ---------------------------------------------------------------- loading
def load(doc_id: int) -> dict:
    """Everything stored for one document: {metrics, ratios, trends, flags, ok}. Low-confidence figures are kept but marked."""
    metrics: dict[tuple, dict] = {}
    for m in db.rows("SELECT metric, period, value, unit, page, quote, confidence, basis, warning FROM metrics WHERE document_id=? ORDER BY id", (doc_id,)):
        metrics[(m["metric"], m["period"])] = m
    ratios: dict[tuple, dict] = {}
    for r in db.rows("SELECT name, period, value, formula, inputs_json FROM ratios WHERE document_id=? ORDER BY id", (doc_id,)):
        r["inputs"] = json.loads(r.pop("inputs_json") or "[]")
        ratios[(r["name"], r["period"])] = r
    for period in ("current", "previous"):       # total borrowings = non-current + current, cited from both rows
        nc, cu = metrics.get(("borrowings_noncurrent", period)), metrics.get(("borrowings_current", period))
        if ("borrowings_total", period) not in metrics and nc and cu and nc["value"] is not None and cu["value"] is not None \
                and nc["unit"] == cu["unit"] and nc["confidence"] != "low" and cu["confidence"] != "low":
            metrics[("borrowings_total", period)] = {
                "metric": "borrowings_total", "period": period, "value": nc["value"] + cu["value"], "unit": nc["unit"], "page": nc["page"],
                "quote": f"{nc['quote']} || [p.{cu['page']}] {cu['quote']}", "confidence": "high", "basis": nc["basis"], "warning": None, "derived": True}
    for name, (num, den, mult) in DERIVED.items():
        for period in ("current", "previous"):
            a, b = metrics.get((num, period)), metrics.get((den, period))
            if a and b and a["value"] is not None and b["value"] and a["confidence"] != "low" and b["confidence"] != "low" and a["unit"] == b["unit"]:
                ratios[(name, period)] = {"name": name, "period": period, "value": a["value"] / b["value"] * mult,
                                          "formula": f"{num} / {den}" + (" * 100" if mult == 100.0 else ""), "inputs": [[num, period], [den, period]]}
    trends: dict[str, dict] = {}
    for t in db.rows("SELECT metric, label, ord, value, unit, page, quote, kind FROM trends WHERE document_id=? ORDER BY metric, ord", (doc_id,)):
        s = trends.setdefault(t["metric"], {"metric": t["metric"], "unit": t["unit"], "page": t["page"], "quote": t["quote"], "kind": t["kind"], "points": []})
        s["points"].append({"label": t["label"], "value": t["value"]})
    flags = db.rows("SELECT category, severity, description, page, quote, detected_by FROM red_flags WHERE document_id=? "
                    "ORDER BY CASE severity WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, id", (doc_id,))
    return {"metrics": metrics, "ratios": ratios, "trends": trends, "flags": flags}


def usable_metric(facts: dict, name: str, period: str = "current") -> dict | None:
    m = facts["metrics"].get((name, period))
    return m if m and m["value"] is not None and m["confidence"] != "low" else None


def ratio_source(facts: dict, ratio_name: str, period: str = "current") -> tuple[int | None, str]:
    """Page and verbatim rows of the figures a ratio was calculated from."""
    r = facts["ratios"].get((ratio_name, period))
    if not r:
        return None, ""
    page, quotes = None, []
    for key in r["inputs"]:
        m = facts["metrics"].get(tuple(key))
        if m and m["quote"]:
            page = page or m["page"]
            quotes.append(f"[p.{m['page']}] {m['quote']}")
    return page, " || ".join(dict.fromkeys(quotes))


ANALYSED = ("done", "partial")


def agents_ok(doc_id: int, status: str | None) -> dict:
    """Which analysis agents finished for a document: {'extraction': bool, 'red_flag': bool}. A 'done' document has both; a 'partial' one
    only what its latest agent runs completed, so 'no red flags' is never read out of a red-flag run that did not happen."""
    if status == "done":
        return {"extraction": True, "red_flag": True}
    if status != "partial":
        return {"extraction": False, "red_flag": False}
    ok = {r["agent"]: r["status"] == "done" for r in db.rows(
        "SELECT agent, status FROM agent_runs WHERE document_id=? AND id IN (SELECT MAX(id) FROM agent_runs WHERE document_id=? GROUP BY agent)", (doc_id, doc_id))}
    return {"extraction": ok.get("extraction", False), "red_flag": ok.get("red_flag", False)}


def has_figures(d: dict) -> bool:
    return bool((d.get("agents_ok") or agents_ok(d["id"], d.get("analysis_status")))["extraction"])


def has_flags(d: dict) -> bool:
    return bool((d.get("agents_ok") or agents_ok(d["id"], d.get("analysis_status")))["red_flag"])


def analysed_documents(doc_ids: list[int]) -> list[dict]:
    """Document rows (with company name) for the ids that are indexed, in the order given."""
    if not doc_ids:
        return []
    marks = ",".join("?" * len(doc_ids))
    found = {d["id"]: d for d in db.rows(
        "SELECT d.id, d.filename, d.fiscal_year, d.status, d.analysis_status, d.is_seed, c.name AS company "
        f"FROM documents d LEFT JOIN companies c ON c.id=d.company_id WHERE d.id IN ({marks})", tuple(doc_ids))}
    out = [found[i] for i in doc_ids if i in found and found[i]["status"] == "indexed"]
    for d in out:
        d["agents_ok"] = agents_ok(d["id"], d["analysis_status"])
    return out


METRIC_LABEL = statements.LABELS
_NUM_CLEAN = re.compile(r"(?<=\d),(?=\d)")


def number_in_text(value: float, text: str) -> bool:
    """True when `value` appears in `text` as printed (thousands separators ignored, compared to 2 decimals)."""
    hay = _NUM_CLEAN.sub("", text or "")
    target = round(abs(value), 2)
    for tok in re.findall(r"\d+(?:\.\d+)?", hay):
        if round(float(tok), 2) == target:
            return True
    return False
