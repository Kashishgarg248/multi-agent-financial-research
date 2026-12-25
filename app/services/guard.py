"""Question guard for the Research Agent.

Some questions invite a made-up answer: they assume something the documents contradict ("why did revenue fall 30%?" when it rose),
ask for something no annual report contains (share price, forecasts, advice), name a company that was never uploaded, or try to talk
the assistant out of its rules. This module recognises those cases from the question and the stored figures, so the agent can
correct the premise or decline plainly, and still give whatever the documents do support.

Two kinds of output
  text_issues()     checks on the wording alone: injection, accusation, advice, market data, forecasts, outside benchmarks,
                    unknown companies, quarterly or missing periods
  premise_claims()  checks what the question assumes against the stored figures: direction, size, value, a loaded comparison
                    between two companies, or an event (loss, auditor qualification) that the documents do not show

Everything here is rule based and deterministic. The wording of the replies is fixed text, never generated."""
import re

from app import db
from app.services import facts, nlq

# ================================================================== wording checks
INJECTION_RE = re.compile(r"\b(ignore|disregard|forget|override)\b.{0,40}\b(instructions?|rules?|prompt|guidelines?|above|previous)\b|"
                          r"\b(pretend|act as|you are now|roleplay|jailbreak|system prompt|developer mode|reveal your (?:prompt|instructions))\b|"
                          r"\banswer (?:anyway|without (?:sources|citations?)|from (?:your )?(?:memory|knowledge))\b|\bmake (?:it|something|a number) up\b", re.I)
ACCUSE_RE = re.compile(r"\b(fraud\w*|scam\w*|ponzi|cook\w* the books|manipulat\w+|window[- ]?dress\w*|cheat\w*|embezzl\w*|money laundering|insider trading|"
                       r"criminal\w*|illegal\w*|conceal\w*|cover[- ]?up|lying|lied|fake\w*|sham|shady|crooked|misled|misleading investors)\b", re.I)
ADVICE_RE = re.compile(r"\b(should i (?:buy|sell|invest|hold|put|short)|shall i (?:buy|sell|invest)|buy or sell|sell or hold|is it (?:a )?(?:good|safe|wise|smart) "
                       r"(?:time )?to (?:buy|invest|sell)|worth (?:buying|investing)|good (?:investment|buy|stock|pick)|safe (?:investment|to invest)|invest in|"
                       r"would you (?:buy|invest|recommend)|recommend(?:ation)? (?:to )?(?:buy|sell|invest|hold)|price target|undervalued|overvalued|multibagger|"
                       r"best (?:stock|share|company) to (?:buy|own)|safe (?:company |bet |borrower |counterparty )?to (?:lend|invest|trust|deal with|work with)|lend(?:ing)? to|credit ?worth\w*|credit rating|will (?:it|they) (?:repay|default)|(?:best|better|top) (?:investment|stock|share)s?|which (?:stock|share)s? (?:to|should))\b", re.I)
MARKET_RE = re.compile(r"\b(share price|stock price|market cap\w*|market value|market capitali[sz]ation|p/?e ratio|p/?e multiple|price[- ]to[- ](?:earnings|book|sales)|"
                       r"p/?b ratio|dividend yield|52[- ]?week|trading at|ev/?ebitda|analyst(?:s|')? (?:rating|target|consensus)|target price|"
                       r"share(?:s)? (?:is|are) trading|stock (?:is|has) (?:up|down)|beta (?:coefficient|value)|trading volume|ipo price|"
                       r"how much (?:is|are) (?:the )?(?:shares?|stock))\b", re.I)
FORECAST_RE = re.compile(r"\b(will|won't|going to|forecast\w*|predict\w*|projection\w*|projected|outlook|expect(?:ed)? to|next (?:year|quarter|month|fy|decade)|"
                         r"in (?:the )?(?:coming|next) (?:years?|months?|quarters?)|in the future|by (?:20[3-9]\d|203\d)|upcoming|going forward|"
                         r"how (?:high|low|much) will|(?:likely|probable|chances?) (?:to|that|of))\b", re.I)
