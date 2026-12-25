"""Research Agent: answers multi-part questions about the indexed documents, step by step, with strict citations.

  plan -> retrieve -> compare (only when companies are compared) -> synthesize -> verify

* plan        splits the question into self-contained sub-questions (rule based; Gemini optionally rewrites the plan).
* retrieve    for every sub-question: looks first at the figures the Extraction / Red Flag agents stored (each with page and
              verbatim row), then at the document text through the search index. Each step records what it tried and found.
* compare     hands "which company is better at X" steps to the Comparison Agent (shared citation ids).
* synthesize  writes the answer. Offline: composed by code from the findings. With a Gemini key: written by the model from the
              findings only, and rejected (falling back to the offline answer) if the checks below fail.
* verify      every sentence must carry a valid [S#] citation, and every number must appear in the cited evidence.

Nothing is answered from outside knowledge. If the documents do not contain the answer, the agent says so."""
import json
import logging
import re
import time

from app import db
from app.agents import comparison_agent
from app import prompts
from app.graph import END, StateGraph
from app.services import bm25, facts, guard, llm, nlq, store
from app.services.sourcebook import SourceBook

log = logging.getLogger(__name__)
MAX_STEPS = 5
NOT_FOUND = "I couldn't find that in the selected documents."
GUARD_KINDS = {"guard", "premise"}          # findings that explain what the agent will not or cannot say; they are not evidence
FILLER = {"tell", "about", "show", "give", "please", "explain", "describe", "list", "find", "get", "can", "you", "would", "like", "know", "want",
          "see", "any", "there", "have", "has", "had", "company", "companies", "year", "years", "report", "reports", "document", "documents",
          "say", "says", "said", "information", "info", "details", "detail", "me", "my", "our", "we", "i", "whether", "does", "mention", "mentions"}
FLAG_FILTERS = [   # words in the question -> flag categories they are about
    (r"auditor|audit opinion|qualified|adverse|disclaimer", {"auditor_opinion"}), (r"going concern", {"going_concern"}),
    (r"emphasis of matter", {"emphasis_of_matter"}), (r"restate", {"restatement"}), (r"regulator|show[- ]cause|forensic|investigat", {"regulatory_action"}),
    (r"leverage|debt|borrow", {"high_leverage", "rising_debt", "debt_growth", "debt_servicing", "interest_burden"}),
    (r"liquidity|cash", {"liquidity", "cash_decline", "profit_cash_divergence"}), (r"margin|profit|loss|earnings", {"net_loss", "profit_swing", "earnings_quality", "unusual_tax_rate"}),
    (r"revenue|sales", {"revenue_decline", "unusual_revenue_jump"}),
]
SEV_RANK = {"high": 0, "medium": 1, "low": 2}


# =============================================================================== helpers
def _dlabel(d: dict) -> str:
    return facts.label(d)


def _first_row(quote: str | None) -> str:
    """Rule-flag evidence looks like '[p.4] row || [p.5] row'; the first row is what a citation should show."""
    return re.sub(r"^\[p\.\d+\]\s*", "", (quote or "").split(" || ")[0])


class Run:
    """Everything one question needs: the scope, the citation registry and per-source evidence used by the number check."""

    def __init__(self, docs: list[dict]):
        self.docs = docs
        self.book = SourceBook()
        self.facts = {d["id"]: facts.load(d["id"]) for d in docs}
        self.evidence: dict[str, list[str]] = {}
        self.comparison: dict | None = None
        self.exempt: list[str] = []          # non-claim text (disclaimers, "nothing found") that needs no citation
        marks = ",".join("?" * len(docs))      # indexed documents of the same session(s): lets the guard say "X is uploaded but not selected"
        self.session_docs = db.rows(
            "SELECT d.id, d.fiscal_year, c.name AS company FROM documents d LEFT JOIN companies c ON c.id=d.company_id WHERE d.status='indexed' AND "
            f"d.session_id IN (SELECT session_id FROM documents WHERE id IN ({marks}))", tuple(d["id"] for d in docs)) if docs else []

    def cite(self, doc: dict, page, quote, kind: str = "figure") -> str:
        sid = self.book.add(doc, page, quote, kind)
        self.evidence.setdefault(sid, []).append(quote or "")
        return sid

    def note(self, sid: str, text: str) -> None:
        self.evidence.setdefault(sid, []).append(text)


def _finding(run: Run, kind: str, doc: dict | None, text: str, sids: list[str], checks: list[dict] | None = None, exempt: str | None = None, **extra) -> dict:
    if exempt:
        run.exempt.append(exempt)
    for sid in sids:
        run.note(sid, text)
    return {"kind": kind, "document_id": doc["id"] if doc else None, "text": text, "source_ids": sids, "checks": checks or [], **extra}


# =============================================================================== step: figures
def _metric_findings(run: Run, doc: dict, keys: list[str], previous: bool) -> list[dict]:
    f = run.facts[doc["id"]]
    out = []
    keys = list(keys)
    if "borrowings_total" in keys and facts.usable_metric(f, "borrowings_total"):
        keys = [k for k in keys if k not in ("borrowings_noncurrent", "borrowings_current")]
    for key in keys:
        cur, prev = facts.usable_metric(f, key), facts.usable_metric(f, key, "previous")
        shown = prev if previous and prev else cur
        if not shown:
            continue
        sid = run.cite(doc, shown["page"], shown["quote"])
        unit = shown["unit"]
        label = facts.METRIC_LABEL.get(key, key)
        if previous and prev:
            text = f"**{_dlabel(doc)}** · {label}, previous year: **{facts.fmt_amount(prev['value'], unit)}** [{sid}]"
        else:
            tail = f" (previous year {facts.fmt_amount(prev['value'], unit)})" if prev else ""
            text = f"**{_dlabel(doc)}** · {label}: **{facts.fmt_amount(cur['value'], unit)}**{tail} [{sid}]"
        if shown["basis"] == "standalone":
            text += f" — taken from the {shown['basis']} statements"
        if shown.get("derived"):
            text = text.replace(f" [{sid}]", f" (non-current plus current borrowings) [{sid}]")
            out.append(_finding(run, "metric", doc, text, [sid]))               # a sum of two cited rows: not a single printed figure to match
            continue
        out.append(_finding(run, "metric", doc, text, [sid], [{"sid": sid, "value": shown["value"]}] + ([{"sid": sid, "value": prev["value"]}] if prev and not previous else [])))
    return out


