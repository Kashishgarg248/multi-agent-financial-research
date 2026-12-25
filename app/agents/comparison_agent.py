"""Comparison Agent: cross-references the figures the Extraction Agent stored for two or more documents and lays them side by side.

No AI is involved. Every cell is a stored figure or a Python-calculated ratio with its page and verbatim row, so each can be cited.

What it adds beyond a plain table
  * momentum   every cell also shows the change from the previous year and whether that is an improvement
  * peer view  the peer median per row, and outliers when three or more companies are compared
  * scorecard  an equal-weight tally per category (profitability, growth, leverage and liquidity, balance-sheet structure, cash,
               risk) and an overall ranking, with the method stated and "too close to call" when the gap is small
  * series     multi-year revenue and profit series indexed to 100 so differently sized companies can be compared
  * coverage   how much of the table each document could fill, and a warning when the ranking rests on thin data
  * insights   plain-language findings (overall position, leaders, who is improving, outliers, red flags), each with its sources

Amounts are put on a common scale only when the currency matches. Mismatches (different fiscal years, consolidated vs standalone,
different currencies, missing or low-confidence figures) are reported as warnings instead of hidden."""
import statistics

from app.services import facts
from app.services.sourcebook import SourceBook

SECTIONS = [
    ("scale", "Scale", [("m", "revenue"), ("m", "profit_before_tax"), ("m", "net_profit"), ("m", "operating_cash_flow"),
                        ("m", "total_assets"), ("m", "total_equity"), ("m", "cash")]),
    ("profitability", "Profitability and returns", [("r", "net_margin_pct"), ("r", "operating_margin_pct"), ("r", "roe_pct"), ("r", "roa_pct")]),
    ("growth", "Growth", [("r", "revenue_growth_pct"), ("r", "net_profit_growth_pct"), ("r", "revenue_cagr_pct"), ("r", "net_profit_cagr_pct")]),
    ("leverage", "Leverage and liquidity", [("r", "debt_to_equity"), ("r", "current_ratio"), ("r", "interest_coverage"), ("r", "contingent_to_equity_pct")]),
    ("structure", "Balance-sheet structure", [("r", "equity_ratio_pct"), ("r", "debt_to_assets_pct"), ("r", "cash_to_assets_pct"), ("r", "asset_turnover")]),
    ("cash", "Cash generation", [("r", "ocf_to_net_profit"), ("r", "free_cash_flow")]),
    ("per_share", "Per share", [("m", "eps"), ("m", "dividend_per_share")]),
]
HIGHER_BETTER = dict(facts.AMOUNT_METRICS)
HIGHER_BETTER.update({"eps": True, "dividend_per_share": True})
INSIGHT_ORDER = ["net_margin_pct", "operating_margin_pct", "roe_pct", "revenue_growth_pct", "debt_to_equity", "current_ratio",
                 "interest_coverage", "ocf_to_net_profit", "revenue_cagr_pct", "net_profit_growth_pct"]
MOMENTUM_KEYS = ["net_margin_pct", "operating_margin_pct", "roe_pct", "debt_to_equity", "current_ratio", "interest_coverage"]
# which rows feed which scorecard category (absolute size and per-share rows are not scored: bigger is not better)
SCORE_CATEGORIES = [
    ("profitability", "Profitability", {"net_margin_pct", "operating_margin_pct", "roe_pct", "roa_pct"}),
    ("growth", "Growth", {"revenue_growth_pct", "net_profit_growth_pct", "revenue_cagr_pct", "net_profit_cagr_pct"}),
    ("leverage", "Leverage and liquidity", {"debt_to_equity", "current_ratio", "interest_coverage"}),
    ("structure", "Balance-sheet structure", {"equity_ratio_pct", "debt_to_assets_pct", "asset_turnover"}),
    ("cash", "Cash generation", {"ocf_to_net_profit"}),
    ("risk", "Risk", {"flags_high", "flags_medium"}),
]
def _tie(a: float, b: float, kind: str) -> bool:
    """Values this close are treated as equal: a 0.1-point margin gap is not a win."""
    gap = abs(a - b)
    if kind == "count":
        return gap == 0
    if gap <= (0.5 if kind == "pct" else 0.05 if kind == "x" else 0.0) and kind in ("pct", "x"):
        return True
    return gap <= 0.02 * max(abs(a), abs(b), 1e-9)


