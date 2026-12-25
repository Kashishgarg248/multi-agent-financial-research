"""Deterministic extraction of key figures from financial-statement rows.

How it works (no AI, no compiled code, every result is traceable):
  1. Each page is classified (income statement / balance sheet / cash flow, consolidated or standalone).
  2. Every table row ("Revenue from operations | 22 | 1,53,670 | 1,46,767") is parsed into a label and its numbers.
  3. A row becomes a candidate for a metric when its label matches that metric's patterns exactly.
  4. Candidates are scored (right statement, consolidated, clean two-column layout...) and the best one wins.
  5. The unit ("Rs. in crore") and the column order (latest year first or last) are detected from the page.
  6. Sanity checks (e.g. current assets cannot exceed total assets) lower the confidence of suspicious figures.
The verbatim row and page number are kept for every figure so a human can check it."""
import re

# ---------------------------------------------------------------- metric definitions
CORE = ["revenue", "profit_before_tax", "net_profit", "interest_expense", "total_assets", "total_equity",
        "current_assets", "current_liabilities", "cash", "operating_cash_flow"]

METRICS = {
    "revenue": ("Revenue", "income", [r"(?:total )?revenues? from operations(?:, net)?", r"net sales", r"revenues? from contracts? with customers?", r"(?:total )?revenues?",
                                      r"(?:net )?turnover", r"sales", r"total income"]),
    "profit_before_tax": ("Profit before tax", "income", [r"profit(?:/\(loss\))? before (?:income )?tax(?:es)?", r"income before (?:income )?taxes"]),
    "net_profit": ("Net profit", "income", [r"profit(?:/\(loss\))? for the (?:year|period)", r"net profit(?:/\(loss\))?(?: for the (?:year|period))?",
                                           r"profit(?:/\(loss\))? after tax", r"net income"]),
    "interest_expense": ("Finance costs", "income", [r"finance costs?", r"interest expenses?", r"interest and finance charges"]),
    "operating_profit": ("Operating profit (EBIT)", "income", [r"operating profit", r"profit from operations", r"ebit", r"operating income"]),
    "total_assets": ("Total assets", "balance", [r"total assets"]),
    "total_equity": ("Total equity", "balance", [r"total equity", r"total shareholders[’']? ?(?:equity|funds)", r"net worth"]),
    "borrowings_total": ("Total borrowings", "balance", [r"total borrowings"]),
    "borrowings_noncurrent": ("Non-current borrowings", "balance", [r"(?:non-?current|long[- ]term) borrowings", r"borrowings \(non-?current\)"]),
    "borrowings_current": ("Current borrowings", "balance", [r"(?:current|short[- ]term) borrowings", r"borrowings \(current\)"]),
    "current_assets": ("Total current assets", "balance", [r"total current assets"]),
    "current_liabilities": ("Total current liabilities", "balance", [r"total current liabilities"]),
    "cash": ("Cash and cash equivalents", "balance", [r"cash and cash equivalents", r"cash and bank balances"]),
    "operating_cash_flow": ("Operating cash flow", "cash", [r"net cash[^|]{0,45}operating activities", r"cash (?:generated )?from operating activities"]),
    "eps": ("Earnings per share (basic)", "income", [r"basic earnings per (?:equity )?share(?: \(.*\))?", r"earnings per (?:equity )?share[ ,:-]*basic(?: and diluted| & diluted)?(?: \(.*\))?",
                                                  r"(?:basic|diluted) (?:and|&) (?:basic|diluted)(?: \(.*\))?",
                                                  r"basic(?: \(.*\))?"]),
    "dividend_per_share": ("Dividend per share", "any", [r"(?:final |total |interim )?dividends? per (?:equity )?share(?: \(.*\))?"]),
    "contingent_liabilities": ("Contingent liabilities", "any", [r"contingent liabilities(?: not provided for)?(?: \(.*\))?",
                                                                 r"claims against the (?:company|group) not acknowledged as debts?"]),
    "capex": ("Capital expenditure", "cash", [r"purchase of property,? plant (?:and|&) equipment(?: and intangible assets)?",
                                              r"payments? for property,? plant (?:and|&) equipment", r"payments? (?:made )?(?:for|towards) (?:the )?purchase of (?:property,? plant (?:and|&) equipment|fixed assets|tangible assets)",
                                              r"purchase of tangible assets", r"purchase of fixed assets",
                                              r"capital expenditure", r"additions to property,? plant (?:and|&) equipment"]),
}
LABELS = {k: v[0] for k, v in METRICS.items()}
PER_SHARE = {"eps", "dividend_per_share"}      # their unit is currency per share, not the statement scale