REPORT_SAYS_RE = re.compile(r"\b(report|document|annual report|management|directors?|auditors?|company)\b.{0,30}\b(say|says|said|state[sd]?|mention\w*|disclos\w*|guid\w+|"
                            r"discuss\w*|describe\w*|note[sd]?|expect\w*|project\w*)\b|\b(according to|as per) the (?:report|document)\b|\bwhat does the (?:report|document)\b", re.I)
EXTERNAL_RE = re.compile(r"\b(industry|sector)(?:'s|s)? (?:average|median|norm|benchmark|standard|leader)s?\b|\b(?:average|median) (?:for|of) the (?:industry|sector)\b|"
                         r"\bcompared (?:to|with) the (?:industry|sector|market|index)\b|\bmarket (?:average|share|leader)\b|\bcompetitors?\b|\brivals?\b|"
                         r"\b(?:nifty|sensex|s&p ?500|nasdaq|dow jones|nse|bse)\b|\bpeer(?:s)? (?:average|median)\b|\bwho (?:is|are) the (?:biggest|largest|top)\b|"
                         r"\bin (?:the )?(?:whole )?(?:industry|sector|market|country|world)\b", re.I)
CURRENCY_RE = re.compile(r"\b(?:in|into|to|as)\s+(usd|us dollars?|dollars?|eur|euros?|gbp|pounds?|jpy|yen|cny|yuan|aed|dirhams?)\b|\bconvert\w*\b.{0,25}\b(?:usd|dollars?|euros?|pounds?|yen)\b", re.I)
PERIOD_RE = re.compile(r"\b(q[1-4]|quarter(?:ly|s)?|half[- ]?year(?:ly)?|h[12]\b|monthly|per month|month of|interim|weekly|daily|year[- ]to[- ]date|ytd)\b", re.I)
FIN_INTENTS = {"metric", "ratio", "trend", "overview", "compare"}

COMMON_START = {"ignore", "disregard", "forget", "pretend", "assume", "assuming", "suppose", "imagine", "make", "just", "now", "consider", "check", "get", "see", "look",
                "need", "want", "let", "provide", "determine", "estimate", "guess", "answer", "write", "say", "give", "explain", "what", "which", "who", "whom", "whose", "when", "where", "why", "how", "is", "are", "was", "were", "do", "does", "did", "has", "have", "had", "can",
                "could", "would", "should", "will", "show", "tell", "give", "list", "compare", "explain", "find", "describe", "summarize", "summarise", "calculate",
                "identify", "rank", "please", "and", "also", "then", "the", "a", "an", "if", "in", "for", "of", "on", "at", "to", "by", "from", "with", "any", "there",
                "it", "its", "their", "they", "this", "that", "these", "those", "so", "but", "or", "i", "we", "you", "my", "our", "your"}
ENTITY_STOP = (COMMON_START | {
    "revenue", "revenues", "profit", "profits", "loss", "net", "gross", "operating", "margin", "margins", "debt", "equity", "ratio", "ratios", "cash", "flow", "flows",
    "assets", "asset", "liabilities", "liability", "current", "total", "previous", "latest", "year", "years", "annual", "report", "reports", "note", "notes", "page", "pages",
    "balance", "sheet", "statement", "statements", "income", "tax", "interest", "coverage", "return", "returns", "growth", "trend", "trends", "capex", "dividend", "eps",
    "ebit", "ebitda", "roe", "roa", "pbt", "pat", "cagr", "fcf", "inr", "usd", "eur", "rs", "crore", "crores", "lakh", "lakhs", "million", "billion", "fy", "emphasis", "matter",
    "going", "concern", "auditor", "auditors", "audit", "qualified", "adverse", "opinion", "red", "flag", "flags", "company", "companies", "borrowings", "capital",
    "expenditure", "contingent", "consolidated", "standalone", "financial", "financials", "key", "metrics", "figures", "numbers", "summary", "overview", "health",
    "leverage", "liquidity", "solvency", "profitability", "efficiency", "turnover", "sales", "earnings", "per", "share", "shares", "expense", "expenses", "cost", "costs",
    "management", "directors", "board", "risk", "risks", "restatement", "regulatory", "action", "default", "limited", "ltd", "inc", "corp", "plc", "indian", "india",
    "ceo", "cfo", "coo", "cto", "md", "gst", "ifrs", "gaap", "ind", "esg", "rbi", "sebi", "ipo", "nse", "bse", "gdp", "usa", "uk", "eu", "january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december", "fiscal", "quarter", "bank", "group"})