CLOSE_CALL = 5.0          # score points: below this gap the agent says "too close to call"
SERIES_METRICS = [("revenue", "Revenue"), ("net_profit", "Net profit")]


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _lower(label: str) -> str:
    return " ".join(w if any(ch.isupper() for ch in w[1:]) or w.strip("()").isupper() else w.lower() for w in label.split())


# ------------------------------------------------------------------ cells
def _cell(doc: dict, f: dict, kind: str, key: str, book: SourceBook) -> dict:
    """One table cell: {document_id, value, display, source_id, page, quote, confidence, millions, currency, previous}."""
    cell = {"document_id": doc["id"], "value": None, "display": "-", "source_id": None, "page": None, "quote": None, "confidence": None,
            "millions": None, "currency": None, "unit": None, "previous": None}
    if kind == "m":
        m = facts.usable_metric(f, key)
        if not m:
            raw = f["metrics"].get((key, "current"))
            if raw and raw["value"] is not None:                       # found but not trusted
                cell.update(confidence="low", note=raw["warning"] or "Low-confidence figure, not used.")
            return cell
        per_share = key in facts.PER_SHARE
        cell.update(value=m["value"], unit=m["unit"], page=m["page"], quote=m["quote"], confidence=m["confidence"], display=facts.fmt_amount(m["value"], m["unit"]))
        prev = facts.usable_metric(f, key, "previous")
        if prev and prev["unit"] == m["unit"]:
            cell["previous"] = prev["value"]
        if not per_share:
            cell["millions"], cell["currency"] = facts.to_millions(m["value"], m["unit"])
        else:
            cell["currency"] = facts.parse_unit(m["unit"])[0]
        cell["source_id"] = book.add(doc, m["page"], m["quote"])
        return cell
    r = f["ratios"].get((key, "current"))
    if not r:
        return cell
    page, quote = facts.ratio_source(f, key)
    kind_ = facts.RATIO_INFO.get(key, ("", "amount", None))[1]
    cell.update(value=r["value"], page=page, quote=quote, confidence="high", formula=r["formula"], display=facts.fmt_ratio(key, r["value"]))
    prev = f["ratios"].get((key, "previous"))
    if prev:
        cell["previous"] = prev["value"]
    if kind_ == "amount":
        fm = f["metrics"].get(tuple(r["inputs"][0])) if r["inputs"] else None
        cell["unit"] = fm["unit"] if fm else None
        cell["millions"], cell["currency"] = facts.to_millions(r["value"], cell["unit"])
        cell["display"] = facts.fmt_amount(r["value"], cell["unit"])
    if not quote and key.endswith("_cagr_pct"):
        t = f["trends"].get(key[: -len("_cagr_pct")])
        if t and t["quote"]:
            page, quote = t["page"], f"[p.{t['page']}] {t['quote']}"
            cell.update(page=page, quote=quote)
    if quote:
        cell["source_id"] = book.add(doc, page, quote.split(" || ")[0].split("] ", 1)[-1])
    return cell


