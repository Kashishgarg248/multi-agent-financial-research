"""Synthetic reports in the layouts real annual reports use (see tests/test_formats.py): an IFRS report with a US-dollar translation column
and a results-style report with quarter columns before the full-year columns. Each has narrative, an auditor's report and all three statements."""
from tests.pdfmaker import make_pdf
from tests.reports import row

NARRATIVE = ["MANAGEMENT DISCUSSION AND ANALYSIS", "We expect demand for our digital services to remain healthy, and our priority for the coming year is to improve operating margins through automation.",
             "The company continues to invest in people and technology across all delivery centres."]
AUDIT = ["INDEPENDENT AUDITOR REPORT", "Opinion", "In our opinion the accompanying consolidated financial statements give a true and fair view.", "Basis for Opinion",
         "Conclude on the appropriateness of management's use of the going concern basis of accounting."]


def ifrs_translation_pdf() -> bytes:
    h = row("Particulars", "Note", "March 31, 2024", "March 31, 2025", "Convenience translation into US$ March 31, 2025")
    pl = ["CONSOLIDATED STATEMENT OF COMPREHENSIVE INCOME", "(Rs. in millions, except share data)", h,
          row("Revenues", "25", "897,603", "890,884", "10,420"), row("Finance costs", "26", "5,780", "6,126", "72"),
          row("Profit before tax", "140,310", "152,150", "1,780"), row("Profit for the year", "110,450", "133,130", "1,557")]
    bs = ["CONSOLIDATED STATEMENT OF FINANCIAL POSITION", "(Rs. in millions)", h,
          row("Total assets", "1,431,000", "1,500,000", "17,500"), row("Total equity", "900,000", "960,000", "11,200"),
          row("Non-current borrowings", "50,000", "55,000", "640"), row("Current borrowings", "80,000", "90,000", "1,050"),
          row("Total current assets", "700,000", "760,000", "8,900"), row("Total current liabilities", "300,000", "320,000", "3,700"),
          row("Cash and cash equivalents", "90,000", "100,000", "1,170")]
    cf = ["CONSOLIDATED STATEMENT OF CASH FLOWS", "(Rs. in millions)", row("Particulars", "March 31, 2024", "March 31, 2025"),
          row("Net cash generated from operating activities", "150,000", "170,000"), row("Purchase of property, plant and equipment", "(20,000)", "(22,000)")]
    return make_pdf([NARRATIVE, AUDIT, pl, bs, cf])


def quarterly_pdf() -> bytes:
    h = row("Particulars", "Quarter ended 31.03.2025", "31.12.2024", "31.03.2024", "Year ended 31.03.2025", "31.03.2024")
    pl = ["CONSOLIDATED STATEMENT OF PROFIT AND LOSS", "(Rs. crore)", h,
          row("Revenue from operations", "64,479", "63,973", "61,237", "2,55,324", "2,40,893"), row("Finance costs", "1,500", "1,400", "1,300", "5,700", "5,200"),
          row("Profit before tax", "16,000", "15,500", "15,000", "63,000", "59,000"), row("Profit for the year", "12,224", "12,380", "12,434", "48,797", "46,099")]
    bs = ["CONSOLIDATED BALANCE SHEET", "(Rs. crore)", row("Particulars", "As at 31.03.2025", "As at 31.03.2024"),
          row("Total assets", "1,59,629", "1,52,000"), row("Total equity", "93,000", "90,000"), row("Non-current borrowings", "2,000", "2,500"),
          row("Current borrowings", "1,000", "900"), row("Total current assets", "90,000", "85,000"), row("Total current liabilities", "40,000", "38,000"),
          row("Cash and cash equivalents", "9,000", "8,000")]
    cf = ["CONSOLIDATED STATEMENT OF CASH FLOWS", "(Rs. crore)", row("Particulars", "2024-25 31.03.2025", "2023-24 31.03.2024"),
          row("Net cash generated from operating activities", "50,000", "47,000"), row("Purchase of property, plant and equipment", "(3,000)", "(2,800)")]
    return make_pdf([NARRATIVE, AUDIT, pl, bs, cf])
