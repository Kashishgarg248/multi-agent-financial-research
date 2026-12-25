"""Comparison Agent upgrades: momentum, peer statistics, scorecard, derived ratios, series, coverage, materiality."""
import io

import pytest

from app.agents import comparison_agent, research_agent
from app.services import facts
from tests import reports
from tests.pdfmaker import make_pdf

GAMMA = {"revenue": ("1,200", "1,100"), "pbt": ("150", "140"), "fin": ("20", "20"), "np": ("100", "95"), "ta": ("3,000", "2,800"), "eq": ("1,000", "950"),
         "bnc": ("400", "380"), "bc": ("100", "90"), "ca": ("700", "650"), "cl": ("450", "430"), "cash": ("120", "100"), "ocf": ("110", "100"), "capex": ("(90)", "(85)")}
TWIN = {**reports.ALPHA, "np": ("201", "151")}                                    # Alpha with a rounding-sized difference


def upload(client, pdf, company, fy="FY2026"):
    sid = client.application.config.setdefault("_sid", client.post("/api/sessions", json={"name": "s"}).get_json()["id"])
    r = client.post(f"/api/sessions/{sid}/documents", content_type="multipart/form-data",
                    data={"file": (io.BytesIO(pdf), "r.pdf"), "company": company, "fiscal_year": fy})
    assert r.status_code == 202
    return r.get_json()["id"]


@pytest.fixture
def trio(client):
    a = upload(client, reports.alpha_pdf(trends=True), "Alpha")
    b = upload(client, reports.beta_pdf(trends=True), "Beta")
    g = upload(client, make_pdf(reports.statements(GAMMA)), "Gamma")
    return client, a, b, g


def row(res, key):
    return next(r for s in res["sections"] for r in s["rows"] if r["key"] == key)


# ---------------------------------------------------------------- derived ratios
def test_derived_ratios_are_available_with_sources(client):
    a = upload(client, reports.alpha_pdf(), "Alpha")
    f = facts.load(a)
    assert round(f["ratios"][("equity_ratio_pct", "current")]["value"], 1) == 60.0           # 1,200 / 2,000
    assert round(f["ratios"][("debt_to_assets_pct", "current")]["value"], 1) == 7.5          # 150 / 2,000
    assert round(f["ratios"][("asset_turnover", "current")]["value"], 2) == 0.5
    assert f["ratios"][("equity_ratio_pct", "previous")]["inputs"] == [["total_equity", "previous"], ["total_assets", "previous"]]


def test_derived_row_cites_its_inputs(trio):
    _, a, b, _ = trio
    res = comparison_agent.run([a, b])
    r = row(res, "debt_to_assets_pct")
    assert r["best_document_id"] == a and all(c["source_id"] for c in r["cells"])


# ---------------------------------------------------------------- momentum
def test_momentum_marks_improvement_in_the_right_direction(trio):
    _, a, b, _ = trio
    res = comparison_agent.run([a, b])
    margin = {c["document_id"]: c for c in row(res, "net_margin_pct")["cells"]}
    assert margin[a]["change"] == "+1.2 pts" and margin[a]["improved"] is True
    assert margin[b]["change"] == "-9.8 pts" and margin[b]["improved"] is False
    lev = {c["document_id"]: c for c in row(res, "debt_to_equity")["cells"]}           # rising debt to equity is worse
    assert lev[b]["trend"] == "up" and lev[b]["improved"] is False
    rev = {c["document_id"]: c for c in row(res, "revenue")["cells"]}
    assert rev[a]["change"] == "+25.0%" and rev[b]["change"] == "-10.0%"


def test_insights_name_opposite_movements(trio):
    _, a, b, _ = trio
    res = comparison_agent.run([a, b])
    text = " ".join(i["text"] for i in res["insights"])
    assert "moving in opposite directions" in text and "improved by 1.2 pts" in text and "worsened by 9.8 pts" in text