def _momentum(row: dict) -> None:
    """Adds the change from the previous year to every cell and says whether it is an improvement for that measure."""
    kind, hb = row["kind"], row["higher_is_better"]
    for c in row["cells"]:
        c["change"] = c["trend"] = c["improved"] = c["delta"] = None
        if c["value"] is None or c["previous"] is None:
            continue
        if kind == "pct":
            d = c["value"] - c["previous"]
            c["change"] = f"{d:+.1f} pts"
        elif kind == "x":
            d = c["value"] - c["previous"]
            c["change"] = f"{d:+.2f}x"
        elif kind == "amount" and c["previous"]:
            d = (c["value"] - c["previous"]) / abs(c["previous"]) * 100
            c["change"] = f"{d:+.1f}%"
        else:
            continue
        c["delta"] = d
        flat = abs(d) < (0.05 if kind in ("pct", "x") else 0.5)
        c["trend"] = "flat" if flat else "up" if d > 0 else "down"
        c["improved"] = None if (hb is None or flat) else (d > 0) == bool(hb)


# ------------------------------------------------------------------ ranking and peer statistics
def _rank(row: dict) -> None:
    """Marks the best and worst cell of a row, a performance rank for each cell, and whether the values can be compared at all."""
    vals = [c for c in row["cells"] if c["value"] is not None]
    row["compared"] = len(vals) >= 2
    if row["kind"] == "amount":
        currencies = {c["currency"] for c in vals}
        scales_known = all(c["millions"] is not None for c in vals)
        if len(currencies) > 1 or not scales_known or None in currencies:
            row["compared"] = False
            row["note"] = ("Reported in different currencies, so sizes are not ranked." if len(currencies - {None}) > 1
                           else "The unit was not detected for every document, so sizes are not ranked.")
        key = (lambda c: c["millions"]) if row["compared"] else None
    else:
        key = lambda c: c["value"]
    row["best_document_id"] = row["worst_document_id"] = None
    row["median"] = row["median_display"] = None
    row["outliers"] = []
    if not row["compared"] or key is None:
        return
    ordered = sorted(vals, key=key, reverse=True)
    for i, c in enumerate(ordered, start=1):
        c["rank"] = i
    hb = row["higher_is_better"]
    kind_ = row["kind"]
    if hb is not None:
        for c in vals:                                                # best first; values within the tolerance share a rank
            c["perf_rank"] = 1 + sum(1 for o in vals if not _tie(key(o), key(c), kind_) and (key(o) > key(c) if hb else key(o) < key(c)))
        row["n_ranked"] = len(vals)
        row["decisive"] = any(c["perf_rank"] > 1 for c in vals)
        if row["decisive"]:
            best = min(vals, key=lambda c: (c["perf_rank"], -key(c) if hb else key(c)))
            worst = max(vals, key=lambda c: (c["perf_rank"], key(c) if hb else -key(c)))
            row["best_document_id"], row["worst_document_id"] = best["document_id"], worst["document_id"]
        else:
            row["note"] = "The values are within a rounding distance of each other, so nobody leads."
    row["leader_document_id"] = ordered[0]["document_id"]
    nums = [key(c) for c in vals]
    row["median"] = statistics.median(nums)
    if row["kind"] in ("pct", "x"):
        row["median_display"] = facts.fmt_ratio(row["key"], row["median"])
    if len(vals) >= 3 and row["kind"] in ("pct", "x"):                 # with two companies a "peer median" is just their mean
        tol = max(abs(row["median"]) * 0.25, 5.0 if row["kind"] == "pct" else 0.5)
        row["outliers"] = [c["document_id"] for c in vals if abs(key(c) - row["median"]) > tol]


def _risk_rows(docs: list[dict], fl: dict) -> list[dict]:
    rows = []
    for sev, name in (("high", "High-severity red flags"), ("medium", "Medium-severity red flags"), ("low", "Low-severity red flags")):
        cells = []
        for d in docs:
            n = sum(1 for x in fl[d["id"]]["flags"] if x["severity"] == sev)
            cells.append({"document_id": d["id"], "value": float(n), "display": str(n), "source_id": None, "page": None, "quote": None,
                          "confidence": "high", "previous": None})
        row = {"key": f"flags_{sev}", "label": name, "kind": "count", "higher_is_better": False, "cells": cells, "scored": sev != "low"}
        _rank(row)
        _momentum(row)
        rows.append(row)
    return rows


