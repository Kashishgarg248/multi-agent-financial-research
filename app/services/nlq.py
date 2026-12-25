"""Understanding a finance question without an AI service: splitting multi-part questions, spotting companies, years,
metrics, ratios and the kind of answer wanted. Deliberately rule-based so it works offline and behaves predictably."""
import re

COMPARE_RE = re.compile(r"\b(compare|comparison|versus|vs\.?|against|benchmark\w*|side[- ]by[- ]side|better|worse|stronger|weaker|higher than|lower than|"
                        r"outperform\w*|which (?:company|one|firm)|who has (?:the )?(?:higher|lower|more|less|best|worst)|difference between|rank)\b", re.I)
FLAG_RE = re.compile(r"\b(red flags?|risks?|risky|anomal\w+|warning signs?|concerns?|worr\w+|trouble|distress|irregularit\w+|qualified|going concern|"
                     r"emphasis of matter|restate\w*|auditor\w*|audit opinion)\b", re.I)
TREND_RE = re.compile(r"\b(trend|over the years|history|historical|cagr|five[- ]year|5[- ]year|ten[- ]year|multi[- ]year|growth over|trajectory|"
                      r"over time|year[- ]on[- ]year|yoy)\b", re.I)
OVERVIEW_RE = re.compile(r"\b(overview|summar\w+|key (?:financials?|figures|numbers|metrics)|how (?:is|are|did) .* (?:doing|perform\w*)|"
                         r"financial (?:health|position|performance)|snapshot|highlights)\b", re.I)
EXPLAIN_RE = re.compile(r"\b(why|explain|reason|cause|because|driv\w+|behind)\b", re.I)
PREV_RE = re.compile(r"\b(previous year|prior year|last year|year before|preceding year)\b", re.I)

