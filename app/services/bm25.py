"""Keyword ranking (BM25) in pure Python: works offline, no model download, no compiled libraries."""
import math
import re
from collections import Counter

_TOKEN = re.compile(r"[a-z0-9]+")
STOP = {"the", "a", "an", "of", "and", "or", "to", "in", "on", "for", "by", "with", "is", "are", "was", "were",
        "be", "as", "at", "this", "that", "it", "its", "from", "what", "which", "how", "much", "did", "do", "does"}


def tokenize(text: str) -> list[str]:
    out = []
    for t in _TOKEN.findall(text.lower()):
        if t in STOP:
            continue
        if len(t) > 4 and t.endswith("s") and not t.endswith("ss"):
            t = t[:-1]                       # crude plural stemming: "borrowings" ~ "borrowing"
        out.append(t)
    return out


# Words people use in questions that annual reports express differently. Each match adds the report's wording to the query at half weight,
# so the exact words the person typed still count most. Kept short and finance-specific on purpose: a wide thesaurus adds noise.
EXPANSIONS = [
    (r"\bturnover\b|\btop[- ]line\b", "revenue sales"), (r"\bsales\b", "revenue"),
    (r"\bdebts?\b|\bindebtedness\b|\bleverage\b", "borrowings loans"), (r"\blenders?\b|\bcreditors?\b", "banks borrowings loans"),
    (r"\brepa(?:y|id|yment)s?\b", "repayment repaid borrowings"), (r"\bnet worth\b|\bshareholders? (?:funds|money)\b", "total equity shareholders funds"),
    (r"\bcapex\b|\bcapital spending\b|\binvestment in (?:plant|assets)\b", "capital expenditure purchase property plant equipment"),
    (r"\bcurrency\b|\bforex\b|\bfx\b|\bexchange rates?\b", "foreign exchange"),
    (r"\binterest (?:cost|expense|burden)s?\b", "finance costs"), (r"\bpat\b|\bprofit after tax\b|\bbottom[- ]line\b|\bearnings\b", "profit year net income"),
    (r"\bpbt\b", "profit before tax"), (r"\bebit\b|\boperating income\b", "operating profit"),
    (r"\bauditors?\b", "audit auditor opinion"), (r"\bgoing concern\b", "going concern material uncertainty"),
    (r"\btax (?:demand|dispute|claim)s?\b", "income tax demand contested contingent liabilities"), (r"\bcontingenc(?:y|ies)\b", "contingent liabilities claims"),
    (r"\bpayout\b|\bdistribution to shareholders\b", "dividend per share"), (r"\battrition\b|\bstaff (?:churn|leaving)\b", "attrition employee turnover"),
    (r"\bcash generated\b|\boperating cash\b", "net cash operating activities"), (r"\bdealings\b|\bpromoter group\b", "related party transactions"),
    (r"\bboard members?\b|\bwho sits\b|\bdirectors\b", "board directors committee"), (r"\bheadcount\b|\bworkforce\b|\bstaff\b", "employees headcount"),
    (r"\bclients?\b|\bcustomers?\b", "customers clients concentration"), (r"\bliquidity\b|\bcash position\b", "liquidity cash equivalents working capital"),
    (r"\bfraud\b|\birregularit(?:y|ies)\b", "fraud irregularities investigation"), (r"\blawsuits?\b|\blitigation\b", "legal proceedings litigation claims"),
]


def expand(query: str) -> list[str]:
    """Extra terms (report wording) for the words in a question, not already in it."""
    q = query.lower()
    have = set(tokenize(query))
    extra: list[str] = []
    for pat, words in EXPANSIONS:
        if re.search(pat, q):
            extra += [t for t in tokenize(words) if t not in have and t not in extra]
    return extra


def term_freqs(text: str) -> tuple[Counter, int]:
    toks = tokenize(text)
    return Counter(toks), len(toks)


def rank(query: str, chunks: list, k1: float = 1.5, b: float = 0.75, expand_terms: bool = True) -> list[tuple[int, float]]:
    """chunks: objects with .tf (Counter), .length and (optionally) .text. Returns [(index, score)] best first, score > 0 only.
    Query words count fully, thesaurus terms half; a chunk that contains two query words next to each other (a phrase such as
    "going concern") gets a bonus, so a phrase beats the same words scattered over a page."""
    seq = tokenize(query)
    q_terms = set(seq)
    weights = {t: 1.0 for t in q_terms}
    if expand_terms:
        for t in expand(query):
            weights.setdefault(t, 0.5)
    n = len(chunks)
    if not q_terms or n == 0:
        return []
    avg = (sum(c.length for c in chunks) / n) or 1.0
    idf = {}
    for t in weights:
        df = sum(1 for c in chunks if t in c.tf)
        idf[t] = math.log(1 + (n - df + 0.5) / (df + 0.5))
    bigrams = [f"{a} {b_}" for a, b_ in zip(seq, seq[1:])]
    scored = []
    for i, c in enumerate(chunks):
        s = 0.0
        for t, w in weights.items():
            f = c.tf.get(t, 0)
            if f:
                s += w * idf[t] * (f * (k1 + 1)) / (f + k1 * (1 - b + b * c.length / avg))
        if s > 0:
            text = getattr(c, "text", "").lower()
            hits = sum(1 for bg in bigrams if bg in text) if bigrams and text else 0
            s *= 1 + 0.3 * min(hits, 3)
            scored.append((i, s))
    scored.sort(key=lambda x: x[1], reverse=True)
    return scored