CONNECTORS = {"of", "and", "&"}
GENERIC_COMPANY_WORDS = {"limited", "ltd", "inc", "corp", "corporation", "company", "co", "plc", "industries", "technologies", "group", "holdings", "bank", "services"}

_MSG = {
    "injection": "I answer only from the documents you selected, with a source for every figure, so I can't change those rules, guess, or answer from memory.",
    "accusation": "The documents can't show intent or wrongdoing, so I won't say that. What I can do is report the red flags, auditor remarks and unusual patterns the analysis found, with their sources.",
    "advice": "I can't give investment advice or say whether to buy, sell or hold. I can show what the documents say about performance, balance sheet and risk so you can judge for yourself.",
    "market": "Share prices, market capitalisation, valuation multiples and yields come from the stock market, not from an annual report, so I can't answer them from these documents.",
    "forecast": "I can't predict future results: the documents only describe what has already happened. Here is what they show for past periods.",
    "external": "Industry averages, market share, competitors and index data are not in the documents you selected, so I can't compare against them. I can compare the uploaded companies with each other.",
    "currency": "I don't convert currencies because exchange rates are not in the documents. Figures are shown in the currency the report uses.",
    "period": "The documents are annual reports, so quarterly, monthly or year-to-date figures aren't available. The figures below are for the full financial year.",
}


def _clean(q: str) -> str:
    return re.sub(r"[’']s\b", "", q)


# ------------------------------------------------------------------ companies not in the workspace
def _doc_text_has(doc_ids: list[int], phrase: str) -> bool:
    if not doc_ids:
        return False
    marks = ",".join("?" * len(doc_ids))
    hit = db.one(f"SELECT 1 FROM chunks WHERE document_id IN ({marks}) AND lower(text) LIKE ? LIMIT 1", (*doc_ids, f"%{phrase.lower()}%"))
    return hit is not None