RATIO_WORDS = [
    ("operating margin", "operating_margin_pct"), ("ebit margin", "operating_margin_pct"), ("operating profit margin", "operating_margin_pct"),
    ("net margin", "net_margin_pct"), ("profit margin", "net_margin_pct"), ("net profit margin", "net_margin_pct"),
    ("debt to equity", "debt_to_equity"), ("debt-to-equity", "debt_to_equity"), ("d/e", "debt_to_equity"), ("gearing", "debt_to_equity"),
    ("current ratio", "current_ratio"), ("return on equity", "roe_pct"), ("roe", "roe_pct"), ("return on assets", "roa_pct"), ("roa", "roa_pct"),
    ("interest coverage", "interest_coverage"), ("interest cover", "interest_coverage"), ("free cash flow", "free_cash_flow"), ("fcf", "free_cash_flow"),
    ("revenue growth", "revenue_growth_pct"), ("sales growth", "revenue_growth_pct"), ("growth in revenue", "revenue_growth_pct"),
    ("revenue cagr", "revenue_cagr_pct"), ("cagr", "revenue_cagr_pct"), ("profit growth", "net_profit_growth_pct"), ("growth in profit", "net_profit_growth_pct"),
    ("net profit growth", "net_profit_growth_pct"), ("earnings growth", "net_profit_growth_pct"),
    ("cash conversion", "ocf_to_net_profit"), ("effective tax rate", "effective_tax_rate_pct"), ("tax rate", "effective_tax_rate_pct"),
    ("contingent liabilities to equity", "contingent_to_equity_pct"),
    ("equity ratio", "equity_ratio_pct"), ("equity to assets", "equity_ratio_pct"), ("debt to assets", "debt_to_assets_pct"), ("debt-to-assets", "debt_to_assets_pct"),
    ("borrowings to assets", "debt_to_assets_pct"), ("cash to assets", "cash_to_assets_pct"), ("asset turnover", "asset_turnover"), ("asset turn", "asset_turnover"),
]
# broad words that stand for several ratios
GROUPS = [
    (r"\bmargins?\b", ["net_margin_pct", "operating_margin_pct"]), (r"\bprofitabilit\w+", ["net_margin_pct", "operating_margin_pct", "roe_pct", "roa_pct"]),
    (r"\breturns?\b", ["roe_pct", "roa_pct"]), (r"\bleverage\b|\bindebted\w*", ["debt_to_equity"]), (r"\bliquidity\b", ["current_ratio"]),
    (r"\bgrowth\b", ["revenue_growth_pct", "net_profit_growth_pct"]), (r"\bsolvency\b", ["debt_to_equity", "interest_coverage"]),
]
METRIC_WORDS = [
    ("profit before tax", ["profit_before_tax"]), ("pbt", ["profit_before_tax"]), ("profit after tax", ["net_profit"]), ("pat", ["net_profit"]),
    ("profit for the year", ["net_profit"]), ("net profit", ["net_profit"]), ("net income", ["net_profit"]), ("net earnings", ["net_profit"]),
    ("revenue", ["revenue"]), ("net sales", ["revenue"]), ("turnover", ["revenue"]), ("sales", ["revenue"]), ("top line", ["revenue"]),
    ("finance cost", ["interest_expense"]), ("interest expense", ["interest_expense"]), ("interest cost", ["interest_expense"]),
    ("total assets", ["total_assets"]), ("total equity", ["total_equity"]), ("shareholders' equity", ["total_equity"]), ("net worth", ["total_equity"]),
    ("current assets", ["current_assets"]), ("current liabilities", ["current_liabilities"]),
    ("total borrowings", ["borrowings_total"]), ("total debt", ["borrowings_total"]), ("borrowings", ["borrowings_total", "borrowings_noncurrent", "borrowings_current"]),
    ("debt", ["borrowings_total"]), ("operating cash flow", ["operating_cash_flow"]), ("cash flow from operat", ["operating_cash_flow"]), ("cash from operations", ["operating_cash_flow"]),
    ("capex", ["capex"]), ("capital expenditure", ["capex"]), ("earnings per share", ["eps"]), ("eps", ["eps"]), ("dividend", ["dividend_per_share"]),
    ("contingent liabilit", ["contingent_liabilities"]), ("cash and cash equivalents", ["cash"]), ("cash flow", ["operating_cash_flow"]), ("cash", ["cash"]), ("cash balance", ["cash"]), ("cash position", ["cash"]),
    ("profit", ["net_profit"]), ("earnings", ["net_profit"]), ("total income", ["revenue"]),
]
OVERVIEW_KEYS = ["revenue", "net_profit", "total_assets", "total_equity", "borrowings_total", "operating_cash_flow"]
OVERVIEW_RATIOS = ["net_margin_pct", "operating_margin_pct", "debt_to_equity", "current_ratio"]
# A ratio's metric key for the multi-year series
TREND_KEY = {"revenue_growth_pct": "revenue", "revenue_cagr_pct": "revenue", "net_profit_growth_pct": "net_profit", "net_margin_pct": "net_margin_pct"}

_Q_START = r"(?:what|how|why|which|who|when|where|does|did|do|is|are|was|were|has|have|can|compare|list|show|give|tell|explain|summari[sz]e|describe|find|identify|rank|calculate|will|would|should|could|shall|may)"
_SPLIT_AND = re.compile(rf"\s*(?:,\s*)?\b(?:and|also|then|plus|as well as)\b\s+(?=(?:also\s+)?{_Q_START}\b)", re.I)
_ENUM = re.compile(r"(?:^|\s)(?:\(?\d{1,2}[.)]|\(?[a-e]\))\s+")
_HAS_VERB_NEED = re.compile(rf"\b{_Q_START}\b", re.I)


def split_questions(text: str, limit: int = 5) -> list[str]:
    """'What is Alpha's revenue and how does it compare with Beta? Also list the red flags.' -> three sub-questions.
    Two metrics joined by 'and' ('revenue and net profit') stay together: they are one lookup."""
    text = re.sub(r"\s+", " ", (text or "").strip())
    if not text:
        return []
    parts = [p.strip() for p in _ENUM.split(text) if p.strip()] if _ENUM.search(text) else [text]
    out: list[str] = []
    for part in parts:
        for sent in re.split(r"(?<=[?!;])\s+|(?<=\.)\s+(?=[A-Z])", part):
            sent = sent.strip(" ;")
            if not sent:
                continue
            for piece in _SPLIT_AND.split(sent):
                piece = piece.strip(" ,;")
                if piece:
                    out.append(piece)
    merged: list[str] = []
    for q in out:                       # a fragment without any question word belongs to the sentence before it
        if merged and len(q.split()) < 3 and not _HAS_VERB_NEED.search(q):
            merged[-1] = f"{merged[-1]} {q}"
        else:
            merged.append(q)
    return [q if q.endswith(("?", ".")) else q + "?" for q in merged][:limit] or [text]