# ------------------------------------------------------------------ scorecard
def _scorecard(docs: list[dict], sections: list[dict]) -> dict:
    """Equal-weight tally. For every scored row a company earns 100 for the best value down to 0 for the worst (shared on ties);
    a category score is the mean over the rows the company has, and the overall score is the mean over its categories."""
    rows = {r["key"]: r for s in sections for r in s["rows"] if r.get("scored", True)}
    cats, per_doc = [], {d["id"]: {} for d in docs}
    for cid, title, keys in SCORE_CATEGORIES:
        used = [rows[k] for k in keys if k in rows and rows[k]["compared"] and rows[k].get("n_ranked", 0) >= 2 and rows[k].get("decisive")]
        if not used:
            continue
        entry = {"id": cid, "title": title, "rows": [r["key"] for r in used], "leader_document_id": None}
        for d in docs:
            pts, wins, losses = [], 0, 0
            for r in used:
                c = next((c for c in r["cells"] if c["document_id"] == d["id"]), None)
                if c is None or c["value"] is None or "perf_rank" not in c:
                    continue
                n = r["n_ranked"]
                pts.append((n - c["perf_rank"]) / (n - 1) * 100)
                wins += r["best_document_id"] == d["id"]
                losses += r["worst_document_id"] == d["id"]
            if pts:
                per_doc[d["id"]][cid] = {"score": round(sum(pts) / len(pts), 1), "rows_used": len(pts), "wins": wins, "losses": losses}
        scored = sorted(((v[cid]["score"], i) for i, v in per_doc.items() if cid in v), reverse=True)
        if len(scored) >= 2 and scored[0][0] - scored[1][0] >= CLOSE_CALL:
            entry["leader_document_id"] = scored[0][1]
        cats.append(entry)
    overall = {i: round(sum(c["score"] for c in v.values()) / len(v), 1) for i, v in per_doc.items() if v}
    ranking = sorted(overall, key=lambda i: overall[i], reverse=True)
    gap = overall[ranking[0]] - overall[ranking[1]] if len(ranking) >= 2 else None
    return {"categories": cats, "scores": per_doc, "overall": overall, "ranking": ranking, "gap": gap,
            "verdict": ("too_close" if gap < CLOSE_CALL else "clear") if gap is not None else "insufficient_data",
            "method": "For each measure the best company scores 100 and the weakest 0 (ties share a score). A category is the average of its measures, "
                      "and the overall score is the average of the categories, all weighted equally. It summarises this table; it is not investment advice."}


# ------------------------------------------------------------------ multi-year series
def _series(docs: list[dict], fl: dict) -> list[dict]:
    out = []
    for key, title in SERIES_METRICS:
        lines = []
        for d in docs:
            t = fl[d["id"]]["trends"].get(key)
            if not t or t["kind"] != "table" or len(t["points"]) < 3 or not t["points"][0]["value"] or t["points"][0]["value"] <= 0:
                continue
            base = t["points"][0]["value"]
            lines.append({"document_id": d["id"], "label": facts.label(d), "unit": t["unit"], "page": t["page"],
                          "points": [{"label": p["label"], "value": p["value"], "index": round(p["value"] / base * 100, 1)} for p in t["points"]]})
        if len(lines) >= 2:
            aligned = len({tuple(p["label"] for p in ln["points"]) for ln in lines}) == 1
            out.append({"metric": key, "title": f"{title}, indexed to 100 at the start of each series", "aligned": aligned, "series": lines})
    return out


# ------------------------------------------------------------------ insights
def _cells(row: dict) -> dict:
    return {c["document_id"]: c for c in row["cells"] if c["value"] is not None}