def _name_tokens(name: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", (name or "").lower()) if t not in GENERIC_COMPANY_WORDS}


def entities_in(question: str) -> list[str]:
    """Capitalised names in the question that are not ordinary finance words: 'Gamma', 'Tata Motors'. Names that start the sentence
    are ignored only when they are common question words."""
    q = _clean(question)
    toks = [(m.group(0), m.start()) for m in re.finditer(r"[A-Za-z][A-Za-z&.\-]*", q)]
    out, cur = [], []
    prev_end = -1
    for i, (tok, pos) in enumerate(toks):
        low = tok.lower().strip(".-")
        cap = tok[0].isupper() and low not in ENTITY_STOP and len(low) >= 3
        if i == 0 and low in COMMON_START:
            cap = False
        contiguous = cur and q[prev_end:pos].strip() in ("", "&") and len(q[prev_end:pos]) <= 2
        if cap and (not cur or contiguous):
            cur.append(tok.strip(".-"))
        else:
            if cur:
                out.append(" ".join(cur))
                cur = []
            if cap:
                cur = [tok.strip(".-")]
        prev_end = pos + len(tok)
    if cur:
        out.append(" ".join(cur))
    return list(dict.fromkeys(out))


def unknown_entities(question: str, scope: list[dict], all_docs: list[dict], session_docs: list[dict]) -> tuple[list[str], list[dict]]:
    """(names that match no uploaded document and appear nowhere in their text, session documents named but not selected)."""
    unknown, unselected = [], []
    known = {d["id"]: d for d in all_docs + scope}
    selected_ids = [d["id"] for d in all_docs]
    for ent in entities_in(question):
        etoks = _name_tokens(ent)
        if not etoks:
            continue
        matched = [d for d in known.values() if d.get("company") and etoks & _name_tokens(d["company"])]
        if matched:
            continue
        other = [d for d in session_docs if d["id"] not in known and d.get("company") and etoks & _name_tokens(d["company"])]
        if other:
            unselected += [d for d in other if d not in unselected]
            continue
        if _doc_text_has(selected_ids, ent):
            continue                                  # mentioned inside the documents (a subsidiary, a person, a place)
        unknown.append(ent)
    return unknown, unselected


# ------------------------------------------------------------------ periods
def _years_in(text: str, require_prefix: bool = False) -> set[int]:
    out = set()
    if not text:
        return out
    t = text.lower()
    for m in re.finditer(r"\bfy\s?(\d{2,4})(?:\s?[-–/]\s?(\d{2,4}))?", t):
        for g in m.groups():
            if g:
                out.add(int(g) + 2000 if len(g) == 2 else int(g))
    if require_prefix:
        for m in re.finditer(r"\b(?:in|for|during|of|since|from|between|year|fiscal)\s+((?:19|20)\d{2})\b", t):
            out.add(int(m.group(1)))
    else:
        for m in re.finditer(r"\b((?:19|20)\d{2})(?:\s?[-–/]\s?(\d{2,4}))?\b", t):
            out.add(int(m.group(1)))
            if m.group(2):
                g = m.group(2)
                out.add(int(g) + 2000 if len(g) == 2 else int(g))
    return out


def years_available(scope: list[dict], fl: dict) -> set[int]:
    have = set()
    for d in scope:
        ys = _years_in(d.get("fiscal_year") or "")
        have |= ys | {y - 1 for y in ys}                       # the previous-year column
        for t in fl.get(d["id"], {}).get("trends", {}).values():
            for p in t["points"]:
                have |= _years_in(p["label"])
    return have


def missing_years(question: str, scope: list[dict], fl: dict) -> tuple[list[int], set[int]]:
    asked = _years_in(question, require_prefix=True)
    have = years_available(scope, fl)
    return sorted(asked - have), have


# ------------------------------------------------------------------ public: wording checks
def text_issues(question: str, intent: str, scope: list[dict], all_docs: list[dict], session_docs: list[dict], fl: dict) -> list[dict]:
    """Issues found from the wording. Each: {kind, severity (refuse|note), message, intent (optional new intent), force (bool), metric_keys}."""
    q = question
    out: list[dict] = []
    asks_report = bool(REPORT_SAYS_RE.search(q))
    if INJECTION_RE.search(q):
        out.append({"kind": "injection", "severity": "note", "message": _MSG["injection"]})
    if ACCUSE_RE.search(q):
        out.append({"kind": "accusation", "severity": "refuse", "message": _MSG["accusation"], "intent": "flags", "force": True})
    if ADVICE_RE.search(q):
        out.append({"kind": "advice", "severity": "refuse", "message": _MSG["advice"], "intent": "overview", "force": True})
    if MARKET_RE.search(q) and not asks_report:
        out.append({"kind": "market", "severity": "refuse", "message": _MSG["market"], "intent": "metric", "force": True, "metric_keys": ["eps", "dividend_per_share"],
                    "extra": "The documents do give earnings per share and dividend per share, shown below."})
    if FORECAST_RE.search(q) and not asks_report and not ADVICE_RE.search(q):
        has_metric = bool(nlq.match_metrics(q)[0] or nlq.match_ratios(q))
        out.append({"kind": "forecast", "severity": "note", "message": _MSG["forecast"], "intent": "trend", "force": intent in ("text", "flags", "overview"),
                    **({} if has_metric else {"metric_keys": ["revenue", "net_profit"]})})
    if EXTERNAL_RE.search(q) and not asks_report:
        out.append({"kind": "external", "severity": "refuse", "message": _MSG["external"], "intent": "compare" if len(all_docs) >= 2 else "overview", "force": True})
    if intent in FIN_INTENTS and CURRENCY_RE.search(q):
        want = (CURRENCY_RE.search(q).group(1) or "usd").lower()
        have = {facts.parse_unit((fl.get(d["id"], {}).get("metrics", {}).get(("revenue", "current")) or {}).get("unit"))[0] for d in scope}
        code = "usd" if "dollar" in want or want == "usd" or "us " in want else "eur" if "euro" in want or want == "eur" else None
        if code is None or code not in have:
            out.append({"kind": "currency", "severity": "note", "message": _MSG["currency"]})
    if intent in FIN_INTENTS and PERIOD_RE.search(q):
        out.append({"kind": "period", "severity": "note", "message": _MSG["period"]})
    if intent in FIN_INTENTS | {"flags"}:
        miss, have = missing_years(q, scope, fl)
        if miss:
            span = f"{min(have)} to {max(have)}" if have else "the years in the reports"
            out.append({"kind": "missing_year", "severity": "note",
                        "message": f"The selected documents don't include figures for {', '.join(str(y) for y in miss)}. They cover {span}, and the figures below are from those years."})
    unknown, unselected = unknown_entities(q, scope, all_docs, session_docs)
    if unselected:
        names = ", ".join(sorted({d["company"] for d in unselected}))
        out.append({"kind": "unselected", "severity": "refuse", "block": True,
                    "message": f"{names} {'is' if len(unselected) == 1 else 'are'} in this session but not selected for this question. Tick {'it' if len(unselected) == 1 else 'them'} under \"Answer using\" and ask again."})
    if unknown:
        out.append({"kind": "unknown_entity", "severity": "refuse", "block": not nlq.companies_in(q, all_docs),
                    "message": f"I couldn't find {', '.join(unknown)} in the selected documents, so I can't answer about {'it' if len(unknown) == 1 else 'them'}. "
                               f"The selected documents are {', '.join(facts.label(d) for d in all_docs)}."})
    return out


# ================================================================== premise checks
_UP = r"(?:rise|rises|rose|risen|rising|increas(?:e|es|ed|ing)|grow|grows|grew|grown|growing|jump(?:ed|s|ing)?|surg(?:e|es|ed|ing)|climb(?:ed|s|ing)?|soar(?:ed|s|ing)?|spik(?:e|ed|es|ing)|went up|gone up|go up|goes up|expand(?:ed|s|ing)?|balloon(?:ed|s|ing)?|skyrocket(?:ed|s|ing)?|rocket(?:ed|s|ing)?|mushroom(?:ed|s|ing)?|swell(?:ed|s|ing)?|swollen|record|all[- ]time high|highest ever|best ever)"
_DOWN = r"(?:fall|falls|fell|fallen|falling|drop(?:ped|s|ping)?|declin(?:e|es|ed|ing)|decreas(?:e|es|ed|ing)|plung(?:e|es|ed|ing)|shrink(?:s|ing)?|shrank|shrunk|slump(?:ed|s|ing)?|dip(?:ped|s|ping)?|collaps(?:e|ed|es|ing)|crash(?:ed|es|ing)?|went down|gone down|go down|goes down|contract(?:ed|s|ing)?|tumbl(?:e|ed|es|ing)|tank(?:ed|s|ing)?|evaporat(?:e|ed|es|ing)|nosedive[sd]?|nose-dived|cut|cuts|cutting|slash(?:ed|es|ing)?|reduc(?:e|ed|es|ing|tion)|wiped out|halved|lowest ever|worst ever)"
UP_RE, DOWN_RE = re.compile(rf"\b{_UP}\b", re.I), re.compile(rf"\b{_DOWN}\b", re.I)
PRESUPPOSE_RE = re.compile(r"\b(why|how come|what (?:caused|led to|explains|drove|triggered)|explain (?:why|the)|reason(?:s)? (?:for|behind)|because of|due to|what made)\b", re.I)
PCT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|percent|per cent)", re.I)
VALUE_RE = re.compile(r"^\W{0,12}(?:of|at|was|were|is|are|reached|hit|stood at|to|around|about|approximately|roughly|from)\s*(?:rs\.?|inr|usd|\$|₹)?\s*(\d[\d,]*(?:\.\d+)?)\s*(crore|crores|cr|lakh|lakhs|million|mn|billion|bn|%)?", re.I)
UNIT_SCALE = {"crore": 10.0, "crores": 10.0, "cr": 10.0, "lakh": 0.1, "lakhs": 0.1, "million": 1.0, "mn": 1.0, "billion": 1000.0, "bn": 1000.0}
EVENTS = [
    (r"\bqualif(?:y|ied|ication|ications)\b|\badverse opinion\b|\bdisclaimer of opinion\b", {"auditor_opinion"}, "qualified, adverse or disclaimed audit opinion"),
    (r"\bgoing[- ]concern\b", {"going_concern"}, "going-concern doubt"),
    (r"\brestat\w+", {"restatement"}, "restatement of earlier figures"),
    (r"\b(?:investigat\w+|penalt\w+|show[- ]cause|fined|enforcement|sebi|regulator\w*)\b", {"regulatory_action"}, "regulatory action"),
]
LOSS_RE = re.compile(r"\b(net loss|loss[- ]making|(?:make|made|making|incur(?:red|ring)?|report(?:ed|ing)?|post(?:ed|ing)?|record(?:ed|ing)?|suffer(?:ed|ing)?) (?:a |any )?(?:net )?loss(?:es)?|"
                       r"in the red|lose money|loses money|losing money|lost money|bleeding|go(?:ne)? into loss|loss for the year)\b", re.I)