_TAIL_OK = re.compile(r"^\s*(?:\(.*\)|\[.*\]|[,:]?\s*(?:refer\s+)?notes?\b.*|\d+(?:\(\w\))?)?\s*$")
_ENUM = re.compile(r"^(?:\([a-z0-9]{1,4}\)|(?:[ivxlcdm]{1,4}|[a-z]|\d{1,2})[.)])\s+", re.I)
_NUMTOK = re.compile(r"^\(?-?\d[\d,]*(?:\.\d+)?\)?$")
_DASHES = {"-", "\u2014", "\u2013", "nil"}
_TRAIL = re.compile(r"^(?P<label>[A-Za-z(\[].*?)\s+(?P<nums>(?:\(?-?\d[\d,]*(?:\.\d+)?\)?|[-\u2014\u2013])(?:\s+(?:\(?-?\d[\d,]*(?:\.\d+)?\)?|[-\u2014\u2013])){1,5})\s*$")

_KINDS = [("cash", r"cash flows?"), ("balance", r"balance sheets?|statements? of financial position"),
          ("income", r"profit and loss|income statements?|statements? of (?:operations|income|comprehensive income|earnings)|statements of income")]


# ---------------------------------------------------------------- number / row parsing
def to_number(tok: str) -> float | None:
    t = tok.strip()
    if t.lower() in _DASHES:
        return None
    neg = (t.startswith("(") and t.endswith(")")) or t.startswith("-")
    core = re.sub(r"[^\d.]", "", t)
    if not core or core.count(".") > 1:
        return None
    return -float(core) if neg else float(core)


def parse_row(line: str) -> tuple[str, list[str]] | None:
    """-> (label, number tokens) or None when the line is not a table row with at least two numbers."""
    if " | " in line:
        parts = [p.strip() for p in line.split(" | ")]
        label, toks = parts[0], []
        for p in parts[1:]:
            toks += [t for t in p.split() if _NUMTOK.match(t) or t.lower() in _DASHES]
        return (label, toks) if len(toks) >= 2 else None
    m = _TRAIL.match(line.strip())
    return (m.group("label").strip(), m.group("nums").split()) if m else None


def pick_values(toks: list[str], note_col: bool = False) -> tuple[float | None, float | None, str, bool]:
    return pick_values_plan(toks, note_col, None)[:4]


def pick_values_plan(toks: list[str], note_col: bool = False, info: dict | None = None) -> tuple[float | None, float | None, str, bool, str | None]:
    """Drops a leading note-reference column and returns (current, previous, confidence, note_dropped).
    A leading 1-2 digit number is a note reference when the page header has a 'Note' column, or when the next number is clearly larger."""
    dropped = False
    if len(toks) >= 3 and re.fullmatch(r"\d{1,2}", toks[0]) and (note_col or len(re.sub(r"\D", "", toks[1])) >= 3 or "," in toks[1] or "." in toks[1]):
        toks, dropped = toks[1:], True
    info, plan = info or {}, None
    if len(toks) >= 3 and info.get("translation"):                  # the last column is a US-dollar convenience translation of the latest year
        toks, plan = toks[:-1], "translation"
    if len(toks) >= 5 and info.get("quarterly"):                    # quarter columns first, then the two full-year columns
        toks, plan = toks[-2:], "quarterly"
    n_years = info.get("n_years", 0)
    if len(toks) >= 3 and n_years == len(toks):                     # a multi-year statement whose header names every column
        toks, plan = (toks[-2:] if info.get("reversed") else toks[:2]), "multi-year"
    vals = [to_number(t) for t in toks]
    if len(vals) == 2:
        return vals[0], vals[1], "high", dropped, plan
    return vals[0], vals[1], "low", dropped, plan          # 3+ columns that the header does not explain: ambiguous


