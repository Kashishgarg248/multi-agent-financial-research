"""Extraction across the layouts real annual reports use: extra translation columns, quarterly + annual columns, three-year
statements in either order, repeated 'Borrowings' rows, and different labels for the same line."""
import io

from app.services import facts, statements
from tests.pdfmaker import make_pdf


def metric(res, name, period="current"):
    return next((m for m in res["metrics"] if m["metric"] == name and m["period"] == period), None)


def page(*lines):
    return "\n".join(lines)


# ---------------------------------------------------------------- IFRS with a US-dollar convenience translation column (Wipro style)
IFRS = {1: page("CONSOLIDATED STATEMENT OF COMPREHENSIVE INCOME", "(₹ in millions, except share and per share data)",
                "Particulars | Note | Year ended March 31, 2024 | Year ended March 31, 2025 | Convenience translation into US$ (unaudited) March 31, 2025",
                "Revenues | 25 | 897,603 | 890,884 | 10,420",
                "Finance costs | 26 | 5,780 | 6,126 | 72",
                "Profit before tax | | 140,310 | 152,150 | 1,780",
                "Profit for the year | | 110,450 | 133,130 | 1,557")}


def test_translation_column_is_dropped_and_years_are_ordered():
    res = statements.extract(IFRS)
    rev = metric(res, "revenue")
    assert (rev["value"], rev["confidence"], rev["unit"]) == (890884.0, "high", "inr million")
    assert metric(res, "revenue", "previous")["value"] == 897603.0
    assert metric(res, "net_profit")["value"] == 133130.0 and metric(res, "profit_before_tax")["confidence"] == "high"


# ---------------------------------------------------------------- quarterly results layout plus full-year columns (TCS style)
QUARTERLY = {1: page("CONSOLIDATED STATEMENT OF PROFIT AND LOSS", "(₹ crore)",
                     "Particulars | Quarter ended 31.03.2025 | 31.12.2024 | 31.03.2024 | Year ended 31.03.2025 | 31.03.2024",
                     "Revenue from operations | 64,479 | 63,973 | 61,237 | 2,55,324 | 2,40,893",
                     "Finance costs | 1,500 | 1,400 | 1,300 | 5,700 | 5,200",
                     "Profit before tax | 16,000 | 15,500 | 15,000 | 63,000 | 59,000",
                     "Profit for the year | 12,224 | 12,380 | 12,434 | 48,797 | 46,099")}


def test_quarterly_layout_uses_the_full_year_columns():
    res = statements.extract(QUARTERLY)
    rev = metric(res, "revenue")
    assert (rev["value"], rev["confidence"]) == (255324.0, "high") and metric(res, "revenue", "previous")["value"] == 240893.0
    assert metric(res, "net_profit")["value"] == 48797.0


# ---------------------------------------------------------------- three-year statements
def three_year(order):
    head = "Year ended December 31, " + " ".join(order)
    vals = {"2025": "1,200", "2024": "1,100", "2023": "1,000"}
    pbt = {"2025": "300", "2024": "250", "2023": "200"}
    return {1: page("CONSOLIDATED STATEMENTS OF INCOME", "(USD in millions)", head,
                    "Net sales | " + " | ".join(vals[y] for y in order), "Income before income taxes | " + " | ".join(pbt[y] for y in order))}


def test_three_years_newest_first():
    res = statements.extract(three_year(["2025", "2024", "2023"]))
    assert (metric(res, "revenue")["value"], metric(res, "revenue", "previous")["value"], metric(res, "revenue")["confidence"]) == (1200.0, 1100.0, "high")
    assert metric(res, "revenue")["unit"] == "usd million"


def test_three_years_oldest_first():
    res = statements.extract(three_year(["2023", "2024", "2025"]))
    assert (metric(res, "revenue")["value"], metric(res, "revenue", "previous")["value"]) == (1200.0, 1100.0)
    assert metric(res, "profit_before_tax")["value"] == 300.0


def test_unexplained_extra_columns_stay_low_confidence():
    res = statements.extract({1: page("CONSOLIDATED STATEMENT OF PROFIT AND LOSS", "(₹ crore)", "Particulars | A | B | C", "Revenue from operations | 1,000 | 900 | 800")})
    assert metric(res, "revenue")["confidence"] == "low"                 # no header to explain three columns: do not guess


# ---------------------------------------------------------------- the same word "Borrowings" in two sections (Reliance style)
BALANCE = {1: page("CONSOLIDATED BALANCE SHEET AS AT 31ST MARCH, 2025", "(₹ in crore)", "Particulars | Note | As at 31st March, 2025 | As at 31st March, 2024",
                   "ASSETS", "Total Current Assets | | 3,00,000 | 2,80,000", "Total Assets | | 17,00,000 | 16,00,000",
                   "EQUITY AND LIABILITIES", "Total Equity | | 9,00,000 | 8,00,000",
                   "Non-Current Liabilities", "Financial Liabilities", "(i) Borrowings | 21 | 2,20,120 | 2,37,540", "(ii) Lease liabilities | 22 | 30,000 | 28,000",
                   "Total Non-Current Liabilities | | 3,00,000 | 3,10,000",
                   "Current Liabilities", "Financial Liabilities", "(i) Borrowings | 24 | 1,24,500 | 1,20,850", "(ii) Trade payables | 25 | 1,00,000 | 90,000",
                   "Total Current Liabilities | | 3,12,000 | 2,99,000")}


