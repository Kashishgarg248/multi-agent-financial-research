"""Turns a finished report (the dict built by the Report Agent) into a flat list of blocks, then renders those as Markdown, HTML or (in
report_pdf.py) PDF. One model, three outputs, so every format shows the same sections, numbers and citations.

Block types: title, h2, h3, h4, p, ul, table, note, bars, lines, pagebreak.
Inline markup inside text: **bold**, `code` and [S1]-style citations."""
import html
import re

PALETTE = ["#2b5fd9", "#e8590c", "#2f9e44", "#9c36b5", "#e03131", "#0c8599"]


def _cites(ids) -> str:
    return " ".join(f"[{i}]" for i in ids)


def _fmt(v) -> str:
    return "-" if v is None else str(v)


def _items(items: list[dict]) -> list[str]:
    return [i["text"] for i in items]


def to_blocks(rep: dict) -> list[dict]:
    b: list[dict] = [{"t": "title", "text": rep["title"], "sub": f"Generated {rep['generated_at']} · " + ", ".join(d["label"] for d in rep["documents"])}]
    v = rep["verification"]
    stamp = (f"Grounding check: {'passed' if v['passed'] else 'NEEDS REVIEW'}. {v['cited_sentences']} of {v['sentences']} statements cite a source, "
             f"{v['numbers_supported']} of {v['numbers_checked']} numbers were found in the cited text")
    if v.get("table_rows"):
        stamp += f", and {v['table_rows_cited']} of {v['table_rows']} table rows point to a source"
    b.append({"t": "note", "kind": "ok" if v["passed"] else "warn", "text": stamp + "."})
    for w in rep["warnings"]:
        b.append({"t": "note", "kind": "warn", "text": f"Note: {w}"})
    sections = {s["id"]: s for s in rep["sections"]}

    # ---- executive summary
    es = sections["executive_summary"]
    b.append({"t": "h2", "text": es["title"]})
    for blk in es["blocks"]:
        b.append({"t": "h3", "text": blk["heading"] + (f"  (red-flag level: {blk['level']})" if blk.get("level") else "")})
        b.append({"t": "p", "text": blk["prose"]["text"]} if blk.get("prose") else {"t": "ul", "items": _items(blk["items"])})

    # ---- key financials
    kf = sections["key_financials"]
    b.append({"t": "h2", "text": kf["title"]})
    for t in kf["tables"]:
        b.append({"t": "h3", "text": t["heading"] + (f" (amounts in {t['unit_note']})" if t["unit_note"] else "")})
        b.append({"t": "table", "head": ["Statement line", "Latest", "Previous", "Change", "Page", "Source"], "align": "lrrrrl", "widths": [34, 13, 13, 10, 7, 13],
                  "rows": [[r["label"], r["current"], r["previous"], r["change"], str(r["page"]), _cites(r["source_ids"])] for r in t["statement_lines"]]})
        b.append({"t": "table", "head": ["Ratio", "Latest", "Previous", "Calculation", "Source"], "align": "lrrll", "widths": [28, 11, 11, 34, 16],
                  "rows": [[r["label"], r["current"], r["previous"], r["formula"].replace("|", "/"), _cites(r["source_ids"])] for r in t["ratios"]]})

    # ---- red flags
    rf = sections["red_flags"]
    b.append({"t": "h2", "text": rf["title"]})
    b.append({"t": "note", "kind": "info", "text": rf["method"]})
    for blk in rf["blocks"]:
        b.append({"t": "h3", "text": blk["heading"] + (f"  (red-flag level: {blk['level']})" if blk.get("level") else "")})
        b.append({"t": "ul", "items": _items(blk["summary"]) + _items(blk["auditor"])})
        if blk["rows"]:
            b.append({"t": "table", "head": ["Severity", "Theme", "Finding", "Page", "Source"], "align": "lllrl", "widths": [11, 18, 52, 7, 12],
                      "rows": [[r["severity"].upper(), r["category"], r["description"], _fmt(r["page"]), _cites(r["source_ids"])] for r in blk["rows"]]})

    # ---- company comparison
    cc = sections["company_comparison"]
    b.append({"t": "h2", "text": cc["title"]})
    if not cc.get("applicable"):
        b.append({"t": "note", "kind": "info", "text": cc["note"]})
    else:
        cols, sc = cc["columns"], dict(cc["scorecard"])
        sc["overall"] = {int(k): v for k, v in sc["overall"].items()}                   # JSON turns integer ids into strings
        sc["scores"] = {int(k): v for k, v in sc["scores"].items()}
        name = {c["document_id"]: c["label"] for c in cols}
        if sc["ranking"]:
            verdict = "too close to call" if sc["verdict"] == "too_close" else f"{name[sc['ranking'][0]]} ranks first"
            b.append({"t": "h3", "text": f"Scorecard ({verdict})"})
            b.append({"t": "bars", "title": "Overall score out of 100", "labels": [name[i] for i in sc["ranking"]], "values": [sc["overall"][i] for i in sc["ranking"]], "max": 100})
            b.append({"t": "table", "head": ["Category"] + [name[i] for i in sc["ranking"]], "align": "l" + "r" * len(sc["ranking"]),
                      "rows": [[c["title"]] + [f"{sc['scores'][i][c['id']]['score']:.0f}" if c["id"] in sc["scores"][i] else "-" for i in sc["ranking"]] for c in sc["categories"]]})
            b.append({"t": "note", "kind": "info", "text": sc["method"]})
        if cc["insights"]:
            b.append({"t": "h3", "text": "Key findings"})
            b.append({"t": "ul", "items": _items(cc["insights"])})
        b.append({"t": "h3", "text": "Side by side"})
        for sec in cc["sections"]:
            if sec["id"] == "scale" and False:
                continue
            rows = []
            for r in sec["rows"]:
                cells = {c["document_id"]: c for c in r["cells"]}
                row = [r["label"]]
                for col in cols:
                    c = cells.get(col["document_id"])
                    row.append("-" if not c or c["value"] is None else c["display"] + (f" ({c['change']})" if c.get("change") else "") + (f" [{c['source_id']}]" if c.get("source_id") else ""))
                if len(cols) >= 3:
                    row.append(r.get("median_display") or "-")
                rows.append(row)
            b.append({"t": "h4", "text": sec["title"]})
            b.append({"t": "table", "head": ["Measure"] + [c["label"] for c in cols] + (["Peer median"] if len(cols) >= 3 else []),
                      "align": "l" + "r" * (len(cols) + (1 if len(cols) >= 3 else 0)), "rows": rows})
        for s in cc["series"]:
            b.append({"t": "lines", "title": s["title"], "x": [p["label"] for p in s["series"][0]["points"]],
                      "series": [{"label": x["label"], "values": [p["index"] for p in x["points"]]} for x in s["series"]]})
        for w in cc["warnings"]:
            b.append({"t": "note", "kind": "warn", "text": f"Note: {w}"})

    # ---- outlook
    ol = sections["outlook"]
    b.append({"t": "h2", "text": ol["title"]})
    b.append({"t": "note", "kind": "info", "text": ol["note"]})
    for blk in ol["blocks"]:
        b.append({"t": "h3", "text": blk["heading"]})
        b.append({"t": "h4", "text": "What the report says about the future"})
        b.append({"t": "ul", "items": _items(blk["stated"]) or [blk["stated_empty"]]})
        if blk["watch"]:
            b.append({"t": "h4", "text": "Measures that weakened, and open red flags, to monitor"})
            b.append({"t": "ul", "items": _items(blk["watch"])})
        if blk["strengths"]:
            b.append({"t": "h4", "text": "Measures that strengthened"})
            b.append({"t": "ul", "items": _items(blk["strengths"])})
        if blk["track_record"]:
            b.append({"t": "h4", "text": "Track record over the years shown"})
            b.append({"t": "ul", "items": _items(blk["track_record"])})

    # ---- references
    b.append({"t": "h2", "text": "References"})
    b.append({"t": "table", "head": ["Id", "Document and page", "Verbatim line from the document"], "align": "lll", "widths": [7, 25, 68],
              "rows": [[s["id"], s["label"], re.sub(r"\s+", " ", s["snippet"])] for s in rep["sources"]], "anchors": True})
    b.append({"t": "note", "kind": "info", "text": rep["disclaimer"]})
    return b