def _clean_label(label: str) -> str:
    label = re.sub(r"\s+", " ", label).strip().lower().replace("\u2019", "'")
    return _ENUM.sub("", label).strip(" :-")


def match_metric(label: str) -> list[tuple[str, int]]:
    """Metrics whose patterns match the label exactly -> [(metric, pattern_index)]."""
    lab, out = _clean_label(label), []
    for name, (_, _, patterns) in METRICS.items():
        for i, pat in enumerate(patterns):
            m = re.match(rf"^(?:{pat})(?P<rest>.*)$", lab)
            if m and _TAIL_OK.match(m.group("rest")):
                out.append((name, i))
                break
    return out


# ---------------------------------------------------------------- page classification
_CONTENT_KINDS = [("balance", (r"\btotal assets\b", r"total equity and liabilities|\btotal liabilities\b|\btotal current liabilities\b")),
                  ("income", (r"revenues?(?: from operations)?\b|\bnet sales\b|\bturnover\b", r"profit (?:before|after) tax|profit for the (?:year|period)|net income")),
                  ("cash", (r"operating activities", r"investing activities"))]


def _first_kind(text: str) -> str | None:
    kind, best = None, 10 ** 6
    for k, pat in _KINDS:
        m = re.search(pat, text)
        if m and m.start() < best:
            kind, best = k, m.start()
    return kind


def page_info(lines: list[str]) -> dict:
    head = " ".join(lines[:15]).lower()
    tail = " ".join(lines[-16:]).lower()
    notes = bool(re.search(r"notes? (?:to|forming)|summary of significant|significant accounting", " ".join(lines[:6]).lower()))
    kind = _first_kind(head)
    if kind is None and not notes:
        kind = _first_kind(tail)                      # some reports print the statement title below the table, above the signatures
    if kind is None and not notes:                    # no title found: recognise the statement by what it contains
        body = " ".join(lines).lower()
        for k, anchors in _CONTENT_KINDS:
            if all(re.search(a, body) for a in anchors) and len(re.findall(r"\d[\d,]{2,}", body)) >= 12:
                kind = k
                break
    both = head + " " + tail if not notes else head
    basis = "consolidated" if "consolidated" in both else "standalone" if re.search(r"standalone|separate", both) else "unknown"
    years, year_cols = None, []
    for ln in lines[:30]:
        ys = re.findall(r"\b(20\d\d)\b", ln)
        if len(set(ys)) >= 2:
            years, year_cols = [int(y) for y in ys[:2]], [int(y) for y in ys]
            break
    if years is None:                                         # the years may sit on separate header lines
        seq = [int(y) for ln in lines[:12] for y in re.findall(r"\b(20\d\d)\b", ln)]
        if len(set(seq)) >= 2:
            year_cols = list(dict.fromkeys(seq))
            years = year_cols[:2]
    reversed_cols = bool(years and years[0] < years[1])
    full_head = " ".join(lines[:25]).lower()
    translation = "convenience translation" in full_head
    quarterly = bool(re.search(r"(?:quarter|three months?|six months?|nine months?|half[- ]year)s? ended", full_head)
                     and re.search(r"year ended|twelve months ended|financial year", full_head))
    n_years = len(year_cols) - (1 if translation and len(year_cols) >= 3 else 0)
    note_col = any(re.search(r"\bnotes?\b", l.lower()) and re.search(r"particulars|20\d\d|year|period|march|december", l.lower()) for l in lines[:20])
    return {"kind": kind, "basis": basis, "notes": notes, "reversed": reversed_cols, "note_col": note_col,
            "translation": translation, "quarterly": quarterly, "n_years": n_years}


