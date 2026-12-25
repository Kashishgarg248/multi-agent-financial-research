"""PDF output for the report (reportlab). Uses the same block model as the Markdown and HTML renderers, so the PDF has exactly the same
sections, numbers and citations. Citations are clickable and jump to the reference list. Charts are drawn natively (no images).

reportlab is the only extra dependency; without it every other output still works and report_pdf.available() is False."""
import io
import re
from xml.sax.saxutils import escape

from app.services.report_render import PALETTE, to_blocks

try:
    from reportlab.graphics.shapes import Circle, Drawing, Line, PolyLine, Rect, String
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (BaseDocTemplate, Frame, KeepTogether, PageBreak, PageTemplate, Paragraph, Spacer, Table, TableStyle)
    from reportlab.platypus.tableofcontents import TableOfContents
    _OK = True
except ImportError:                                           # pragma: no cover - exercised only where reportlab is missing
    _OK = False


def available() -> bool:
    return _OK


class PdfUnavailable(RuntimeError):
    pass


_MAP = {"→": "to", "₹": "Rs.", "▲": "+", "▼": "-", "≥": ">=", "≤": "<=", "×": "x", "−": "-", "\u00a0": " ", "\u2192": "to"}
_WINANSI_EXTRA = set("–—‘’“”•…€™")


def _safe(text: str) -> str:
    """The built-in PDF fonts cover Latin text; map the few symbols reports use and replace anything else with '?'."""
    return "".join(_MAP.get(ch) or (ch if ord(ch) < 256 or ch in _WINANSI_EXTRA else "?") for ch in str(text))


def _markup(text: str) -> str:
    t = escape(_safe(text))
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"`([^`]+)`", r'<font name="Courier" size="8">\1</font>', t)
    return re.sub(r"\[(S\d+)\]", r'<super><a href="#\1" color="#2b5fd9">\1</a></super>', t)


def _styles() -> dict:
    base = getSampleStyleSheet()
    s = {"body": ParagraphStyle("body", parent=base["BodyText"], fontName="Helvetica", fontSize=9.5, leading=13.5, spaceAfter=4),
         "h2": ParagraphStyle("H2", parent=base["Heading1"], fontName="Helvetica-Bold", fontSize=16, leading=20, spaceBefore=14, spaceAfter=8, textColor=colors.HexColor("#14213d")),
         "h3": ParagraphStyle("H3", parent=base["Heading2"], fontName="Helvetica-Bold", fontSize=12, leading=15, spaceBefore=10, spaceAfter=4, textColor=colors.HexColor("#1b2430")),
         "label": ParagraphStyle("contents_label", fontName="Helvetica-Bold", fontSize=12, leading=15, spaceAfter=4, textColor=colors.HexColor("#1b2430")),
         "h4": ParagraphStyle("H4", parent=base["Heading3"], fontName="Helvetica-Bold", fontSize=10, leading=13, spaceBefore=8, spaceAfter=3, textColor=colors.HexColor("#445")),
         "bullet": ParagraphStyle("bullet", parent=base["BodyText"], fontSize=9.5, leading=13.5, leftIndent=12, bulletIndent=2, spaceAfter=3),
         "cell": ParagraphStyle("cell", parent=base["BodyText"], fontSize=8, leading=10),
         "cellr": ParagraphStyle("cellr", parent=base["BodyText"], fontSize=8, leading=10, alignment=TA_RIGHT),
         "head": ParagraphStyle("head", parent=base["BodyText"], fontSize=8, leading=10, fontName="Helvetica-Bold"),
         "headr": ParagraphStyle("headr", parent=base["BodyText"], fontSize=8, leading=10, fontName="Helvetica-Bold", alignment=TA_RIGHT),
         "note": ParagraphStyle("note", parent=base["BodyText"], fontSize=8.5, leading=11.5),
         "title": ParagraphStyle("title", parent=base["Title"], fontName="Helvetica-Bold", fontSize=26, leading=31, alignment=0, textColor=colors.HexColor("#14213d"), spaceAfter=6),
         "sub": ParagraphStyle("sub", parent=base["BodyText"], fontSize=10.5, leading=14, textColor=colors.HexColor("#556")),
         "toc1": ParagraphStyle("toc1", fontName="Helvetica-Bold", fontSize=10.5, leading=15, leftIndent=0),
         "toc2": ParagraphStyle("toc2", fontName="Helvetica", fontSize=9.5, leading=13, leftIndent=14)}
    return s


