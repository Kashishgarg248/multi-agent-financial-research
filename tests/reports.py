"""Synthetic annual reports with realistic traps: note columns, a standalone decoy, narrative mentions, auditor boilerplate."""
from tests.pdfmaker import make_pdf

GAP = "          "


def row(label, *vals):
    return GAP.join([label, *vals])


def statements(cur_prev, *, qualified=False, emphasis=False, unit="(Rs. in crore)", reversed_cols=False):
    """cur_prev: dict metric -> (current, previous) as printed strings."""
    g = cur_prev
    hdr = row("Particulars", "Note", "March 31, 2026", "March 31, 2025")
    if reversed_cols:
        hdr = row("Particulars", "Note", "March 31, 2025", "March 31, 2026")

    def r(label, key, note=None):
        a, b = g[key]
        a, b = (b, a) if reversed_cols else (a, b)
        return row(label, *( [note] if note else [] ), a, b)

    audit = ["INDEPENDENT AUDITOR REPORT", "Opinion",
             "In our opinion the accompanying consolidated financial statements give a true and fair view."]
    if qualified:
        audit += ["Qualified Opinion", "Basis for Qualified Opinion", "We were unable to obtain sufficient evidence on receivables."]
    audit += ["Basis for Opinion", "Conclude on the appropriateness of management's use of the going concern basis of accounting.",
              "Our objectives are to obtain reasonable assurance about whether the statements are free from fraud or error."]
    if emphasis:
        audit += ["Emphasis of Matter", "We draw attention to note 40 regarding the merger."]
    return [
        ["ANNUAL REPORT", "MANAGEMENT DISCUSSION AND ANALYSIS", "Our revenue from operations grew strongly this year.",
         "Revenue from operations is discussed in note 22 of the financial statements."],
        audit,
        ["CONSOLIDATED STATEMENT OF PROFIT AND LOSS", unit, hdr, r("Revenue from operations", "revenue", "22"),
         r("Profit before tax", "pbt"), r("Finance costs", "fin", "24"), r("Profit for the year", "np")],
        ["CONSOLIDATED BALANCE SHEET", unit, row("Particulars", "March 31, 2026", "March 31, 2025"),
         r("Total assets", "ta"), r("Total equity", "eq"), r("Non-current borrowings", "bnc"), r("Current borrowings", "bc"),
         r("Total current assets", "ca"), r("Total current liabilities", "cl"), r("Cash and cash equivalents", "cash")],
        ["CONSOLIDATED STATEMENT OF CASH FLOWS", unit, "Net cash generated from operating",
         row("activities", *g["ocf"]), r("Purchase of property, plant and equipment", "capex")],
        ["STANDALONE STATEMENT OF PROFIT AND LOSS", unit, row("Revenue from operations", "700", "600"), row("Profit for the year", "90", "80")],
    ]


ALPHA = {"revenue": ("1,000", "800"), "pbt": ("280", "220"), "fin": ("10", "12"), "np": ("200", "150"),
         "ta": ("2,000", "1,800"), "eq": ("1,200", "1,000"), "bnc": ("100", "120"), "bc": ("50", "60"), "ca": ("900", "800"),
         "cl": ("400", "380"), "cash": ("300", "250"), "ocf": ("240", "190"), "capex": ("(80)", "(70)")}
BETA = {"revenue": ("900", "1,000"), "pbt": ("90", "220"), "fin": ("60", "30"), "np": ("20", "120"),
        "ta": ("2,500", "2,200"), "eq": ("500", "600"), "bnc": ("900", "500"), "bc": ("300", "200"), "ca": ("300", "400"),
        "cl": ("500", "380"), "cash": ("40", "90"), "ocf": ("(50)", "110"), "capex": ("(120)", "(100)")}


def summary_page(order, revenue, profit, eps):
    """A 'five year summary' page. order='asc' prints oldest year first, 'desc' prints the latest year first."""
    years = ["2022", "2023", "2024", "2025", "2026"]
    cols = years if order == "asc" else years[::-1]
    return ["FIVE YEAR FINANCIAL SUMMARY", "(Rs. in crore)", row("Particulars", *cols), row("Revenue from operations", *revenue),
            row("Profit for the year", *profit), row("Basic earnings per share (in Rs.)", *eps)]


ALPHA_SUMMARY = summary_page("asc", ["600", "650", "700", "800", "1,000"], ["120", "130", "140", "150", "200"], ["12.1", "13.0", "14.2", "15.1", "20.5"])
BETA_SUMMARY = summary_page("desc", ["900", "1,000", "1,100", "1,200", "1,300"], ["20", "80", "110", "130", "150"], ["2.0", "8.0", "11.0", "13.0", "15.0"])


def alpha_pdf(trends=False, **kw):
    pages = statements(ALPHA, emphasis=True, **kw)
    return make_pdf(pages + [ALPHA_SUMMARY] if trends else pages)


def beta_pdf(trends=False, **kw):
    pages = statements(BETA, qualified=True, **kw)
    return make_pdf(pages + [BETA_SUMMARY] if trends else pages)