_UNIT_RE = re.compile(
    r"(?:(?P<c1>[\u20b9`$\u20ac]|rs\.?|inr|us\$|usd|eur)\s*)?(?:in|amounts? in|figures in)?\s*(?:(?P<c2>[\u20b9`$\u20ac]|rs\.?|inr|us\$|usd|eur)\s*)?"
    r"(?P<scale>crores?|millions?|lakhs?|lacs?|billions?|thousands?)\b", re.I)
_SCALE = {"crore": "crore", "crores": "crore", "million": "million", "millions": "million", "lakh": "lakh", "lakhs": "lakh", "lac": "lakh",
          "lacs": "lakh", "billion": "billion", "billions": "billion", "thousand": "thousand", "thousands": "thousand"}


def detect_unit(text: str) -> str | None:
    for m in _UNIT_RE.finditer(text[:6000]):
        cur = (m.group("c1") or m.group("c2") or "").lower()
        indian = _SCALE[m.group("scale").lower()] in ("crore", "lakh")
        declared = bool(re.search(r"[(\[]\s*\S{0,2}\s*$", text[max(0, m.start() - 5):m.start() + 1]))        # "(` crore)" even when the rupee mark is garbled
        if not cur and not re.search(r"\bin\s+(?:crores?|millions?|lakhs?|lacs?|billions?|thousands?)", m.group(0), re.I) and not (indian and declared):
            continue                                    # a bare "million" in prose is not a unit declaration
        c = "inr" if cur in ("\u20b9", "`", "rs", "rs.", "inr") else "usd" if cur in ("$", "us$", "usd") else "eur" if cur in ("\u20ac", "eur") else ""
        if not c:
            c = "inr" if (indian or re.search(r"\u20b9|`|\brs\b\.?|\binr\b", text[:6000], re.I)) else ""      # crore and lakh are Indian units
        return f"{c} {_SCALE[m.group('scale').lower()]}".strip()
    return None


# ---------------------------------------------------------------- extraction
def _candidates(pages: dict[int, str]) -> tuple[list[dict], dict]:
    cands, kinds = [], {"income": [], "balance": [], "cash": []}
    infos = {}
    for pno in sorted(pages):
        lines = [l.strip() for l in pages[pno].split("\n") if l.strip()]
        info = page_info(lines)
        infos[pno] = (info, lines)
        if info["kind"] and not info["notes"]:
            kinds[info["kind"]].append(pno)
    for pno, (info, lines) in infos.items():
        unit = detect_unit("\n".join(lines[:25]))
        if unit is None:                                  # statements often declare the unit on the heading page only
            for back in (pno - 1, pno - 2):
                if back in infos and infos[back][0]["kind"] == info["kind"]:
                    unit = detect_unit("\n".join(infos[back][1][:25]))
                    break
        prev_text, section = "", None
        for line in lines:
            row = parse_row(line)
            if not row:
                prev_text = line if not re.search(r"\d", line) and len(line) < 90 else ""
                head = _clean_label(line)
                if not re.search(r"\d", line):
                    if re.match(r"^non[- ]current liabilities\b", head):
                        section = "borrowings_noncurrent"
                    elif re.match(r"^current liabilities\b", head):
                        section = "borrowings_current"
                    elif re.match(r"^(?:non[- ]current |current )?assets\b|^equity\b|^total (?:non[- ]current )?liabilities\b", head):
                        section = None
                continue
            label, toks = row
            hits = match_metric(label) or (match_metric(f"{prev_text} {label}") if prev_text else [])
            if not hits and section and info["kind"] == "balance" and re.match(r"^(?:\(?[ivx]+\)\s*)?borrowings(?: \(.*\))?$", _clean_label(label)):
                hits = [(section, 0)]                        # a bare "Borrowings" row: the section heading says which kind
            prev_text = ""
            for name, pat_i in hits:
                cur, prev, conf, dropped, plan = pick_values_plan(toks, info["note_col"], info)
                if info["reversed"]:
                    cur, prev = prev, cur
                score = 0
                group = METRICS[name][1]
                if group != "any":
                    score += 4 if info["kind"] == group else (-1 if info["kind"] else 0)
                score += {"consolidated": 2, "standalone": -2}.get(info["basis"], 0)
                score += {0: 2, 1: 1}.get(pat_i, 0)
                score += 1 if conf == "high" else -1
                score -= 3 if info["notes"] else 0
                cands.append({"metric": name, "page": pno, "quote": line, "current": cur, "previous": prev, "confidence": conf,
                              "basis": info["basis"], "kind": info["kind"], "unit": unit, "score": score, "ncols": len(toks),
                              "note_dropped": dropped, "plan": plan})
    return cands, kinds