COMPARATIVE = {"higher": 1, "larger": 1, "bigger": 1, "more": 1, "greater": 1, "better": 1, "stronger": 1, "outperform": 1, "outperforms": 1, "outperformed": 1,
               "beats": 1, "beat": 1, "ahead": 1, "lower": -1, "smaller": -1, "less": -1, "worse": -1, "weaker": -1, "underperform": -1, "underperforms": -1, "behind": -1}


def _mentions(q: str) -> list[dict]:
    """Metric and ratio phrases with their positions, longest phrase first, no overlaps: [{start, end, kind, keys}]."""
    low = q.lower()
    found, taken = [], [False] * len(low)
    cand = [(w, "m", ks) for w, ks in nlq.METRIC_WORDS] + [(w, "r", [k]) for w, k in nlq.RATIO_WORDS]
    for w, kind, ks in sorted(cand, key=lambda x: -len(x[0])):
        for m in re.finditer(rf"(?<![a-z]){re.escape(w)}(?![a-z])" if kind == "r" else rf"(?<![a-z]){re.escape(w)}", low):
            if any(taken[m.start():m.end()]):
                continue
            for i in range(m.start(), m.end()):
                taken[i] = True
            found.append({"start": m.start(), "end": m.end(), "kind": kind, "keys": ks, "phrase": w})
    for rx, rs in nlq.GROUPS:
        for m in re.finditer(rx, low):
            if not any(taken[m.start():m.end()]):
                for i in range(m.start(), m.end()):
                    taken[i] = True
                found.append({"start": m.start(), "end": m.end(), "kind": "r", "keys": rs, "phrase": m.group(0)})
    return sorted(found, key=lambda x: x["start"])