# ---------------------------------------------------------------- markdown
def _md_cell(text: str) -> str:
    return str(text).replace("|", "/").replace("\n", " ")


def render_markdown(rep: dict) -> str:
    out: list[str] = []
    for blk in to_blocks(rep):
        t = blk["t"]
        if t == "title":
            out += [f"# {blk['text']}", f"*{blk['sub']}*", ""]
        elif t in ("h2", "h3", "h4"):
            out += ["", "#" * {"h2": 2, "h3": 3, "h4": 4}[t] + " " + blk["text"], ""]
        elif t == "p":
            out += [blk["text"], ""]
        elif t == "ul":
            out += [f"- {x}" for x in blk["items"]] + [""]
        elif t == "note":
            out += [f"> {blk['text']}", ""]
        elif t == "table":
            if not blk["rows"]:
                continue
            al = blk.get("align", "l" * len(blk["head"]))
            out += ["| " + " | ".join(_md_cell(h) for h in blk["head"]) + " |", "|" + "|".join("---:" if a == "r" else "---" for a in al) + "|"]
            out += ["| " + " | ".join(_md_cell(c) for c in r) + " |" for r in blk["rows"]] + [""]
        elif t == "bars":
            out += [f"**{blk['title']}**", ""] + [f"- {l}: {v:.0f}" for l, v in zip(blk["labels"], blk["values"])] + [""]
        elif t == "lines":
            out += [f"**{blk['title']}**", "", "| Series | " + " | ".join(blk["x"]) + " |", "|---|" + "---:|" * len(blk["x"])]
            out += [f"| {s['label']} | " + " | ".join(f"{v:.0f}" for v in s["values"]) + " |" for s in blk["series"]] + [""]
    return "\n".join(out).replace("\n\n\n", "\n\n").strip() + "\n"