def _insights(docs: list[dict], fl: dict, sections: list[dict], scorecard: dict, book: SourceBook) -> list[dict]:
    """Plain-language findings, all computed in Python from the table (never invented); each cites the cells it used."""
    by_key = {r["key"]: r for s in sections for r in s["rows"]}
    name = {d["id"]: facts.label(d) for d in docs}
    out, leaders, momentum, outliers, risk = [], [], [], [], []

    def ids(*cells):
        return [c["source_id"] for c in cells if c and c.get("source_id")]

    # overall position
    if scorecard["verdict"] in ("clear", "too_close") and len(scorecard["ranking"]) >= 2:
        top, last = scorecard["ranking"][0], scorecard["ranking"][-1]
        second = scorecard["ranking"][1]
        ov = scorecard["overall"]
        led = [c["title"].lower() for c in scorecard["categories"] if c["leader_document_id"] == top]
        src = []
        for key in ("net_margin_pct", "debt_to_equity", "revenue_growth_pct", "roe_pct"):
            r = by_key.get(key)
            if r and r["compared"]:
                cs = _cells(r)
                src += ids(cs.get(top), cs.get(last))
            if len(src) >= 4:
                break
        if scorecard["verdict"] == "too_close":
            text = f"{name[top]} and {name[second]} are too close to call overall ({ov[top]:.0f} and {ov[second]:.0f} out of 100 on an equal-weight tally)."
        else:
            text = f"{name[top]} ranks first overall with {ov[top]:.0f} out of 100 against {ov[last]:.0f} for {name[last]}" + (f", leading in {_join(led)}." if led else ".")
        out.append({"key": "overall", "text": text, "source_ids": list(dict.fromkeys(src)), "best": top, "worst": last})
    rev = by_key.get("revenue")
    if rev and rev["compared"] and rev.get("leader_document_id") is not None:
        cells = sorted((c for c in rev["cells"] if c["millions"] is not None), key=lambda c: c["millions"], reverse=True)
        top, low = cells[0], cells[-1]
        if low["millions"]:
            out.append({"key": "revenue", "text": f"{name[top['document_id']]} is the largest by revenue ({top['display']}), "
                        f"{top['millions'] / low['millions']:.1f} times {name[low['document_id']]} ({low['display']}).",
                        "source_ids": ids(top, low), "best": top["document_id"], "worst": low["document_id"]})
    for key in INSIGHT_ORDER:
        row = by_key.get(key)
        if not row or not row["compared"] or row["best_document_id"] is None:
            continue
        cells = _cells(row)
        b, w = cells[row["best_document_id"]], cells[row["worst_document_id"]]
        higher = row["higher_is_better"]
        gap = ""
        if row["kind"] == "pct":
            gap = f", {abs(b['value'] - w['value']):.1f} percentage points {'ahead of' if higher else 'below'} {name[w['document_id']]} ({w['display']})"
        elif row["kind"] == "x":
            gap = f" versus {w['display']} at {name[w['document_id']]}"
        leaders.append({"key": key, "text": f"{name[b['document_id']]} has the {'highest' if higher else 'lowest'} {_lower(row['label'])} at {b['display']}{gap}.",
                    "source_ids": ids(b, w), "best": b["document_id"], "worst": w["document_id"]})
    # who is getting better or worse
    shown = 0
    for key in MOMENTUM_KEYS:
        row = by_key.get(key)
        if not row or shown >= 2:
            continue
        cells = _cells(row)
        better = [c for c in cells.values() if c["improved"] is True]
        worse = [c for c in cells.values() if c["improved"] is False]
        if better and worse:
            b = max(better, key=lambda c: abs(c["delta"]))
            w = max(worse, key=lambda c: abs(c["delta"]))
            fmt = lambda c: f"{c['change'].lstrip('+-')} ({facts.fmt_ratio(key, c['previous'])} to {c['display']})"
            momentum.append({"key": f"momentum_{key}", "text": f"{_lower(row['label']).capitalize()} is moving in opposite directions: {name[b['document_id']]} improved by "
                        f"{fmt(b)} while {name[w['document_id']]} worsened by {fmt(w)}.", "source_ids": ids(b, w), "best": b["document_id"], "worst": w["document_id"]})
            shown += 1
    # outliers against the peer group (needs three or more companies)
    for key, row in by_key.items():
        if row.get("outliers") and row["higher_is_better"] is not None:
            cells = _cells(row)
            did = row["outliers"][0]
            c = cells[did]
            outliers.append({"key": f"outlier_{key}", "text": f"{name[did]} stands apart on {_lower(row['label'])} at {c['display']}, against a peer median of {row['median_display']}.",
                        "source_ids": ids(c), "best": None, "worst": did})
            break
    hi = by_key.get("flags_high")
    if hi and hi["compared"]:
        cells = sorted(hi["cells"], key=lambda c: c["value"], reverse=True)
        if cells[0]["value"] > cells[-1]["value"]:
            top_doc = next(d for d in docs if d["id"] == cells[0]["document_id"])
            top_flag = next((x for x in fl[top_doc["id"]]["flags"] if x["severity"] == "high" and x["page"]), None)
            flag_ids = [book.add(top_doc, top_flag["page"], top_flag["quote"] or top_flag["description"], "red_flag")] if top_flag else []
            risk.append({"key": "flags", "text": f"{name[cells[0]['document_id']]} has the most high-severity red flags ({int(cells[0]['value'])}), "
                        f"against {int(cells[-1]['value'])} at {name[cells[-1]['document_id']]}.", "source_ids": flag_ids,
                        "best": cells[-1]["document_id"], "worst": cells[0]["document_id"]})
    return (out + momentum + risk + outliers + leaders)[:12]