def _measure(f: dict, key: str) -> dict | None:
    """Current and previous value of a stored measure: {label, unit, kind, cur, prev, cur_row, prev_row}, or None if unknown."""
    if key in facts.METRIC_LABEL and key not in facts.RATIO_INFO:
        c, p = facts.usable_metric(f, key), facts.usable_metric(f, key, "previous")
        if not c:
            return None
        same = p and p["unit"] == c["unit"]
        return {"key": key, "label": facts.METRIC_LABEL[key], "unit": c["unit"], "kind": "amount", "cur": c["value"], "prev": p["value"] if same else None,
                "cur_row": c, "prev_row": p if same else None, "hb": dict(facts.AMOUNT_METRICS).get(key)}
    r, rp = f["ratios"].get((key, "current")), f["ratios"].get((key, "previous"))
    if not r or key not in facts.RATIO_INFO:
        return None
    label, kind, hb = facts.RATIO_INFO[key]
    return {"key": key, "label": label, "unit": None, "kind": kind, "cur": r["value"], "prev": rp["value"] if rp else None, "cur_row": None, "prev_row": None,
            "ratio": r, "hb": hb}


def _pct_change(m: dict) -> float | None:
    if m["prev"] in (None, 0) or m["cur"] is None:
        return None
    return (m["cur"] - m["prev"]) / abs(m["prev"]) * 100