class _Doc(BaseDocTemplate):
    def __init__(self, buf, title: str):
        super().__init__(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=18 * mm, bottomMargin=18 * mm, title=title, author="Financial Research Workspace")
        self.report_title = _safe(title)
        frame = Frame(self.leftMargin, self.bottomMargin, self.width, self.height, id="body")
        self.addPageTemplates([PageTemplate(id="all", frames=[frame], onPage=self._footer)])

    def _footer(self, canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor("#667"))
        canvas.drawString(doc.leftMargin, 10 * mm, self.report_title[:95])
        canvas.drawRightString(A4[0] - doc.rightMargin, 10 * mm, f"Page {doc.page}")
        canvas.restoreState()

    def afterFlowable(self, flowable):
        if isinstance(flowable, Paragraph) and flowable.style.name == "H2":
            self.notify("TOCEntry", (0, flowable.getPlainText(), self.page))


def _bars(blk: dict, width: float) -> "Drawing":
    n = len(blk["labels"])
    h = 18 * n + 16
    d = Drawing(width, h)
    d.add(String(0, h - 10, _safe(blk["title"]), fontName="Helvetica-Bold", fontSize=9))
    label_w, bar_x = 150, 160
    for i, (lbl, v) in enumerate(zip(blk["labels"], blk["values"])):
        y = h - 30 - i * 18
        d.add(String(0, y + 3, _safe(lbl)[:34], fontName="Helvetica", fontSize=8.5))
        d.add(Rect(bar_x, y, width - bar_x - 40, 10, fillColor=colors.HexColor("#eef1f5"), strokeColor=None))
        d.add(Rect(bar_x, y, max((width - bar_x - 40) * v / blk["max"], 1.5), 10, fillColor=colors.HexColor(PALETTE[i % 6]), strokeColor=None))
        d.add(String(width - 34, y + 2, f"{v:.0f}", fontName="Helvetica-Bold", fontSize=9))
    return d


def _lines(blk: dict, width: float) -> "Drawing":
    h, L, R, T, B = 190, 36, 10, 26, 36
    d = Drawing(width, h)
    d.add(String(0, h - 10, _safe(blk["title"])[:110], fontName="Helvetica-Bold", fontSize=9))
    vals = [v for s in blk["series"] for v in s["values"]]
    lo, hi = min(vals + [100]) * 0.95, max(vals) * 1.05
    n = max(len(s["values"]) for s in blk["series"])
    x = lambda i: L + (i / max(n - 1, 1)) * (width - L - R)
    y = lambda v: B + (v - lo) / ((hi - lo) or 1) * (h - T - B)
    for k in range(5):
        v = lo + (hi - lo) * k / 4
        d.add(Line(L, y(v), width - R, y(v), strokeColor=colors.HexColor("#e3e7ec"), strokeWidth=0.5))
        d.add(String(L - 4, y(v) - 3, f"{v:.0f}", fontName="Helvetica", fontSize=7, textAnchor="end", fillColor=colors.HexColor("#667")))
    for i, lbl in enumerate(blk["x"]):
        d.add(String(x(i), B - 12, _safe(lbl)[:8], fontName="Helvetica", fontSize=7, textAnchor="middle", fillColor=colors.HexColor("#667")))
    for k, s in enumerate(blk["series"]):
        col = colors.HexColor(PALETTE[k % 6])
        pts = [c for j, v in enumerate(s["values"]) for c in (x(j), y(v))]
        d.add(PolyLine(pts, strokeColor=col, strokeWidth=1.8))
        for j, v in enumerate(s["values"]):
            d.add(Circle(x(j), y(v), 2.2, fillColor=col, strokeColor=None))
        d.add(Rect(L + k * 140, 4, 7, 7, fillColor=col, strokeColor=None))
        d.add(String(L + k * 140 + 11, 4, _safe(s["label"])[:24], fontName="Helvetica", fontSize=7.5))
    return d