def _ratio_findings(run: Run, doc: dict, names: list[str], previous: bool) -> list[dict]:
    f = run.facts[doc["id"]]
    out = []
    for name in names:
        period = "previous" if previous and (name, "previous") in f["ratios"] else "current"
        r = f["ratios"].get((name, period))
        if not r:
            continue
        info = facts.RATIO_INFO.get(name, (name, "amount", None))
        sids, checks, shown_inputs = [], [], []
        for key in r["inputs"]:
            m = f["metrics"].get(tuple(key))
            if m and m["quote"]:
                sid = run.cite(doc, m["page"], m["quote"])
                sids.append(sid)
                checks.append({"sid": sid, "value": m["value"]})
                shown_inputs.append(f"{facts.METRIC_LABEL.get(key[0], key[0])} {facts.fmt_num(m['value'])}")
        if not sids and name.endswith("_cagr_pct"):
            t = f["trends"].get(name[: -len("_cagr_pct")])
            if t and t["quote"]:
                sids.append(run.cite(doc, t["page"], t["quote"]))
        if not sids:
            continue
        prev = f["ratios"].get((name, "previous")) if period == "current" else None
        tail = f" (previous year {facts.fmt_ratio(name, prev['value'])})" if prev else ""
        how = f" — calculated as `{r['formula']}`" + (f" from {', '.join(shown_inputs)}" if shown_inputs else "")
        cites = "".join(f"[{s}]" for s in dict.fromkeys(sids))
        out.append(_finding(run, "ratio", doc, f"**{_dlabel(doc)}** · {info[0]}: **{facts.fmt_ratio(name, r['value'])}**{tail}{how} {cites}",
                            list(dict.fromkeys(sids)), checks, ratio=name, value=r["value"]))
    return out


def _cagr(points: list[dict]) -> float | None:
    if len(points) >= 3 and points[0]["value"] and points[0]["value"] > 0 and points[-1]["value"] and points[-1]["value"] > 0:
        return ((points[-1]["value"] / points[0]["value"]) ** (1 / (len(points) - 1)) - 1) * 100
    return None


def _trend_findings(run: Run, doc: dict, keys: list[str]) -> list[dict]:
    f = run.facts[doc["id"]]
    out = []
    for key in keys:
        t = f["trends"].get(key)
        if not t or len(t["points"]) < 2:
            continue
        sid = run.cite(doc, t["page"], t["quote"], "trend")
        label = facts.METRIC_LABEL.get(key, "Net margin" if key == "net_margin_pct" else key)
        series = " → ".join(f"{p['label']}: {facts.fmt_num(p['value']) if key != 'net_margin_pct' else format(p['value'], '.1f') + '%'}" for p in t["points"])
        unit = f" ({t['unit']})" if t["unit"] and key != "net_margin_pct" else ""
        g = _cagr(t["points"]) if t["kind"] == "table" else None
        extra = f"; compound annual growth {g:.1f}% (calculated from the first and last value)" if g is not None else ""
        note = {"two-point": " (only the latest and previous year are available)", "computed": " (calculated from the revenue and profit series)"}.get(t["kind"], "")
        out.append(_finding(run, "trend", doc, f"**{_dlabel(doc)}** · {label}{unit}: {series}{extra}{note} [{sid}]", [sid],
                            [{"sid": sid, "value": p["value"]} for p in t["points"] if t["kind"] == "table" and key != "net_margin_pct"]))
    return out


def _driver_findings(run: Run, doc: dict) -> list[dict]:
    """'What moved between last year and this year': the statement lines that changed materially, in plain order. This shows
    which figures moved together; it does not claim a cause. The report text (searched next) may state the reason."""
    f = run.facts[doc["id"]]
    parts, sids, checks = [], [], []
    for key in ("revenue", "interest_expense", "profit_before_tax", "net_profit", "operating_cash_flow", "borrowings_total", "cash"):
        c, p = facts.usable_metric(f, key), facts.usable_metric(f, key, "previous")
        if not c or not p or not p["value"] or c["unit"] != p["unit"]:
            continue
        change = (c["value"] - p["value"]) / abs(p["value"]) * 100
        if abs(change) < 5:
            continue
        sid = run.cite(doc, c["page"], c["quote"])
        sids.append(sid)
        if not (c.get("derived") or p.get("derived")):                 # a sum of two cited rows is not one printed figure
            checks += [{"sid": sid, "value": c["value"]}, {"sid": sid, "value": p["value"]}]
        parts.append(f"{facts.METRIC_LABEL[key].lower()} {'rose' if change > 0 else 'fell'} {abs(change):.1f}% ({facts.fmt_num(p['value'])} → {facts.fmt_num(c['value'])}) [{sid}]")
    if len(parts) < 2:
        return []
    tail = "These figures moved together; the statements alone do not say why."
    text = f"**{_dlabel(doc)}** · Between the previous and the latest year, " + "; ".join(parts) + ". " + tail
    return [_finding(run, "driver", doc, text, list(dict.fromkeys(sids)), checks, exempt=tail)]


# =============================================================================== step: red flags
def _flag_findings(run: Run, doc: dict, question: str, limit: int = 6) -> tuple[list[dict], bool]:
    """Returns (findings, ran). ran=False when the document's analysis has not finished."""
    if not facts.has_flags(doc):
        return [], False
    flags = run.facts[doc["id"]]["flags"]
    cats = set()
    for rx, c in FLAG_FILTERS:
        if re.search(rx, question.lower()):
            cats |= c
    chosen = [x for x in flags if not cats or x["category"] in cats]
    if not chosen:
        what = "in that area" if cats else ""
        msg = f"**{_dlabel(doc)}**: the Red Flag Agent found no red flags {what}".strip() + "."
        return [_finding(run, "flag_none", doc, msg, [], exempt=msg)], True
    out = []
    for x in sorted(chosen, key=lambda x: SEV_RANK.get(x["severity"], 3))[:limit]:
        row = _first_row(x["quote"]) or x["description"]
        sid = run.cite(doc, x["page"], row, "red_flag") if x["page"] else None
        text = f"**{_dlabel(doc)}** · **{x['severity'].upper()}** {x['category'].replace('_', ' ')}: {x['description']}" + (f" [{sid}]" if sid else "")
        out.append(_finding(run, "flag", doc, text, [sid] if sid else []))
    if len(chosen) > limit:
        msg = f"{len(chosen) - limit} more lower-severity flag(s) for {_dlabel(doc)} are listed on the Analysis tab."
        out.append(_finding(run, "flag_more", doc, msg, [], exempt=msg))
    return out, True