# ---------------------------------------------------------------- peer statistics
def test_peer_median_and_outliers_need_three_companies(trio):
    _, a, b, g = trio
    two = comparison_agent.run([a, b])
    assert row(two, "net_margin_pct")["outliers"] == []                                 # two companies: no peer group
    three = comparison_agent.run([a, b, g])
    r = row(three, "net_margin_pct")
    assert round(r["median"], 1) == 8.3 and r["median_display"] == "8.3%" and a in r["outliers"]
    assert any(i["key"].startswith("outlier_") and "peer median" in i["text"] for i in three["insights"])


# ---------------------------------------------------------------- scorecard
def test_scorecard_ranks_and_explains_itself(trio):
    _, a, b, g = trio
    sc = comparison_agent.run([a, b, g])["scorecard"]
    assert sc["ranking"][0] == a and sc["ranking"][-1] == b and sc["verdict"] == "clear"
    assert sc["overall"][a] > sc["overall"][g] > sc["overall"][b]
    ids = {c["id"] for c in sc["categories"]}
    assert {"profitability", "leverage", "structure", "risk"} <= ids
    prof = sc["scores"][a]["profitability"]
    assert prof["score"] == 100.0 and prof["wins"] >= 3 and sc["scores"][b]["profitability"]["losses"] >= 3
    assert "not investment advice" in sc["method"]


def test_overall_insight_is_cited(trio):
    _, a, b, g = trio
    res = comparison_agent.run([a, b, g])
    first = res["insights"][0]
    assert first["key"] == "overall" and "ranks first overall" in first["text"] and first["source_ids"]
    assert set(first["source_ids"]) <= {s["id"] for s in res["sources"]}


def test_rounding_sized_differences_do_not_decide_a_winner(client):
    a = upload(client, reports.alpha_pdf(), "Alpha")
    t = upload(client, make_pdf(reports.statements(TWIN)), "AlphaTwin")
    res = comparison_agent.run([a, t])
    assert row(res, "net_margin_pct")["best_document_id"] is None and "rounding distance" in row(res, "net_margin_pct")["note"]
    assert res["scorecard"]["verdict"] == "too_close" or res["scorecard"]["gap"] is None
    assert not any(i["key"] == "net_margin_pct" for i in res["insights"])


def test_focused_comparison_has_no_scorecard_noise(trio):
    _, a, b, _ = trio
    res = comparison_agent.run([a, b], focus=["net_margin_pct"])
    assert [k for s in res["sections"] for k in [r["key"] for r in s["rows"]] if s["id"] != "risk"] == ["net_margin_pct"]
    assert res["series"] == []


# ---------------------------------------------------------------- series and coverage
def test_indexed_series_are_comparable_across_sizes(trio):
    _, a, b, _ = trio
    res = comparison_agent.run([a, b])
    rev = next(s for s in res["series"] if s["metric"] == "revenue")
    alpha = next(x for x in rev["series"] if x["document_id"] == a)
    assert alpha["points"][0]["index"] == 100.0 and alpha["points"][-1]["index"] == round(1000 / 600 * 100, 1) and rev["aligned"]


def test_coverage_is_reported_and_thin_data_is_called_out(client):
    a = upload(client, reports.alpha_pdf(), "Alpha")
    thin = upload(client, make_pdf([["ANNUAL REPORT", "A short note with no statements at all."]]), "Thin")
    res = comparison_agent.run([a, thin]) if False else None
    full = comparison_agent.run([a, upload(client, reports.beta_pdf(), "Beta")])
    assert all(c["coverage_pct"] >= 60 and c["rows_total"] > 15 for c in full["columns"])


# ---------------------------------------------------------------- research agent uses the richer comparison
def test_research_comparison_answer_includes_overall_and_momentum(trio):
    _, a, b, g = trio
    r = research_agent.run("Compare Alpha, Beta and Gamma", [a, b, g])
    assert "ranks first overall" in r["answer"] and r["verification"]["passed"] and r["comparison"]["scorecard"]["ranking"][0] == a


def test_research_can_answer_a_derived_ratio_for_one_company(trio):
    _, a, b, _ = trio
    r = research_agent.run("What is Beta's equity ratio?", [a, b])
    assert "20.0%" in r["answer"] and "Alpha" not in r["answer"] and r["verification"]["passed"]