def sanity(best: dict[str, dict]) -> dict[str, str]:
    """Cheap accounting identities that catch wrong rows or columns. Returns {metric: warning}."""
    w: dict[str, str] = {}
    g = lambda m: (best.get(m) or {}).get("current")
    ta = g("total_assets")
    if g("revenue") is not None and g("revenue") <= 0:
        w["revenue"] = "Revenue is zero or negative."
    if g("revenue") and g("net_profit") is not None and g("net_profit") > g("revenue"):
        w["net_profit"] = "Net profit is larger than revenue: check the row."
    if ta:
        for m, text in (("current_assets", "Current assets exceed total assets."), ("cash", "Cash exceeds total assets."),
                        ("total_equity", "Equity exceeds total assets."), ("borrowings_total", "Borrowings exceed total assets."),
                        ("borrowings_noncurrent", "Borrowings exceed total assets.")):
            if g(m) is not None and g(m) > ta:
                w[m] = text
    for m, b in best.items():
        c, p = b.get("current"), b.get("previous")
        if c and p and abs(p) > 0 and (abs(c / p) > 25 or abs(c / p) < 1 / 25):
            w.setdefault(m, "Very large change between years: check that the columns are right.")
        if not b.get("plan") and (b["ncols"] > 3 or (b["ncols"] == 3 and not b["note_dropped"])):
            w.setdefault(m, f"The row has {b['ncols']} number columns; the first two were used.")
    return w


def extract(pages: dict[int, str]) -> dict:
    """pages: {page_number: text}. Returns {'metrics': [...], 'statement_pages': {...}, 'warnings': {...}, 'alternates': {...}}."""
    cands, kinds = _candidates(pages)
    by: dict[str, list[dict]] = {}
    for c in cands:
        by.setdefault(c["metric"], []).append(c)
    best = {m: sorted(cs, key=lambda c: (-c["score"], c["page"]))[0] for m, cs in by.items()}
    warnings = sanity(best)
    # Notes pages rarely repeat the unit: inherit the document's most common statement unit and say so.
    units = [b["unit"] for b in best.values() if b["unit"] and b["kind"] in ("income", "balance", "cash")]
    doc_unit = max(set(units), key=units.count) if units else None
    rows = []
    for m, b in best.items():
        for period in ("current", "previous"):
            v = b[period]
            if v is None and period == "previous":
                continue
            conf = "low" if (m in warnings and "Very large" not in warnings[m]) else b["confidence"]
            group = METRICS[m][1]
            if group != "any" and (b["kind"] is None or b["kind"] != group):
                conf = "low"                                     # not found on its own statement page
            unit, assumed = b["unit"], False
            if unit is None and doc_unit and m not in PER_SHARE:
                unit, assumed = doc_unit, True
            if m in PER_SHARE:
                unit = f"{(unit or '').split()[0]} per share".strip() if unit else "per share"
            rows.append({"metric": m, "period": period, "value": v, "unit": unit, "page": b["page"], "quote": b["quote"],
                         "confidence": conf, "basis": b["basis"],
                         "warning": warnings.get(m) or ("The unit was not printed on this page; the unit of the financial statements was assumed." if assumed else None)})
    alternates = {m: [{"page": c["page"], "quote": c["quote"], "basis": c["basis"]} for c in sorted(cs, key=lambda c: -c["score"])[1:3]]
                  for m, cs in by.items() if len(cs) > 1}
    return {"metrics": rows, "statement_pages": kinds, "warnings": warnings, "alternates": alternates}