_FLAG_TOKENS = set(bm25.tokenize("risk risks risky flag flags red concern concerns anomaly anomalies warning signs trouble distress irregularity main key major top biggest "
                                 "list any there are what which show tell about around regarding related sector area"))


def _flag_topic(run: "Run", q: str) -> bool:
    """True when a risk question also names a specific topic ('risks around customers and currency'): then the report's own risk text is searched too."""
    ignore = {t for d in run.docs for t in bm25.tokenize(f"{d.get('company') or ''} {d.get('fiscal_year') or ''}")}
    return bool(_topic_terms(q, ignore) - _FLAG_TOKENS)


# =============================================================================== step: document text
def _topic_terms(query: str, ignore: set[str]) -> set[str]:
    return {t for t in bm25.tokenize(query) if t not in FILLER and t not in ignore and not t.isdigit()}


def _coverage(query: str, results: list[dict], ignore: set[str] | None = None) -> float:
    terms = _topic_terms(query, ignore or set())
    if not terms:
        return 0.0
    return max((len(terms & set(bm25.tokenize(r["text"]))) / len(terms) for r in results[:3]), default=0.0)


def _best_lines(text: str, query: str, n: int = 2) -> list[str]:
    terms = {t for t in bm25.tokenize(query) if t not in FILLER}
    scored = []
    for i, line in enumerate(text.split("\n")):
        toks = set(bm25.tokenize(line))
        score = len(terms & toks) + (0.5 if re.search(r"\d", line) and terms & toks else 0)
        words = line.split()
        if score > 0 and len(line.strip()) > 8 and not (line.isupper() and len(words) < 7):
            scored.append((score, i, line.strip()))
    best = sorted(scored, key=lambda x: (-x[0], x[1]))[:n]
    return [ln for _, _, ln in sorted(best, key=lambda x: x[1])]


def _text_findings(run: Run, docs: list[dict], query: str, top_k: int = 4) -> tuple[list[dict], float]:
    results = store.search(query, [d["id"] for d in docs], top_k + 2)
    ignore = {t for d in run.docs for t in bm25.tokenize(f"{d.get('company') or ''} {d.get('fiscal_year') or ''}")}   # a company name is not the topic
    cov = _coverage(query, results, ignore)
    need = 1.0 if len(_topic_terms(query, ignore)) <= 2 else 0.6          # a one or two word topic must be fully present
    if cov < need:
        return [], cov
    by_id = {d["id"]: d for d in docs}
    out, seen = [], set()
    for r in results:
        key = (r["document_id"], r["page"])
        if key in seen:
            continue
        seen.add(key)
        lines = _best_lines(r["text"], query, 2)
        if not lines:
            continue
        shown = " / ".join(ln.replace("`", "'")[:220] for ln in lines)
        doc = by_id[r["document_id"]]
        sid = run.cite(doc, r["page"], shown, "passage")
        out.append(_finding(run, "passage", doc, f"**{_dlabel(doc)}**, page {r['page']}: `{shown}` [{sid}]", [sid]))
        if len(out) >= top_k:
            break
    return out, cov


# =============================================================================== graph nodes
def _scope_for(q: str, step_intent: str, all_docs: list[dict], last: list[dict]) -> tuple[list[dict], str]:
    named = nlq.companies_in(q, all_docs)
    if re.search(r"\b(it|its|their|they|them|this company|that company)\b", q.lower()) and last and step_intent != "compare":
        named = list({d["id"]: d for d in named + last}.values())
    if step_intent == "compare" and last and re.search(r"\b(it|its|their|them|this|that)\b", q.lower()):
        named = list({d["id"]: d for d in last + named}.values())
    scope = named or all_docs
    years = nlq.years_in(q, scope)
    note = ""
    if years and len(years) < len(scope):
        scope, note = years, f"restricted to the fiscal year named in the question"
    return scope, note


def _ai_plan(question: str, docs: list[dict]) -> list[str] | None:
    if not llm.enabled():
        return None
    system = prompts.get("research.plan")
    try:
        raw = llm.generate(system, f"Companies available: {', '.join(sorted({d['company'] for d in docs if d.get('company')})) or 'unknown'}\nQuestion: {question}", max_tokens=300, temperature=0.0)
        data = json.loads(re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.M).strip())
        if isinstance(data, list) and all(isinstance(x, str) and x.strip() for x in data) and 1 <= len(data) <= MAX_STEPS:
            asked = set(bm25.tokenize(question)) | {t for d in docs for t in bm25.tokenize(f"{d.get('company') or ''}")}
            for item in data:                       # a plan may split and reword the question, but never add topics or companies it did not contain
                words = [t for t in bm25.tokenize(item) if t not in FILLER]
                if not words or sum(1 for t in words if t in asked) / len(words) < 0.8:
                    return None
            return [x.strip() for x in data]
    except (llm.LLMError, ValueError):
        pass
    return None


def plan_node(s: dict) -> dict:
    docs = s["docs"]
    question = s["question"]
    parts = nlq.split_questions(question, MAX_STEPS)
    if len(parts) == 1:
        parts = [nlq.resolve_followup(parts[0], s["history"])]
    planned_by = "rules"
    ai = _ai_plan(question, docs) if len(parts) > 1 or len(question.split()) > 12 else None
    if ai:
        parts, planned_by = ai, "ai"
    steps = [{"id": i, "question": q, "intent": nlq.intent(q, len(docs)), "status": "pending", "actions": [], "findings": [], "reasoning": ""}
             for i, q in enumerate(parts[:MAX_STEPS], start=1)]
    return {"steps": steps, "planned_by": planned_by}


def _names(docs: list[dict]) -> str:
    return ", ".join(_dlabel(d) for d in docs) or "no document"