# ------------------------------------------------------------------ warnings and coverage
def _coverage(docs: list[dict], sections: list[dict]) -> dict:
    cov = {}
    for d in docs:
        rows = [r for s in sections for r in s["rows"] if r["kind"] != "count"]
        have = sum(1 for r in rows if any(c["document_id"] == d["id"] and c["value"] is not None for c in r["cells"]))
        low = sum(1 for r in rows if any(c["document_id"] == d["id"] and c.get("confidence") == "low" for c in r["cells"]))
        cov[d["id"]] = {"rows_filled": have, "rows_total": len(rows), "coverage_pct": round(have / len(rows) * 100) if rows else 0, "low_confidence": low}
    return cov


def _warnings(docs: list[dict], fl: dict, sections: list[dict], coverage: dict, scorecard: dict, focused: bool) -> list[str]:
    w = []
    years = {d.get("fiscal_year") for d in docs if d.get("fiscal_year")}
    if len(years) > 1:
        w.append("The documents are for different fiscal years (" + ", ".join(sorted(years)) + "), so growth and size comparisons mix periods.")
    bases = {}
    for d in docs:
        m = fl[d["id"]]["metrics"].get(("revenue", "current"))
        bases[d["id"]] = m["basis"] if m else None
    shown = {b for b in bases.values() if b}
    if len(shown) > 1:
        w.append("Not every figure comes from the same basis (" + ", ".join(sorted(shown)) + "); consolidated and standalone numbers are not like for like.")
    cur = {facts.parse_unit(fl[d["id"]]["metrics"].get(("revenue", "current"), {}).get("unit"))[0] for d in docs}
    cur.discard(None)
    if len(cur) > 1:
        w.append("The documents report in different currencies (" + ", ".join(sorted(c.upper() for c in cur)) + "); only ratios are comparable, not absolute amounts.")
    for d in docs:
        if not (facts.has_figures(d) and facts.has_flags(d)):
            w.append(f"{facts.label(d)} has not finished analysis" + (" (one analysis agent failed)" if d.get("analysis_status") == "partial" else "") + ", so some figures or red flags may be missing.")
        missing = [r["label"] for s in sections if s["id"] in ("scale", "profitability") for r in s["rows"]
                   if any(c["document_id"] == d["id"] and c["value"] is None for c in r["cells"])]
        if len(missing) >= 4:
            w.append(f"{facts.label(d)}: {len(missing)} of the main figures could not be extracted (for example {', '.join(missing[:3])}). "
                     "Banks and scanned reports often look like this.")
        c = coverage[d["id"]]
        if not focused and c["coverage_pct"] < 50 and c["rows_total"]:
            w.append(f"Only {c['coverage_pct']}% of the measures could be filled for {facts.label(d)}, so its score rests on thin data.")
    if scorecard["verdict"] == "insufficient_data" and not focused:
        w.append("Too few measures overlap between the documents to rank them overall.")
    return w