def quote_contains(quote: str, value: float | None) -> bool:
    """Integrity check: the stored number really appears in the stored source line."""
    if value is None:
        return False
    for tok in re.findall(r"\(?-?\d[\d,]*(?:\.\d+)?\)?", quote):
        n = to_number(tok)
        if n is not None and abs(abs(n) - abs(value)) < 1e-9:
            return True
    return False


# ---------------------------------------------------------------- multi-year trends ("five year summary" tables)
TREND_METRICS = ["revenue", "net_profit", "profit_before_tax", "total_assets", "total_equity", "eps", "dividend_per_share",
                 "operating_cash_flow", "borrowings_total"]
_YR = re.compile(r"\b(?:FY\s?)?(20\d{2})(?:\s?[-/\u2013]\s?(\d{2,4}))?\b", re.I)
_SUMMARY = re.compile(r"(?:five|ten|six|seven|[5-9]|10)[- ]years?|financial (?:highlights|summary|performance)|at a glance|key (?:financial )?(?:indicators|metrics|figures)|multi[- ]year|decade", re.I)


def _year_header(line: str):
    ms = list(_YR.finditer(line))
    if len(ms) < 3 or len(re.sub(r"[^A-Za-z]", "", _YR.sub("", line))) > 40:
        return None
    labels, starts = [m.group(0).strip() for m in ms], [int(m.group(1)) for m in ms]
    if len(set(starts)) != len(starts) or starts not in (sorted(starts), sorted(starts, reverse=True)):
        return None
    return labels, starts


def extract_trends(pages: dict[int, str]) -> list[dict]:
    """Series with three or more years, read from multi-year summary tables. Returned oldest to newest."""
    best: dict[str, dict] = {}
    for pno in sorted(pages):
        lines = [l.strip() for l in pages[pno].split("\n") if l.strip()]
        info = page_info(lines)
        summary = bool(_SUMMARY.search(" ".join(lines[:15])))
        unit = detect_unit("\n".join(lines[:30]))
        header = None
        prev_text = ""
        for i, line in enumerate(lines):
            h = _year_header(line)
            if h:
                header = (h, i)
                continue
            if not header or i - header[1] > 60:
                continue
            row = parse_row(line)
            if not row:
                prev_text = line if not re.search(r"\d", line) and len(line) < 90 else ""
                continue
            (labels, starts), _ = header
            label, toks = row
            if len(toks) == len(labels) + 1 and re.fullmatch(r"\d{1,2}", toks[0]):
                toks = toks[1:]
            if len(toks) != len(labels):
                continue
            vals = [to_number(t) for t in toks]
            if any(v is None for v in vals):
                continue
            hits = [m for m, _ in (match_metric(label) or (match_metric(f"{prev_text} {label}") if prev_text else [])) if m in TREND_METRICS]
            prev_text = ""
            for m in hits:
                ls, vs = list(labels), list(vals)
                if starts[0] > starts[-1]:
                    ls, vs = ls[::-1], vs[::-1]
                score = (len(vs), 1 if summary else 0, 1 if info["basis"] == "consolidated" else 0)
                if m not in best or score > best[m]["score"]:
                    u = unit
                    if m in PER_SHARE:
                        u = f"{(unit or '').split()[0]} per share".strip() if unit else "per share"
                    best[m] = {"metric": m, "labels": ls, "values": vs, "unit": u, "page": pno, "quote": line, "basis": info["basis"], "score": score}
    return [{**{k: v for k, v in b.items() if k != "score"}, "kind": "table"} for b in best.values()]