# =============================================================================== guard: what the question assumes or asks for
def _cite_measure(run: Run, doc: dict, m: dict) -> list[str]:
    """Citation ids for the statement lines behind a measure's current and previous value."""
    f = run.facts[doc["id"]]
    sids = []
    if m["kind"] == "amount":
        for row in (m["cur_row"], m["prev_row"]):
            if row and row["quote"]:
                sids.append(run.cite(doc, row["page"], row["quote"]))
    else:
        for period in ("current", "previous"):
            r = f["ratios"].get((m["key"], period))
            for key in (r["inputs"] if r else []):
                row = f["metrics"].get(tuple(key))
                if row and row["quote"]:
                    sids.append(run.cite(doc, row["page"], row["quote"]))
    return list(dict.fromkeys(sids))


def _show(m: dict, v: float | None) -> str:
    if v is None:
        return "-"
    return facts.fmt_amount(v, m["unit"]) if m["kind"] == "amount" else facts.fmt_ratio(m["key"], v)


def _premise_findings(run: Run, claims: list[dict]) -> tuple[list[dict], bool]:
    """Turns contradicted assumptions into cited corrections. Second value: the question's premise is wrong, so there is nothing to explain."""
    out, wrong = [], False
    for c in claims:
        d, t = c["doc"], c["type"]
        lab = _dlabel(d)
        if t in ("direction", "magnitude"):
            m = c["measure"]
            sids = _cite_measure(run, d, m)
            moved = "rose" if m["cur"] > m["prev"] else "fell"
            size = (f"{abs(c['rel']):.1f}%" if m["kind"] == "amount" and c["rel"] is not None
                    else f"{abs(c['delta']):.1f} points" if m["kind"] == "pct" else f"{abs(c['delta']):.2f}x")
            span = f"({_show(m, m['prev'])} → {_show(m, m['cur'])})"
            cites = "".join(f" [{i}]" for i in sids)
            if t == "direction":
                text = f"**Premise check:** {m['label']} for {lab} did not {'rise' if c['claimed_dir'] > 0 else 'fall'}; it {moved} {size} {span}.{cites}"
                wrong = True
            else:
                text = f"**Premise check:** {m['label']} for {lab} {moved} {size} {span}, not {c['claimed_pct']:g}%.{cites}"
            out.append(_finding(run, "premise", d, text, sids))
        elif t == "value":
            m = c["measure"]
            sids = _cite_measure(run, d, m)
            prev = f" (previous year {_show(m, m['prev'])})" if m["prev"] is not None else ""
            text = f"**Premise check:** The documents show {m['label']} for {lab} of {_show(m, m['cur'])}{prev}, not {c['claimed']}." + "".join(f" [{i}]" for i in sids)
            out.append(_finding(run, "premise", d, text, sids))
            wrong = True
        elif t == "comparison":
            ma, mb, o = c["measure_a"], c["measure_b"], c["other"]
            sids = _cite_measure(run, d, ma) + _cite_measure(run, o, mb)
            rel = "lower" if c["va"] < c["vb"] else "higher"
            text = (f"**Premise check:** {_dlabel(d)}'s {ma['label'].lower()} ({_show(ma, ma['cur'])}) is {rel} than {_dlabel(o)}'s ({_show(mb, mb['cur'])}), "
                    f"the opposite of what the question assumes." + "".join(f" [{i}]" for i in dict.fromkeys(sids)))
            out.append(_finding(run, "premise", d, text, list(dict.fromkeys(sids))))
            wrong = True
        elif t == "event":
            text = f"**Premise check:** The Red Flag Agent found no {c['what']} for {lab}, so there is nothing to explain."
            out.append(_finding(run, "premise", d, text, [], exempt=text))
            wrong = True
        elif t == "loss":
            m = c["measure"]
            sids = _cite_measure(run, d, m)
            text = f"**Premise check:** {lab} reported a net profit of {_show(m, m['cur'])}, not a loss." + "".join(f" [{i}]" for i in sids)
            out.append(_finding(run, "premise", d, text, sids))
            wrong = True
    return out, wrong


def _apply_guard(run: Run, s: dict, q: str, kind: str, scope: list[dict]) -> dict:
    """Runs the question guard for one sub-question. Returns the findings to show first and how they change the plan."""
    issues = guard.text_issues(q, kind, scope, s["docs"], run.session_docs, run.facts)
    claims = guard.premise_claims(q, scope, run.facts, s["docs"])
    res = {"findings": [], "blocked": False, "kind": kind, "metric_keys": None, "no_explain": False, "also_flags": False, "guards": []}
    for iss in issues:
        label = "**Can't answer that part:** " if iss["severity"] == "refuse" else "**Note:** "
        text = label + iss["message"]
        res["findings"].append(_finding(run, "guard", None, text, [], exempt=text))
        res["guards"].append({"kind": iss["kind"], "severity": iss["severity"], "message": iss["message"]})
        if iss.get("block"):
            res["blocked"] = True
        if iss.get("intent") and (iss.get("force") or kind == "text"):
            res["kind"] = iss["intent"]
        if iss.get("metric_keys"):
            res["metric_keys"] = iss["metric_keys"]
        if iss["kind"] == "advice":
            res["also_flags"] = True
        if iss["kind"] == "unknown_entity" and kind == "compare" and len(scope) < 2:
            res["kind"] = "ratio" if nlq.match_ratios(q) else "overview"      # "compare Alpha with Gamma": show Alpha only, and say Gamma is missing
    if not res["blocked"]:
        pf, wrong = _premise_findings(run, claims)
        res["findings"] += pf
        res["no_explain"] = wrong
        for c in claims:
            res["guards"].append({"kind": f"premise_{c['type']}", "severity": "correct", "message": "The question assumes something the documents contradict."})
    return res