def _table(blk: dict, st: dict, width: float) -> "Table":
    al = blk.get("align", "l" * len(blk["head"]))
    n = len(blk["head"])
    pct = blk.get("widths")
    if pct and len(pct) == n:
        col_w = [width * p / sum(pct) for p in pct]
    else:
        first = min(width * 0.34, 62 * mm)
        col_w = [first] + [(width - first) / (n - 1)] * (n - 1) if n > 1 else [width]
    head = [Paragraph(_markup(h), st["headr"] if a == "r" else st["head"]) for h, a in zip(blk["head"], al)]
    rows = []
    for r in blk["rows"]:
        cells = []
        for k, (c, a) in enumerate(zip(r, al)):
            text = _markup(c)
            if blk.get("anchors") and k == 0:
                text = f'<a name="{escape(str(c))}"/><b>{escape(str(c))}</b>'
            cells.append(Paragraph(text, st["cellr"] if a == "r" else st["cell"]))
        rows.append(cells)
    t = Table([head] + rows, colWidths=col_w, repeatRows=1)
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef1f5")), ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#d9dee5")),
                           ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                           ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4)]))
    return t


_NOTE = {"warn": ("#fff7e0", "#f0d98a"), "ok": ("#e8f6ec", "#b9e0c5"), "info": ("#f4f6f9", "#e3e7ec")}


def _note(blk: dict, st: dict, width: float) -> "Table":
    bg, line = _NOTE[blk["kind"]]
    t = Table([[Paragraph(_markup(blk["text"]), st["note"])]], colWidths=[width])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(bg)), ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor(line)),
                           ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6), ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    return t


def render_pdf(rep: dict) -> bytes:
    if not _OK:
        raise PdfUnavailable("PDF export needs the reportlab package: pip install reportlab")
    st = _styles()
    buf = io.BytesIO()
    doc = _Doc(buf, rep["title"])
    width = doc.width
    blocks = to_blocks(rep)
    story: list = []
    # ---- cover
    title = next(b for b in blocks if b["t"] == "title")
    story += [Spacer(1, 40 * mm), Paragraph(_markup(title["text"]), st["title"]), Paragraph(_markup(title["sub"]), st["sub"]), Spacer(1, 10 * mm)]
    for b in blocks:
        if b["t"] == "note" and b["text"].startswith("Grounding check"):
            story += [_note(b, st, width), Spacer(1, 6 * mm)]
            break
    lvl = [(h["text"]) for h in blocks if h["t"] == "h3" and "red-flag level" in h["text"]]
    seen = list(dict.fromkeys(lvl))
    if seen:
        story += [Paragraph("<b>Red-flag level by company</b>", st["body"])] + [Paragraph(_markup("- " + x.replace("  (red-flag level: ", ": ").rstrip(")")), st["bullet"]) for x in seen]
    story += [Spacer(1, 8 * mm), Paragraph("Contents", st["label"])]
    toc = TableOfContents()
    toc.levelStyles = [st["toc1"], st["toc2"]]
    toc.dotsMinLevel = 0
    story += [toc, PageBreak()]
    # ---- body
    first_h2 = True
    for b in blocks:
        t = b["t"]
        if t == "title" or (t == "note" and b["text"].startswith("Grounding check")):
            continue
        if t == "h2":
            if not first_h2 and b["text"] in ("Company comparison", "Red flags", "Key financials"):
                story.append(PageBreak())
            first_h2 = False
            story.append(Paragraph(_markup(b["text"]), st["h2"]))
        elif t in ("h3", "h4"):
            story.append(Paragraph(_markup(b["text"]), st[t]))
        elif t == "p":
            story.append(Paragraph(_markup(b["text"]), st["body"]))
        elif t == "ul":
            story += [Paragraph(_markup(x), st["bullet"], bulletText="\u2022") for x in b["items"]]
        elif t == "note":
            story += [_note(b, st, width), Spacer(1, 3)]
        elif t == "table" and b["rows"]:
            story += [_table(b, st, width), Spacer(1, 6)]
        elif t == "bars":
            story += [KeepTogether([_bars(b, width)]), Spacer(1, 4)]
        elif t == "lines":
            story += [KeepTogether([_lines(b, width)]), Spacer(1, 4)]
    doc.multiBuild(story)
    return buf.getvalue()