# ---------------------------------------------------------------- html
def _h(s) -> str:
    return html.escape(str(s))


def _inline(text: str) -> str:
    t = _h(text)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    return re.sub(r"\[(S\d+)\]", r'<sup class="c"><a href="#\1">\1</a></sup>', t)


def _svg_lines(blk: dict) -> str:
    W, H, L, R, T, B = 560, 220, 44, 14, 12, 28
    vals = [v for s in blk["series"] for v in s["values"]]
    lo, hi = min(vals + [100]) * 0.95, max(vals) * 1.05
    n = max(len(s["values"]) for s in blk["series"])
    x = lambda i: L + (i / max(n - 1, 1)) * (W - L - R)
    y = lambda v: T + (1 - (v - lo) / (hi - lo or 1)) * (H - T - B)
    g = "".join(f"<line x1='{L}' x2='{W - R}' y1='{y(lo + (hi - lo) * k / 4):.1f}' y2='{y(lo + (hi - lo) * k / 4):.1f}' stroke='#e3e7ec'/>"
                f"<text x='{L - 6}' y='{y(lo + (hi - lo) * k / 4) + 4:.1f}' text-anchor='end' font-size='10' fill='#667'>{lo + (hi - lo) * k / 4:.0f}</text>" for k in range(5))
    lines = "".join(f"<polyline fill='none' stroke='{PALETTE[i % 6]}' stroke-width='2.2' points='{' '.join(f'{x(j):.1f},{y(v):.1f}' for j, v in enumerate(s['values']))}'/>" for i, s in enumerate(blk["series"]))
    xs = "".join(f"<text x='{x(i):.1f}' y='{H - 8}' text-anchor='middle' font-size='10' fill='#667'>{_h(lbl)}</text>" for i, lbl in enumerate(blk["x"]))
    legend = "".join(f"<span><i style='background:{PALETTE[i % 6]}'></i>{_h(s['label'])}</span>" for i, s in enumerate(blk["series"]))
    return f"<svg viewBox='0 0 {W} {H}' role='img'>{g}{lines}{xs}</svg><div class='legend'>{legend}</div>"