def test_bare_borrowings_rows_are_resolved_by_their_section():
    res = statements.extract(BALANCE)
    nc, cu = metric(res, "borrowings_noncurrent"), metric(res, "borrowings_current")
    assert (nc["value"], cu["value"]) == (220120.0, 124500.0)
    assert metric(res, "borrowings_noncurrent", "previous")["value"] == 237540.0 and nc["confidence"] == "high"
    assert metric(res, "total_assets")["value"] == 1700000.0


# ---------------------------------------------------------------- labels
def test_label_variants_map_to_the_same_lines():
    for label in ("Revenue from operations", "Net sales", "Turnover", "Revenue from contracts with customers", "Revenues"):
        res = statements.extract({1: page("STATEMENT OF PROFIT AND LOSS", "(₹ crore)", "Particulars | 2025 | 2024", f"{label} | 1,000 | 900")})
        assert metric(res, "revenue")["value"] == 1000.0, label
    res = statements.extract({1: page("STATEMENT OF PROFIT AND LOSS", "(₹ crore)", "Particulars | 2025 | 2024", "Profit after tax | 120 | 100")})
    assert metric(res, "net_profit")["value"] == 120.0


def test_revenue_from_operations_beats_total_income():
    res = statements.extract({1: page("CONSOLIDATED STATEMENT OF PROFIT AND LOSS", "(₹ crore)", "Particulars | 2025 | 2024",
                                      "Revenue from operations | 1,000 | 900", "Other income | 50 | 40", "Total income | 1,050 | 940")})
    assert metric(res, "revenue")["value"] == 1000.0
    only = statements.extract({1: page("STATEMENT OF PROFIT AND LOSS", "(₹ crore)", "Particulars | 2025 | 2024", "Total income | 1,050 | 940")})
    assert metric(only, "revenue")["value"] == 1050.0


def test_consolidated_beats_standalone_in_the_same_report():
    res = statements.extract({1: page("STANDALONE STATEMENT OF PROFIT AND LOSS", "(₹ crore)", "Particulars | 2025 | 2024", "Revenue from operations | 600 | 500"),
                              2: page("CONSOLIDATED STATEMENT OF PROFIT AND LOSS", "(₹ crore)", "Particulars | 2025 | 2024", "Revenue from operations | 1,000 | 900")})
    assert metric(res, "revenue")["value"] == 1000.0 and metric(res, "revenue")["basis"] == "consolidated"


# ---------------------------------------------------------------- the whole pipeline on a translation-column report
def test_translation_report_flows_through_the_pipeline(client):
    sid = client.post("/api/sessions", json={"name": "f"}).get_json()["id"]
    lines = IFRS[1].replace("₹", "Rs.").replace(" |  | ", " | ").replace(" | | ", " | ").split("\n")      # the test PDF writer is Latin-1 only
    pdf = make_pdf([[ln.replace(" | ", "          ") for ln in lines]])
    r = client.post(f"/api/sessions/{sid}/documents", content_type="multipart/form-data", data={"file": (io.BytesIO(pdf), "w.pdf"), "company": "W", "fiscal_year": "FY2025"})
    f = facts.load(r.get_json()["id"])
    assert facts.usable_metric(f, "revenue")["value"] == 890884.0 and ("net_margin_pct", "current") in f["ratios"]


# ---------------------------------------------------------------- other filing types named in the project brief: earnings call transcripts and 10-K text
def _upload(client, pages, company):
    sid = client.application.config.setdefault("_sid", client.post("/api/sessions", json={"name": "t"}).get_json()["id"])
    r = client.post(f"/api/sessions/{sid}/documents", content_type="multipart/form-data",
                    data={"file": (io.BytesIO(make_pdf(pages)), "t.pdf"), "company": company, "fiscal_year": "FY2025"})
    assert r.status_code == 202
    return r.get_json()["id"]


TRANSCRIPT = [["Q4 FY2025 EARNINGS CALL TRANSCRIPT", "Operator: Welcome to the fourth quarter earnings call.",
               "Chief Financial Officer: We expect demand for our cloud services to stay healthy, and our priority next year is to protect operating margins.",
               "Analyst: Can you comment on pricing pressure in large deals?",
               "Chief Executive Officer: Pricing remains competitive but we have not seen any change in discounting behaviour this quarter."]]
TENK = [["ITEM 1A. RISK FACTORS", "Our revenue depends on a limited number of large customers, and the loss of any of them could reduce our results.",
         "Foreign currency fluctuations may adversely affect our reported margins."],
        ["ITEM 7. MANAGEMENT'S DISCUSSION", "Net sales increased in fiscal 2025 because of higher volumes in our services segment."]]


def test_an_earnings_call_transcript_is_indexed_and_answerable_with_citations(client):
    from app.agents import research_agent
    d = _upload(client, TRANSCRIPT, "CallCo")
    r = research_agent.run("What did the CFO say about demand and operating margins?", [d])
    assert r["found"] and "protect operating margins" in r["answer"] and r["sources"][0]["page"] == 1 and r["verification"]["passed"]
    none = research_agent.run("What is CallCo's revenue?", [d])                      # no statements in a transcript: say so, invent nothing
    assert not none["found"] and "couldn't find" in none["answer"]


def test_10k_style_text_is_searchable_and_gets_no_invented_figures(client):
    from app import db
    from app.agents import research_agent
    d = _upload(client, TENK, "TenKCo")
    assert db.one("SELECT COUNT(*) AS n FROM metrics WHERE document_id=? AND confidence!='low'", (d,))["n"] == 0
    r = research_agent.run("What are the risks around customers and currency?", [d])
    assert r["found"] and "limited number of large customers" in r["answer"] and r["verification"]["passed"]