# ------------------------------------------------------------------ entry point
def run(doc_ids: list[int], focus: list[str] | None = None, book: SourceBook | None = None) -> dict:
    """doc_ids: documents to compare (2 to 6). focus: optional metric/ratio keys to restrict the table to.
    book: share a SourceBook with the caller so citation ids stay unique inside one answer."""
    doc_ids = list(dict.fromkeys(doc_ids))
    if len(doc_ids) < 2:
        raise ValueError("Choose at least two documents to compare")
    if len(doc_ids) > 6:
        raise ValueError("You can compare up to six documents at a time")
    docs = facts.analysed_documents(doc_ids)
    if len(docs) < 2:
        raise ValueError("At least two of the chosen documents must be indexed")
    fl = {d["id"]: facts.load(d["id"]) for d in docs}
    book = book or SourceBook()
    want = set(focus or [])
    sections = []
    for sid, title, items in SECTIONS:
        rows = []
        for kind, key in items:
            if want and key not in want:
                continue
            if kind == "m":
                label = facts.METRIC_LABEL.get(key, key)
                row_kind = "per_share" if key in facts.PER_SHARE else "amount"
                hb = HIGHER_BETTER.get(key)
            else:
                label, row_kind, hb = facts.RATIO_INFO[key]
            cells = [_cell(d, fl[d["id"]], kind, key, book) for d in docs]
            if all(c["value"] is None for c in cells):
                continue                                              # nobody has it: leave the row out
            row = {"key": key, "label": label, "kind": row_kind, "higher_is_better": hb, "cells": cells, "scored": True}
            if row_kind == "per_share":
                cur = {c["currency"] for c in cells if c["value"] is not None}
                row["kind"] = "amount"
                for c in cells:
                    c["millions"] = c["value"] if (c["value"] is not None and len(cur) == 1 and None not in cur) else None
            _rank(row)
            _momentum(row)
            rows.append(row)
        if rows:
            sections.append({"id": sid, "title": title, "rows": rows})
    if not want or any(k.startswith("flags") or k == "red_flags" for k in want):
        sections.append({"id": "risk", "title": "Red flags", "rows": _risk_rows(docs, fl)})
    if not any(s["rows"] for s in sections):
        raise ValueError("No extracted figures were found for these documents to compare")
    scorecard = _scorecard(docs, sections)
    coverage = _coverage(docs, sections)
    insights = _insights(docs, fl, sections, scorecard, book)
    columns = [{"document_id": d["id"], "label": facts.label(d), "company": d.get("company"), "fiscal_year": d.get("fiscal_year"),
                "unit": (fl[d["id"]]["metrics"].get(("revenue", "current")) or {}).get("unit"),
                "basis": (fl[d["id"]]["metrics"].get(("revenue", "current")) or {}).get("basis"),
                "analysis_status": d.get("analysis_status"), **coverage[d["id"]]} for d in docs]
    series = [] if want else _series(docs, fl)
    warnings = _warnings(docs, fl, sections, coverage, scorecard, bool(want))
    for s in series:
        if not s["aligned"]:
            warnings.append(f"The multi-year {s['metric'].replace('_', ' ')} series cover different years, so the indexed chart compares position in each series, not calendar years.")
    return {"columns": columns, "sections": sections, "insights": insights, "scorecard": scorecard, "series": series, "warnings": warnings,
            "sources": book.items, "focus": sorted(want)}