# =============================================================================== graph nodes (continued)
def retrieve_node(s: dict) -> dict:
    run: Run = s["run"]
    last: list[dict] = []
    for step in s["steps"]:
        q, kind = step["question"], step["intent"]
        scope, scope_note = _scope_for(q, kind, s["docs"], last)
        g = _apply_guard(run, s, q, kind, scope)
        step["guards"] = g["guards"]
        kind = g["kind"]
        if g["blocked"]:
            step["scope"] = []
            step["findings"], step["actions"], step["status"] = g["findings"], ["Checked the question against the selected documents before searching."], "declined"
            step["reasoning"] = "The question refers to something outside the selected documents, so I did not search or answer from other sources."
            continue
        if kind == "compare" and len(scope) < 2:
            scope, scope_note = s["docs"], "all selected documents (a comparison needs at least two)"
        step["scope"] = [{"id": d["id"], "label": _dlabel(d)} for d in scope]
        if kind == "compare" and len(scope) >= 2:
            step["_scope_docs"] = scope
            step["_guard_findings"] = g["findings"]
            step["reasoning"] = f"This asks to compare companies, so the Comparison Agent will line up {_names(scope)}." + (" The guard added notes about the question." if g["guards"] else "")
            last = scope
            continue
        previous = nlq.wants_previous(q)
        explain = bool(nlq.EXPLAIN_RE.search(q)) and not g["no_explain"]
        fnd: list[dict] = list(g["findings"])
        evidence: list[dict] = []
        did: list[str] = []
        ratio_keys, (metric_keys, words) = nlq.match_ratios(q), nlq.match_metrics(nlq.strip_ratio_phrases(q))
        if g["metric_keys"]:
            ratio_keys, metric_keys = [], g["metric_keys"]
        if kind == "overview":
            ratio_keys, metric_keys = nlq.OVERVIEW_RATIOS, nlq.OVERVIEW_KEYS
        analysed = [d for d in scope if facts.has_figures(d)]
        if kind in ("metric", "ratio", "overview", "trend", "flags") and len(analysed) < len(scope):
            waiting = [_dlabel(d) for d in scope if d not in analysed]
            did.append(f"Analysis is not finished for {', '.join(waiting)}, so stored figures are unavailable for it; using document text instead.")
        if kind in ("metric", "overview") or (kind == "ratio" and metric_keys):
            for d in analysed:
                evidence += _metric_findings(run, d, metric_keys, previous)
            did.append(f"Looked up {', '.join(facts.METRIC_LABEL.get(k, k) for k in metric_keys[:6])} in the figures extracted from the statements of {_names(analysed)}.")
        if kind in ("ratio", "overview") and ratio_keys:
            for d in analysed:
                evidence += _ratio_findings(run, d, ratio_keys, previous)
            did.append(f"Read {', '.join(facts.RATIO_INFO[k][0] for k in ratio_keys if k in facts.RATIO_INFO)} for {_names(analysed)}; the software calculated each ratio from the extracted statement lines.")
        if kind == "trend":
            keys = list(metric_keys) or ["revenue"]
            keys = [k for k in keys if k in ("revenue", "net_profit", "profit_before_tax", "total_assets", "total_equity", "eps", "dividend_per_share", "operating_cash_flow", "borrowings_total")] or ["revenue"]
            for r_ in ratio_keys:
                if r_ in nlq.TREND_KEY and nlq.TREND_KEY[r_] not in keys:
                    keys.append(nlq.TREND_KEY[r_])
            for d in analysed:
                evidence += _trend_findings(run, d, keys)
            did.append(f"Read the multi-year series for {', '.join(facts.METRIC_LABEL.get(k, k) for k in keys)} for {_names(analysed)}.")
            if not evidence:                                            # no series stored: fall back to the two years that are
                for d in analysed:
                    evidence += _metric_findings(run, d, keys, False)
        if kind == "flags" or g["also_flags"]:
            ran_any = False
            for d in analysed:
                got, ran = _flag_findings(run, d, q if kind == "flags" else "")
                evidence += got
                ran_any = ran_any or ran
            if ran_any:
                did.append(f"Read the Red Flag Agent's findings for {_names(analysed)}" + (" for the area asked about." if kind == "flags" and any(re.search(rx, q.lower()) for rx, _ in FLAG_FILTERS) else "."))
        if explain and (kind in ("flags", "overview") or (kind in ("metric", "ratio") and evidence)):      # only explain a measure we actually found
            for d in analysed:
                evidence += _driver_findings(run, d)
            did.append("Checked which statement lines moved most between the previous and the latest year.")
        asks_text = kind == "text" or (explain and kind != "text") or (kind == "flags" and not any(f["kind"] == "flag" for f in evidence)
                                                                      and re.search(r"auditor|going concern|qualified|opinion|emphasis|restate", q.lower())) \
            or (kind == "flags" and not g["also_flags"] and _flag_topic(run, q))
        refused_nothing_to_show = bool(g["guards"]) and g["kind"] != "text" and not evidence      # declined asks do not fall back to a text search
        if (asks_text or not evidence) and not (g["no_explain"] and not asks_text) and not refused_nothing_to_show:
            got, cov = _text_findings(run, scope, q)
            if got:
                did.append(f"Searched the text of {_names(scope)} and kept the best-matching lines (topic coverage {cov:.0%}).")
                evidence += got
            elif kind == "text" or not evidence:
                did.append(f"Searched the text of {_names(scope)} but found no passage that covers the question.")
        fnd += evidence
        step["findings"] = fnd
        step["actions"] = did
        step["status"] = "answered" if evidence else ("declined" if fnd else "not_found")
        guard_note = (" Guard: " + ", ".join(sorted({x["kind"].replace("_", " ") for x in g["guards"]})) + ".") if g["guards"] else ""
        step["reasoning"] = (f"Treated this as a {'figure' if kind in ('metric',) else kind} question" + (f" ({scope_note})" if scope_note else "") + "." + guard_note + " " + " ".join(did)
                             + ("" if fnd else " Nothing in the documents supports an answer, so I will not guess.")).strip()
        if nlq.companies_in(q, s["docs"]):
            last = scope                                  # later "it" / "their" refers to the company just discussed
    return {"steps": s["steps"]}