CSS = ("body{font:15px/1.55 system-ui,Segoe UI,Arial,sans-serif;max-width:940px;margin:32px auto;padding:0 20px;color:#1b2430}h1{font-size:26px;margin-bottom:2px}"
       "h2{margin-top:34px;border-bottom:1px solid #d9dee5;padding-bottom:4px}h3{margin-bottom:6px}h4{margin:14px 0 4px;color:#445}table{border-collapse:collapse;width:100%;margin:10px 0 18px;font-size:13.5px}"
       "td,th{border-bottom:1px solid #e3e7ec;padding:6px 8px;text-align:left;vertical-align:top}th{background:#f4f6f9}td.r,th.r{text-align:right;font-variant-numeric:tabular-nums}"
       ".c a{text-decoration:none;color:#2b5fd9}.meta{color:#667}.note{padding:8px 12px;border-radius:6px;margin:8px 0;font-size:13.5px}.note.warn{background:#fff7e0;border:1px solid #f0d98a}"
       ".note.ok{background:#e8f6ec;border:1px solid #b9e0c5}.note.info{background:#f4f6f9;border:1px solid #e3e7ec;color:#445}code{background:#f4f6f9;padding:1px 4px;border-radius:3px;font-size:12.5px}"
       ".bar{display:grid;grid-template-columns:200px 1fr 50px;gap:10px;align-items:center;margin:4px 0}.bar b{display:block;height:12px;border-radius:6px}.legend{display:flex;gap:14px;flex-wrap:wrap;font-size:12.5px}"
       ".legend i{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:6px}svg{max-width:640px;width:100%;height:auto}.refs td:first-child{font-weight:700}"
       "@media print{body{margin:10mm}h2{page-break-after:avoid}table{page-break-inside:auto}tr{page-break-inside:avoid}}")


def render_html(rep: dict) -> str:
    p: list[str] = []
    for blk in to_blocks(rep):
        t = blk["t"]
        if t == "title":
            p.append(f"<h1>{_h(blk['text'])}</h1><p class='meta'>{_h(blk['sub'])}</p>")
        elif t in ("h2", "h3", "h4"):
            p.append(f"<{t}>{_h(blk['text'])}</{t}>")
        elif t == "p":
            p.append(f"<p>{_inline(blk['text'])}</p>")
        elif t == "ul":
            p.append("<ul>" + "".join(f"<li>{_inline(x)}</li>" for x in blk["items"]) + "</ul>")
        elif t == "note":
            p.append(f"<div class='note {blk['kind']}'>{_inline(blk['text'])}</div>")
        elif t == "table":
            if not blk["rows"]:
                continue
            al = blk.get("align", "l" * len(blk["head"]))
            head = "".join(f"<th class='{'r' if a == 'r' else ''}'>{_h(h)}</th>" for h, a in zip(blk["head"], al))
            rows = ""
            for r in blk["rows"]:
                tds = "".join(f"<td class='{'r' if a == 'r' else ''}'>{_inline(c)}</td>" for c, a in zip(r, al))
                rows += (f"<tr id='{_h(r[0])}'>" if blk.get("anchors") else "<tr>") + tds + "</tr>"
            p.append(f"<table{' class=refs' if blk.get('anchors') else ''}><tr>{head}</tr>{rows}</table>")
        elif t == "bars":
            p.append(f"<p><b>{_h(blk['title'])}</b></p>" + "".join(
                f"<div class='bar'><span>{_h(l)}</span><b style='width:{max(v / blk['max'] * 100, 1):.0f}%;background:{PALETTE[i % 6]}'></b><span>{v:.0f}</span></div>"
                for i, (l, v) in enumerate(zip(blk["labels"], blk["values"]))))
        elif t == "lines":
            p.append(f"<p><b>{_h(blk['title'])}</b></p>" + _svg_lines(blk))
    return f"<!doctype html><html lang='en'><head><meta charset='utf-8'><title>{_h(rep['title'])}</title><style>{CSS}</style></head><body>{''.join(p)}</body></html>"