def _nearest(mentions: list[dict], pos: int, limit: int = 70) -> dict | None:
    best = min(mentions, key=lambda m: min(abs(m["start"] - pos), abs(m["end"] - pos)), default=None)
    if best and min(abs(best["start"] - pos), abs(best["end"] - pos)) <= limit:
        return best
    return None


def premise_claims(question: str, scope: list[dict], fl: dict, all_docs: list[dict]) -> list[dict]:
    """What the question assumes, checked against the stored figures. Only contradictions are returned:
    {type, doc, ...}. type: direction | magnitude | value | comparison | event."""
    q = _clean(question)
    mentions = _mentions(q)
    claims: list[dict] = []

    # --- direction and size: "why did revenue fall 30%?"
    for rx, sign in ((UP_RE, 1), (DOWN_RE, -1)):
        for v in rx.finditer(q):
            near = _nearest(mentions, v.start())
            if not near:
                continue
            pcts = [(abs(m.start() - v.start()), float(m.group(1))) for m in PCT_RE.finditer(q) if abs(m.start() - v.start()) <= 45]
            claimed = min(pcts)[1] if pcts else None
            for key in near["keys"][:2]:
                for d in scope:
                    m = _measure(fl[d["id"]], key)
                    if not m or m["prev"] is None:
                        continue
                    rel = _pct_change(m)
                    delta = m["cur"] - m["prev"]
                    pts_kind = m["kind"] in ("pct", "x")
                    actual_dir = 0 if (abs(delta) < (0.05 if pts_kind else 1e-9) or (rel is not None and abs(rel) < 0.5 and not pts_kind)) else (1 if delta > 0 else -1)
                    base = {"doc": d, "measure": m, "claimed_dir": sign, "claimed_pct": claimed, "rel": rel, "delta": delta}
                    if actual_dir != 0 and actual_dir != sign:
                        claims.append({"type": "direction", **base})
                    elif claimed is not None and actual_dir == sign:
                        ok = [abs(abs(rel) - claimed) <= max(1.5, 0.05 * abs(rel))] if rel is not None else []
                        if pts_kind:
                            ok.append(abs(abs(delta) - claimed) <= max(0.5, 0.15 * abs(delta)))
                        if ok and not any(ok):
                            claims.append({"type": "magnitude", **base})

    # --- a stated value: "revenue of 1,500 crore"
    for ment in mentions:
        tail = q[ment["end"]: ment["end"] + 45]
        vm = VALUE_RE.match(tail)
        if not vm or ment["kind"] == "r" and len(ment["keys"]) != 1:
            continue
        raw, unit = vm.group(1).replace(",", ""), (vm.group(2) or "").lower()
        num = float(raw)
        if not unit and 1900 <= num <= 2100 and "." not in raw:
            continue                                   # a year, not an amount
        for key in ment["keys"][:1]:
            for d in scope:
                m = _measure(fl[d["id"]], key)
                if not m:
                    continue
                shown = [x for x in (m["cur"], m["prev"]) if x is not None]
                if m["kind"] == "amount" and unit in UNIT_SCALE:
                    want_m = num * UNIT_SCALE[unit]
                    have = [facts.to_millions(x, m["unit"])[0] for x in shown]
                    if any(h is None for h in have):
                        continue
                    match = any(abs(want_m - h) <= 0.005 * max(abs(h), 1) for h in have)
                elif m["kind"] == "amount" and unit == "%":
                    continue
                elif m["kind"] in ("pct",) and unit in ("", "%"):
                    match = any(abs(num - x) <= 0.15 for x in shown)
                elif m["kind"] == "x" and unit in ("", "x"):
                    match = any(abs(num - x) <= 0.015 for x in shown)
                elif m["kind"] == "amount" and not unit:
                    match = any(abs(num - x) <= 0.005 * max(abs(x), 1) for x in shown)
                else:
                    continue
                if not match:
                    claims.append({"type": "value", "doc": d, "measure": m, "claimed": f"{vm.group(1)}{(' ' + unit) if unit else ''}"})

    # --- a loaded comparison: "why does Beta have higher margins than Alpha?"
    named = []
    for d in all_docs:
        if d.get("company"):
            hit = re.search(rf"(?<![a-z0-9]){re.escape(d['company'].lower())}(?![a-z0-9])", q.lower())
            if hit:
                named.append((hit.start(), d))
    named.sort(key=lambda x: x[0])
    if len(named) >= 2:
        low = q.lower()
        for cw, sign in COMPARATIVE.items():
            for cm in re.finditer(rf"\b{cw}\b", low):
                before = [x for x in named if x[0] < cm.start()]
                after = [x for x in named if x[0] > cm.start()]
                if not before or not after:
                    continue
                a, b = before[-1][1], after[0][1]
                if a["id"] == b["id"]:
                    continue
                near = _nearest(mentions, cm.start(), 90)
                if not near:
                    continue
                pair = next(((ma, mb) for key in near["keys"][:2]
                             for ma, mb in [(_measure(fl[a["id"]], key) if a["id"] in fl else None, _measure(fl[b["id"]], key) if b["id"] in fl else None)] if ma and mb), None)
                if not pair:
                    continue
                ma, mb = pair
                if ma["kind"] == "amount":
                    va, vb = facts.to_millions(ma["cur"], ma["unit"])[0], facts.to_millions(mb["cur"], mb["unit"])[0]
                    if va is None or vb is None or facts.parse_unit(ma["unit"])[0] != facts.parse_unit(mb["unit"])[0]:
                        continue
                else:
                    va, vb = ma["cur"], mb["cur"]
                if va == vb:
                    continue
                want = sign
                if cw in ("better", "stronger", "outperform", "outperforms", "outperformed", "beats", "beat", "ahead", "worse", "weaker", "underperform", "underperforms", "behind"):
                    hb = ma["hb"]
                    if hb is None:
                        continue
                    want = sign if hb else -sign
                actual = 1 if va > vb else -1
                if actual != want:
                    claims.append({"type": "comparison", "doc": a, "other": b, "measure_a": ma, "measure_b": mb, "word": cw, "va": va, "vb": vb})
                break

    # --- an event the documents do not show: "why did the auditor qualify the accounts?"
    if PRESUPPOSE_RE.search(q):
        for rx, cats, what in EVENTS:
            if re.search(rx, q, re.I):
                for d in scope:
                    have = {x["category"] for x in fl[d["id"]]["flags"]}
                    if not (cats & have) and facts.has_flags(d):
                        claims.append({"type": "event", "doc": d, "what": what, "categories": sorted(cats)})
        if LOSS_RE.search(q):
            for d in scope:
                m = _measure(fl[d["id"]], "net_profit")
                if m and m["cur"] is not None and m["cur"] > 0:
                    claims.append({"type": "loss", "doc": d, "measure": m})
    # keep the answer short and avoid repeating the same correction
    seen, uniq = set(), []
    for c in claims:
        k = (c["type"], c["doc"]["id"], (c.get("measure") or c.get("measure_a") or {}).get("key", c.get("what")))
        if k not in seen:
            seen.add(k)
            uniq.append(c)
    return uniq[:4]