def compare_node(s: dict) -> dict:
    run: Run = s["run"]
    for step in s["steps"]:
        scope = step.pop("_scope_docs", None)
        guards = step.pop("_guard_findings", [])
        if not scope:
            continue
        q = step["question"]
        comparable = {k for k, _ in facts.AMOUNT_METRICS} | facts.PER_SHARE
        focus = nlq.match_ratios(q) + [k for k in nlq.match_metrics(q)[0] if k in comparable]
        if re.search(r"red flags?|risk", q.lower()):
            focus.append("flags")
        focus = list(dict.fromkeys(focus))
        try:
            result = comparison_agent.run([d["id"] for d in scope], focus=focus or None, book=run.book)
        except ValueError as e:
            step["status"], step["reasoning"] = "not_found", f"The comparison could not be built: {e}."
            continue
        run.comparison = result
        by_label = {c["document_id"]: c["label"] for c in result["columns"]}
        fnd = []
        rows = [r for sec in result["sections"] for r in sec["rows"] if not r["key"].startswith("flags_low") and (focus or sec["id"] != "scale" or r["key"] == "revenue")]
        insight_by_key = {i["key"]: i for i in result["insights"]}
        if focus:
            for r in rows[:8]:
                cells = [c for c in r["cells"] if c["value"] is not None]
                if not cells:
                    continue
                sids = [c["source_id"] for c in cells if c["source_id"]]
                parts = " vs ".join(f"{by_label[c['document_id']]} **{c['display']}**" + (f" [{c['source_id']}]" if c["source_id"] else "") for c in cells)
                lead = ""
                if r.get("best_document_id") is not None and r["compared"]:
                    lead = f" — {by_label[r['best_document_id']]} is {'ahead' if r['higher_is_better'] else 'stronger (lower is better)'}"
                elif r.get("note"):
                    lead = f" — {r['note']}"
                fnd.append(_finding(run, "compare", None, f"**{r['label']}**: {parts}{lead}", sids, [{"sid": c["source_id"], "value": c["value"]} for c in cells if c["source_id"] and r["key"] in facts.METRIC_LABEL]))
        else:
            for ins in result["insights"][:6]:
                fnd.append(_finding(run, "compare", None, ins["text"] + "".join(f" [{i}]" for i in ins["source_ids"]), ins["source_ids"]))
        for w in result["warnings"][:3]:
            fnd.append(_finding(run, "warning", None, f"Caution: {w}", [], exempt=f"Caution: {w}"))
        step["findings"] = guards + fnd
        step["actions"] = [f"Comparison Agent: lined up {len(scope)} documents and ranked each row" + (f" for {', '.join(focus)}" if focus else "") + "."]
        step["status"] = "answered" if fnd else ("declined" if guards else "not_found")
        step["reasoning"] += " " + step["actions"][0] + " Ranking is calculated in Python; amounts are only ranked when the currency and scale are known."
    return {"steps": s["steps"]}


# ---------------------------------------------------------------- synthesis
# ---------------------------------------------------------------- synthesis
def _compose(steps: list[dict], run: "Run | None" = None, ai_text: dict[int, str] | None = None) -> str:
    """The answer, step by step. Guard notes and premise corrections always come from code; the evidence lines come from code too,
    unless ai_text holds a checked, AI-written version for that step."""
    multi = len(steps) > 1
    blocks = []
    for step in steps:
        head = f"**{step['id']}. {step['question'][:1].upper()}{step['question'][1:]}**" if multi else ""
        notes = [f"- {f['text']}" for f in step["findings"] if f["kind"] in GUARD_KINDS]
        body = [f"- {f['text']}" for f in step["findings"] if f["kind"] not in GUARD_KINDS]
        if ai_text and step["id"] in ai_text:
            body = [ln if ln.startswith("- ") else f"- {ln}" for ln in ai_text[step["id"]].split("\n") if ln.strip()]
        if not body and not notes:
            body = [f"- {NOT_FOUND}"]
        elif not body:
            body = []                                    # a refusal or correction with nothing further to show
        blocks.append("\n".join(([head] if head else []) + notes + body))
    return "\n\n".join(blocks)


DOC_SYSTEM = prompts.get("research.answer")


def _split_sentences(text: str) -> list[str]:
    out = []
    for line in text.split("\n"):
        line = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", line).strip()
        if not line or re.fullmatch(r"\*\*.*\*\*:?", line):
            continue
        out += [x for x in re.split(r"(?<=[.!?])(?:\s*\[S\d+\])*\s+(?=[A-Z*])", line) if x.strip()]
    return out


_CITE = re.compile(r"\[S\d+\]")
_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _numbers(text: str) -> list[str]:
    clean = re.sub(r"\[S\d+\]|`[^`]*`", " ", text)
    out = []
    for tok in _NUM.findall(clean):
        t = tok.rstrip(",.").replace(",", "")
        digits = t.replace(".", "")
        if (len(digits) < 3 and "." not in t) or (len(digits) == 4 and "." not in t and 1900 <= int(digits) <= 2100):
            continue
        out.append(t)
    return out


FROM_TO_RE = re.compile(r"(?:from|between)\s*[^\d\[]{0,14}?(\d[\d,]*(?:\.\d+)?)[^\d\[]{0,30}?(?:to|and|→)\s*[^\d\[]{0,14}?(\d[\d,]*(?:\.\d+)?)", re.I)
UP_WORDS = re.compile(r"\b(rose|rise|rises|rising|risen|increas\w+|grew|grow\w*|climb\w*|jump\w*|surg\w+|improv\w+|expand\w*|up)\b", re.I)
DOWN_WORDS = re.compile(r"\b(fell|fall|falls|falling|fallen|declin\w+|decreas\w+|drop\w*|shrank|shrunk|shrink\w*|plung\w+|slump\w*|dip\w*|worsen\w*|down)\b", re.I)
SPECULATION_RE = re.compile(r"\b(will|won't|would|likely|unlikely|probably|expect(?:s|ed)?|forecast\w*|predict\w*|should|recommend\w*|advis\w*|bullish|bearish|undervalued|"
                            r"overvalued|fraud\w*|manipulat\w*|definitely|certainly|guarantee\w*|deliberate\w*|intentional\w*)\b", re.I)
REASONING_WORDS = {"which", "their", "about", "between", "because", "therefore", "indicates", "suggests", "shows", "higher", "lower", "compared", "against", "while",
                   "during", "period", "previous", "latest", "figures", "reported", "company", "companies", "ratio", "ratios", "percent", "percentage", "points", "overall",
                   "stronger", "weaker", "improved", "declined", "increase", "increased", "decrease", "decreased", "growth", "shows", "rose", "fell", "risen", "fallen",
                   "means", "meaning", "implies", "leaving", "leaves", "ahead", "behind", "level", "levels", "amount", "amounts", "total", "year", "years", "since", "after",
                   "before", "above", "below", "there", "these", "those", "other", "another", "stands", "stood", "remains", "remained", "whereas", "however", "although",
                   "still", "also", "both", "each", "every", "about", "around", "approximately", "meanwhile", "equal", "equals", "roughly", "similar", "different",
                   "difference", "gap", "wider", "narrower", "larger", "smaller", "biggest", "largest", "smallest", "highest", "lowest", "weakest", "strongest", "movement"}