def intent(q: str, n_scope: int) -> str:
    m = q.lower()
    if COMPARE_RE.search(m) and n_scope >= 2:
        return "compare"
    if FLAG_RE.search(m):
        return "flags"
    if OVERVIEW_RE.search(m) and not match_ratios(m) and not match_metrics(m)[0]:
        return "overview"
    if TREND_RE.search(m):
        return "trend"
    if match_ratios(m):
        return "ratio"
    if match_metrics(m)[0]:
        return "metric"
    return "text"


def match_ratios(m: str) -> list[str]:
    m = m.lower()
    out = [r for w, r in RATIO_WORDS if re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", m)]
    if not out:
        for rx, rs in GROUPS:
            if re.search(rx, m):
                out += rs
                break
    return list(dict.fromkeys(out))


def strip_ratio_phrases(q: str) -> str:
    """The question without its ratio names, so 'debt' inside 'debt to equity' is not also read as a request for borrowings."""
    out = q.lower()
    for w, _ in sorted(RATIO_WORDS, key=lambda x: -len(x[0])):
        out = re.sub(rf"(?<![a-z]){re.escape(w)}(?![a-z])", " ", out)
    for rx, _ in GROUPS:
        out = re.sub(rx, " ", out)
    return out


def match_metrics(m: str) -> tuple[list[str], list[str]]:
    """(metric keys, the words that matched). Longer phrases win ('profit before tax' is not also 'profit')."""
    m = m.lower()
    found, taken = [], m
    for w, ks in sorted(METRIC_WORDS, key=lambda x: -len(x[0])):
        hit = re.search(rf"(?<![a-z]){re.escape(w)}", taken)
        if hit:
            found.append((hit.start(), w, ks))
            taken = re.sub(rf"(?<![a-z]){re.escape(w)}", " ", taken)
    found.sort(key=lambda x: x[0])                       # answer in the order the person asked
    keys = [k for _, _, ks in found for k in ks]
    return list(dict.fromkeys(keys)), [w for _, w, _ in found]


def companies_in(q: str, docs: list[dict]) -> list[dict]:
    m = q.lower()
    return [d for d in docs if d.get("company") and re.search(rf"(?<![a-z0-9]){re.escape(d['company'].lower())}(?![a-z0-9])", m)]


def years_in(q: str, docs: list[dict]) -> list[dict]:
    """Documents whose fiscal-year label appears in the question ('FY2025', '2025', 'FY25')."""
    m = q.lower().replace(" ", "")
    hit = []
    for d in docs:
        fy = (d.get("fiscal_year") or "").lower().replace(" ", "")
        if len(fy) >= 4 and fy in m:
            hit.append(d)
            continue
        digits = re.findall(r"\d{2,4}", fy)
        if digits and any(re.search(rf"(?:fy|20|'|-)?{re.escape(x[-2:])}\b", m) and re.search(r"fy|20\d\d", m) and x in m for x in digits):
            hit.append(d)
    return hit


def wants_previous(q: str) -> bool:
    return bool(PREV_RE.search(q))


def resolve_followup(q: str, history: list[dict]) -> str:
    """'And what about last year?' borrows the subject of the previous user question."""
    prev = next((h.get("text", "") for h in reversed(history or []) if h.get("role") == "user"), "")
    short = len(re.findall(r"[a-z0-9]{3,}", q.lower())) <= 4
    pron = re.search(r"\b(it|its|that|those|them|they|this|these|same|their|there)\b|^(?:and|also|what about|how about)\b", q.lower())
    if prev and (short or pron) and not (match_metrics(q)[0] and match_ratios(q)) and prev != q:
        return f"{prev.rstrip('?. ')} — {q}"
    return q
