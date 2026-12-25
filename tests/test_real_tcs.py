"""Real-report check. tests/data/tcs_fy25_consolidated.txt is the text of Tata Consultancy Services' published FY2025 consolidated balance sheet,
statement of profit and loss and cash flow statement (abridged: rows the system does not read were dropped; every kept line is verbatim,
including the statement titles that TCS prints at the BOTTOM of each page and the note-reference column such as '8(c)' and '15(a)').
It exists because synthetic reports cannot reveal layout quirks: this file exposed a page classifier that ignored bottom titles, so that
every balance sheet and income figure was read correctly but marked low confidence (and therefore unused)."""
import io
import re

import pytest

from app.agents import research_agent
from app.services import facts, statements
from tests.pdfmaker import make_pdf

TXT = open("tests/data/tcs_fy25_consolidated.txt").read()
PAGES = {int(m.group(1)): body.strip("\n") for m, body in zip(re.finditer(r"@@PAGE (\d+)\n", TXT), re.split(r"@@PAGE \d+\n", TXT)[1:])}
TRUTH = {"revenue": (255324, 240893), "profit_before_tax": (65331, 61997), "net_profit": (48797, 46099), "interest_expense": (796, 778), "total_assets": (159629, 146449),
         "total_equity": (95771, 91319), "current_assets": (123011, 112984), "current_liabilities": (53001, 46104), "cash": (8342, 9016),
         "operating_cash_flow": (48908, 44338), "capex": (-2917, -2202), "eps": (134.19, 125.88)}


def test_every_figure_is_read_correctly_with_high_confidence():
    got = {(m["metric"], m["period"]): m for m in statements.extract(PAGES)["metrics"]}
    for name, (cur, prev) in TRUTH.items():
        a, b = got[(name, "current")], got[(name, "previous")]
        assert (a["value"], b["value"]) == (cur, prev), name
        assert a["confidence"] == "high" and b["confidence"] == "high", name
        assert a["unit"].endswith("crore") or "per share" in a["unit"], (name, a["unit"])
    assert got[("revenue", "current")]["basis"] == "consolidated"


def test_statement_titles_below_the_table_are_recognised():
    kinds = statements.extract(PAGES)["statement_pages"]
    assert kinds["balance"] == [1] and kinds["income"] == [2] and kinds["cash"] == [3]


def test_the_two_profit_before_tax_lines_do_not_get_confused():
    got = {m["metric"]: m for m in statements.extract(PAGES)["metrics"] if m["period"] == "current"}
    assert got["profit_before_tax"]["value"] == 65331 and "BEFORE TAX" in got["profit_before_tax"]["quote"].upper()


@pytest.fixture
def tcs(client):
    sid = client.post("/api/sessions", json={"name": "real"}).get_json()["id"]
    pdf = make_pdf([PAGES[1].split("\n"), PAGES[2].split("\n"), PAGES[3].split("\n")])
    r = client.post(f"/api/sessions/{sid}/documents", content_type="multipart/form-data", data={"file": (io.BytesIO(pdf), "tcs.pdf"), "company": "TCS", "fiscal_year": "FY2025"})
    assert r.status_code == 202
    return r.get_json()["id"]


def test_real_text_flows_through_the_whole_system(tcs):
    f = facts.load(tcs)
    assert facts.usable_metric(f, "revenue")["value"] == 255324.0
    assert round(f["ratios"][("net_margin_pct", "current")]["value"], 1) == 19.1                 # 48,797 / 2,55,324
    assert round(f["ratios"][("current_ratio", "current")]["value"], 2) == 2.32                   # 1,23,011 / 53,001
    r = research_agent.run("What is TCS's net margin and revenue?", [tcs])
    assert "19.1%" in r["answer"] and "255,324 inr crore" in r["answer"] and r["verification"]["passed"]
    from app.services import e2e
    res = e2e.validate([tcs])
    failed = [c["id"] for c in res["checks"] if not c["passed"]]
    assert not failed, failed