def _stems(text: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[a-z]{5,}", text.lower())}


def _assess(run: Run, sent: str, allowed: set[str] | None = None, strict: bool = False, context: str = "") -> tuple[list[str], list[str], int, int]:
    """Problems in one sentence: (issues, cited ids, numbers checked, numbers supported). strict=True adds the checks for AI-written text:
    only this part's sources may be cited, every named company must be backed by one of its own sources, no speculation, and the
    wording must be supported by what the cited sources say."""
    valid = {x["id"] for x in run.book.items}
    issues: list[str] = []
    ids = re.findall(r"\[(S\d+)\]", sent)
    bad = [i for i in ids if i not in valid]
    if bad:
        issues.append(f"unknown source {bad[0]}")
    elif not ids:
        issues.append(f"uncited sentence: “{sent[:60]}…”")
    if allowed is not None:
        stray = [i for i in ids if i in valid and i not in allowed]
        if stray:
            issues.append(f"{stray[0]} belongs to a different part of the question")
    good = [i for i in ids if i in valid]
    pool_raw = " ".join(t for i in good for t in run.evidence.get(i, []))
    pool = re.sub(r"(?<=\d),(?=\d)", "", pool_raw)
    nums = ok = 0
    for n in _numbers(sent):
        nums += 1
        if n in pool or any(abs(float(n) - float(x)) < 0.051 for x in re.findall(r"\d+(?:\.\d+)?", pool) if float(x) >= 10 and float(n) >= 10 and "." in n):
            ok += 1
        else:
            issues.append(f"number {n} is not in the cited sources")
    if strict and good:
        cited_companies = {(run.book.get(i) or {}).get("company") for i in good}
        for d in run.docs:
            name = d.get("company")
            if name and re.search(rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])", sent) and name not in cited_companies:
                issues.append(f"{name} is named but none of the cited sources is from {name}")
        plain = re.sub(r"`[^`]*`|\[S\d+\]", " ", sent)
        for m in SPECULATION_RE.finditer(plain):
            if m.group(0).lower() not in pool_raw.lower():
                issues.append(f"unsupported claim word “{m.group(0)}”")
                break
        ft = FROM_TO_RE.search(plain)
        if ft:                                                   # "fell from 800 to 1,000": the words must agree with the numbers
            a, b = (float(x.replace(",", "")) for x in ft.groups())
            up, down = bool(UP_WORDS.search(plain)), bool(DOWN_WORDS.search(plain))
            if a != b and ((down and not up and b > a) or (up and not down and b < a)):
                issues.append("the direction of change contradicts the figures")
        content = [w for w in re.findall(r"[a-z]{5,}", plain.lower()) if w not in REASONING_WORDS]
        if len(content) >= 3:
            known = _stems(pool_raw) | _stems(context) | {w[:5] for w in re.findall(r"[a-z]{5,}", " ".join(facts.label(d).lower() for d in run.docs))}
            miss = [w for w in content if w[:5] not in known]
            if len(miss) / len(content) > 0.4:
                issues.append(f"wording not supported by the cited sources: {', '.join(miss[:3])}")
    return issues, ids, nums, ok


def _check(run: Run, answer: str) -> dict:
    """Grounding check of a finished answer. Passes only if every claim sentence is cited with a real source id and every
    number can be found in the evidence behind the ids it cites."""
    issues, sentences, cited, nums, nums_ok = [], 0, 0, 0, 0
    for sent in _split_sentences(answer):
        plain = re.sub(r"\*\*|`", "", sent)
        if sent.startswith(NOT_FOUND) or sent.lower().startswith(("i couldn't find", "i could not find")) \
                or any(plain.strip(" .") and plain.strip(" .") in re.sub(r"\*\*|`", "", e) for e in run.exempt):
            continue
        sentences += 1
        found, ids, n, ok = _assess(run, sent)
        issues += found
        nums += n
        nums_ok += ok
        if ids and not any(i.startswith("unknown") for i in found):
            cited += 1
    return {"passed": not issues, "sentences": sentences, "cited_sentences": cited, "numbers_checked": nums, "numbers_supported": nums_ok, "issues": issues[:6]}


def _check_part(run: Run, step: dict, text: str, question: str) -> list[str]:
    """Strict check of the AI-written text for one part of the question."""
    allowed = {i for f in step["findings"] if f["kind"] not in GUARD_KINDS for i in f["source_ids"]}
    context = question + " " + " ".join(f["text"] for f in step["findings"])
    issues = []
    for sent in _split_sentences(text):
        if sent.lower().startswith(("i couldn't find", "i could not find")):
            continue
        found, _, _, _ = _assess(run, sent, allowed=allowed, strict=True, context=context)
        issues += found
    if not _split_sentences(text):
        issues.append("empty answer")
    return issues[:4]


def _parse_parts(raw: str, wanted: list[int]) -> dict[int, str]:
    body = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.M).strip()
    try:
        data = json.loads(body)
    except ValueError:
        return {wanted[0]: body} if len(wanted) == 1 and body and not body.startswith("{") else {}
    out = {}
    if isinstance(data, dict):
        for k, v in data.items():
            if str(k).isdigit() and int(k) in wanted:
                out[int(k)] = "\n".join(str(x) for x in v) if isinstance(v, list) else str(v)
    return out


def _ask_llm(run: Run, steps: list[dict], question: str, feedback: dict[int, list[str]] | None = None) -> dict[int, str] | None:
    blocks = []
    for st in steps:
        notes = [f["text"] for f in st["findings"] if f["kind"] in GUARD_KINDS]
        ev = [f for f in st["findings"] if f["kind"] not in GUARD_KINDS]
        ids = sorted({i for f in ev for i in f["source_ids"]}, key=lambda x: int(x[1:]))
        blocks.append(f"Part {st['id']}: {st['question']}\nSources you may cite for this part: {', '.join(f'[{i}]' for i in ids) or 'none'}")
        if notes:
            blocks.append("Already told to the reader (do not repeat or contradict):\n" + "\n".join(f"  * {n}" for n in notes))
        blocks.append("Findings:\n" + "\n".join(f"  - {f['text']}" for f in ev))
        if feedback and feedback.get(st["id"]):
            blocks.append("Your previous attempt for this part was rejected: " + "; ".join(feedback[st["id"]]) + ". Rewrite it using only the findings.")
    used = {i for st in steps for f in st["findings"] if f["kind"] not in GUARD_KINDS for i in f["source_ids"]}
    src = "\n".join(f"[{s['id']}] {s['label']}: {s['snippet']}" for s in run.book.items if s["id"] in used)
    try:
        raw = llm.generate(DOC_SYSTEM, f"Original question: {question}\n\n" + "\n\n".join(blocks) + f"\n\nSources:\n{src}", max_tokens=1100, temperature=0.0)
    except llm.LLMError as e:
        log.info("AI synthesis unavailable: %s", e)
        return None
    return _parse_parts(raw, [st["id"] for st in steps])


def synthesize_node(s: dict) -> dict:
    run: Run = s["run"]
    steps = s["steps"]
    offline = _compose(steps)
    eligible = [st for st in steps if any(f["kind"] not in GUARD_KINDS for f in st["findings"])]
    if not llm.enabled() or not eligible:
        return {"answer": offline, "mode": "research-extract", "ai_note": None, "ai_parts": 0}
    accepted: dict[int, str] = {}
    feedback: dict[int, list[str]] = {}
    unavailable = False
    todo = eligible
    for attempt in range(2):                      # one retry, with the reasons the first try was rejected
        got = _ask_llm(run, todo, s["question"], feedback if attempt else None)
        if got is None:
            unavailable = True
            break
        for st in todo:
            text = got.get(st["id"])
            problems = _check_part(run, st, text, s["question"]) if text else ["no answer for this part"]
            if problems:
                feedback[st["id"]] = problems
            else:
                accepted[st["id"]] = text
                feedback.pop(st["id"], None)
        todo = [st for st in eligible if st["id"] not in accepted]
        if not todo:
            break
    if not accepted:
        why = "The AI service was unavailable" if unavailable else f"The written answer failed the grounding check ({next(iter(feedback.values()))[0]})"
        return {"answer": offline, "mode": "research-extract", "ai_note": f"{why}, so the answer is composed directly from the findings.", "ai_parts": 0}
    note = None
    if todo:
        note = (f"{len(todo)} of {len(eligible)} parts failed the grounding check and are shown as retrieved ({next(iter(feedback.values()))[0]}).")
    return {"answer": _compose(steps, ai_text=accepted), "mode": "research-ai", "ai_note": note, "ai_parts": len(accepted)}


# ---------------------------------------------------------------- verification
def verify_node(s: dict) -> dict:
    run: Run = s["run"]
    v = _check(run, s["answer"])
    # every stored figure quoted in a finding must really be printed in the row it cites
    src = {x["id"]: x for x in run.book.items}
    total, ok = 0, 0
    for st in s["steps"]:
        for f in st["findings"]:
            for c in f["checks"]:
                if c["value"] is None or c["sid"] not in src:
                    continue
                total += 1
                if facts.number_in_text(c["value"], src[c["sid"]]["snippet"]) or src[c["sid"]]["kind"] == "trend":
                    ok += 1
    v["source_checks"], v["source_checks_ok"] = total, ok
    if ok < total:
        v["passed"] = False
        v["issues"].append(f"{total - ok} figure(s) could not be matched to their cited row")
    used = sorted({i for i in re.findall(r"\[(S\d+)\]", s["answer"])}, key=lambda x: int(x[1:]))
    sources = [src[i] for i in used if i in src]
    return {"verification": v, "sources_used": sources}


# =============================================================================== public API
def _graph():
    g = StateGraph()
    g.add_node("plan", plan_node)
    g.add_node("retrieve", retrieve_node)
    g.add_node("compare", compare_node)
    g.add_node("synthesize", synthesize_node)
    g.add_node("verify", verify_node)
    g.set_entry_point("plan")
    g.add_edge("plan", "retrieve")
    g.add_edge("retrieve", "compare")
    g.add_edge("compare", "synthesize")
    g.add_edge("synthesize", "verify")
    g.add_edge("verify", END)
    return g.compile()


GRAPH = _graph()


def _suggestions(docs: list[dict], steps: list[dict]) -> list[str]:
    asked = " ".join(s["question"].lower() for s in steps)
    out = []
    if len(docs) >= 2 and not any(s["intent"] == "compare" for s in steps):
        out.append(f"Compare {docs[0]['company'] or 'them'} and {docs[1]['company'] or 'the others'} on margins and leverage")
    if "red flag" not in asked:
        out.append("What are the main red flags?")
    if "trend" not in asked and "cagr" not in asked:
        out.append("Show the revenue trend over the years")
    if "debt" not in asked and "leverage" not in asked:
        out.append("How much debt does each company carry?")
    if "auditor" not in asked:
        out.append("Is there an auditor qualification or emphasis of matter?")
    return out[:4]


def run(question: str, doc_ids: list[int], history: list[dict] | None = None) -> dict:
    t0 = time.perf_counter()
    question = (question or "").strip()
    if not question:
        raise ValueError("Type a question")
    docs = facts.analysed_documents(list(dict.fromkeys(doc_ids)))
    if not docs:
        raise ValueError("Choose at least one indexed document")
    state = {"question": question[:1500], "docs": docs, "history": [h for h in (history or []) if isinstance(h, dict)][-6:], "run": Run(docs)}
    out = GRAPH.invoke(state)
    steps = out["steps"]
    for st in steps:
        st.pop("_scope_docs", None)
    found = any(f["kind"] not in GUARD_KINDS for st in steps for f in st["findings"])
    declined = any(g["severity"] == "refuse" for st in steps for g in st.get("guards", []))
    guards = [{"step": st["id"], **g} for st in steps for g in st.get("guards", [])]
    return {"answer": out["answer"], "found": found, "declined": declined, "guards": guards, "ai_parts": out.get("ai_parts", 0), "mode": out["mode"], "ai_note": out.get("ai_note"), "planned_by": out["planned_by"],
            "steps": [{k: v for k, v in st.items() if k != "findings"} | {"findings": [{"kind": f["kind"], "text": f["text"], "source_ids": f["source_ids"]} for f in st["findings"]]} for st in steps],
            "sources": out["sources_used"], "all_sources": out["run"].book.items, "comparison": out["run"].comparison, "verification": out["verification"],
            "scope": [{"id": d["id"], "label": _dlabel(d)} for d in docs], "suggestions": _suggestions(docs, steps), "elapsed_s": round(time.perf_counter() - t0, 3)}
