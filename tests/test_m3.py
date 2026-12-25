"""Milestone 3: Research Agent, Comparison Agent, chat API, Report Agent (executive summary + key financials)."""
import io
import json

import pytest

from app import db
from app.agents import comparison_agent, report_agent, research_agent
from app.services import facts, llm, nlq
from tests import reports
from tests.pdfmaker import make_pdf


def upload(client, pdf, company, fy="FY2026"):
    sid = client.application.config.setdefault("_sid", client.post("/api/sessions", json={"name": "s"}).get_json()["id"])
    r = client.post(f"/api/sessions/{sid}/documents", content_type="multipart/form-data",
                    data={"file": (io.BytesIO(pdf), "r.pdf"), "company": company, "fiscal_year": fy})
    assert r.status_code == 202, r.get_json()
    return r.get_json()["id"]


def sid_of(client):
    return client.application.config["_sid"]


@pytest.fixture
def two(client):
    a = upload(client, reports.alpha_pdf(trends=True), "Alpha")
    b = upload(client, reports.beta_pdf(trends=True), "Beta")
    return client, a, b


def scaled(g, k):
    """Same company expressed in another scale: every printed number multiplied by k."""
    def conv(s):
        neg = s.startswith("(")
        n = int(s.strip("()").replace(",", "")) * k
        return f"({n:,})" if neg else f"{n:,}"
    return {key: (conv(a), conv(b)) for key, (a, b) in g.items()}


# ============================================================== question understanding
def test_split_multipart_question():
    qs = nlq.split_questions("What is Alpha's revenue and net profit, and how does it compare with Beta? Also list the red flags.")
    assert len(qs) == 3 and "revenue and net profit" in qs[0]                    # two metrics joined by 'and' stay one lookup
    assert [nlq.intent(q, 2) for q in qs] == ["metric", "compare", "flags"]


def test_split_numbered_questions_and_limit():
    qs = nlq.split_questions("1) What is the debt to equity? 2) Which company has better margins? 3) Any auditor qualification?")
    assert len(qs) == 3
    assert len(nlq.split_questions(" ".join(f"What is revenue {i}?" for i in range(12)))) == 5


def test_metric_matching_prefers_longer_phrase():
    assert nlq.match_metrics("profit before tax")[0] == ["profit_before_tax"]
    assert nlq.match_ratios("what are the margins") == ["net_margin_pct", "operating_margin_pct"]


# ============================================================== units
def test_unit_conversion_same_currency_only():
    assert facts.to_millions(1000, "inr crore") == (10000.0, "inr")
    assert facts.to_millions(100000, "inr lakh") == (10000.0, "inr")
    assert facts.to_millions(5, "inr per share")[0] is None


# ============================================================== comparison agent
def test_comparison_ranks_and_cites(two):
    _, a, b = two
    res = comparison_agent.run([a, b])
    rows = {r["key"]: r for s in res["sections"] for r in s["rows"]}
    assert rows["net_margin_pct"]["best_document_id"] == a and rows["net_margin_pct"]["worst_document_id"] == b
    assert rows["debt_to_equity"]["best_document_id"] == a                       # lower is better
    assert rows["revenue"]["compared"] and rows["revenue"]["leader_document_id"] == a
    ids = {s["id"] for s in res["sources"]}
    for r in rows.values():
        for c in r["cells"]:
            if c["value"] is not None and r["kind"] != "count":
                assert c["source_id"] in ids, r["key"]                              # every figure has a citation
    assert res["insights"] and all(set(i["source_ids"]) <= ids for i in res["insights"])


def test_comparison_normalises_scale(client):
    a = upload(client, reports.alpha_pdf(), "Alpha")
    lakh = upload(client, make_pdf(reports.statements(scaled(reports.ALPHA, 100), unit="(Rs. in lakh)")), "AlphaLakh")
    res = comparison_agent.run([a, lakh])
    rev = next(r for s in res["sections"] for r in s["rows"] if r["key"] == "revenue")
    assert rev["compared"]
    m = [c["millions"] for c in rev["cells"]]
    assert m[0] == m[1] == 10000.0                                              # 1,000 crore == 100,000 lakh


def test_comparison_refuses_to_rank_different_currencies(client):
    a = upload(client, reports.alpha_pdf(), "Alpha")
    usd = upload(client, make_pdf(reports.statements(reports.BETA, unit="(USD in millions)")), "BetaUS")
    res = comparison_agent.run([a, usd])
    rev = next(r for s in res["sections"] for r in s["rows"] if r["key"] == "revenue")
    assert not rev["compared"] and "different currencies" in rev["note"]
    assert any("different currencies" in w for w in res["warnings"])
    margin = next(r for s in res["sections"] for r in s["rows"] if r["key"] == "net_margin_pct")
    assert margin["compared"]                                                   # ratios stay comparable


def test_comparison_warns_on_year_mismatch_and_validates(client):
    a = upload(client, reports.alpha_pdf(), "Alpha", "FY2025")
    b = upload(client, reports.beta_pdf(), "Beta", "FY2026")
    assert any("different fiscal years" in w for w in comparison_agent.run([a, b])["warnings"])
    with pytest.raises(ValueError):
        comparison_agent.run([a])
    with pytest.raises(ValueError):
        comparison_agent.run([a, 99999])


def test_comparison_focus_limits_rows(two):
    _, a, b = two
    res = comparison_agent.run([a, b], focus=["net_margin_pct"])
    assert [r["key"] for s in res["sections"] for r in s["rows"] if s["id"] != "risk"] == ["net_margin_pct"]


# ============================================================== research agent
def test_multipart_question_runs_each_part_with_citations(two):
    _, a, b = two
    r = research_agent.run("What is Alpha's revenue and net profit, and how does it compare with Beta? Also list the red flags.", [a, b])
    assert [s["intent"] for s in r["steps"]] == ["metric", "compare", "flags"]
    assert all(s["status"] == "answered" and s["reasoning"] for s in r["steps"])
    assert r["comparison"] is not None
    assert "1,000 inr crore" in r["answer"] and "200 inr crore" in r["answer"]
    assert r["verification"]["passed"] and r["verification"]["numbers_supported"] == r["verification"]["numbers_checked"] > 0
    used = {s["id"] for s in r["sources"]}
    import re
    assert set(re.findall(r"\[(S\d+)\]", r["answer"])) <= used
    assert all(s["page"] and s["snippet"] for s in r["sources"])


def test_ratio_answer_shows_calculation(two):
    _, a, b = two
    r = research_agent.run("What is Beta's debt to equity ratio?", [a, b])
    assert "2.40x" in r["answer"] and "calculated as" in r["answer"]
    assert all("Alpha" not in f["text"] for s in r["steps"] for f in s["findings"])      # company named => only that company


def test_unanswerable_question_is_not_guessed(two):
    _, a, b = two
    r = research_agent.run("What is the capital of France?", [a, b])
    assert not r["found"] and "couldn't find" in r["answer"] and r["sources"] == []
    assert r["verification"]["passed"]


def test_explain_question_lists_what_moved(two):
    _, a, b = two
    r = research_agent.run("Why did Beta's profit fall?", [a, b])
    assert "finance costs rose" in r["answer"] and "do not say why" in r["answer"]
    assert r["verification"]["passed"]


def test_trend_question_uses_multi_year_table(two):
    _, a, b = two
    r = research_agent.run("Show the revenue trend for Alpha", [a, b])
    assert "2022: 600" in r["answer"] and "13.6%" in r["answer"]


def test_followup_uses_previous_question(two):
    _, a, b = two
    r = research_agent.run("and last year?", [a, b], history=[{"role": "user", "text": "What is Alpha's revenue?"}])
    assert "previous year" in r["answer"] and "800 inr crore" in r["answer"]


def test_auditor_question_finds_the_qualification(two):
    _, a, b = two
    r = research_agent.run("Is there an auditor qualification?", [a, b])
    assert "Beta FY2026" in r["answer"] and "qualified or adverse opinion" in r["answer"]
    assert "no red flags in that area" in r["answer"]                              # and says so for Alpha


def test_document_text_question_is_answered_from_passages(two):
    _, a, b = two
    r = research_agent.run("What does the report say about the merger in note 40?", [a, b])
    assert r["found"] and "note 40" in r["answer"] and r["sources"][0]["page"] == 2


def test_scope_is_limited_to_selected_documents(two):
    _, a, b = two
    r = research_agent.run("What is the revenue?", [b])
    assert "Alpha" not in r["answer"] and "900 inr crore" in r["answer"]
    with pytest.raises(ValueError):
        research_agent.run("What is the revenue?", [])


# ---- AI synthesis is accepted only when it is grounded
def fake_llm(monkeypatch, answer, plan=None):
    monkeypatch.setattr(llm, "enabled", lambda: True)

    def gen(system, user, **kw):
        return plan if plan is not None and "sub-questions" in system else answer
    monkeypatch.setattr(llm, "generate", gen)


def test_ai_answer_accepted_when_grounded(two, monkeypatch):
    _, a, b = two
    fake_llm(monkeypatch, "Alpha FY2026 reported revenue of 1,000 inr crore [S1]. That is up from 800 inr crore a year earlier [S1].")
    r = research_agent.run("What is Alpha's revenue?", [a, b])
    assert r["mode"] == "research-ai" and r["verification"]["passed"] and r["ai_note"] is None


def test_ai_answer_with_invented_number_is_rejected(two, monkeypatch):
    _, a, b = two
    fake_llm(monkeypatch, "Alpha FY2026 reported revenue of 1,250 inr crore [S1].")
    r = research_agent.run("What is Alpha's revenue?", [a, b])
    assert r["mode"] == "research-extract" and "1,250" not in r["answer"] and "1,000 inr crore" in r["answer"]
    assert "grounding check" in r["ai_note"]


def test_ai_answer_with_uncited_or_unknown_source_is_rejected(two, monkeypatch):
    _, a, b = two
    for bad in ("Alpha FY2026 reported strong revenue growth.", "Alpha FY2026 reported revenue of 1,000 inr crore [S99]."):
        fake_llm(monkeypatch, bad)
        assert research_agent.run("What is Alpha's revenue?", [a, b])["mode"] == "research-extract"


def test_ai_plan_is_used_when_valid_and_ignored_when_not(two, monkeypatch):
    _, a, b = two
    fake_llm(monkeypatch, "x [S1].", plan='["What is Alpha revenue?", "What is Beta net profit?"]')
    r = research_agent.run("Tell me Alpha revenue and Beta net profit please, thanks a lot for the help with this one", [a, b])
    assert r["planned_by"] == "ai" and len(r["steps"]) == 2
    fake_llm(monkeypatch, "x [S1].", plan="not json")
    assert research_agent.run("What is Alpha revenue? Also what is Beta revenue?", [a, b])["planned_by"] == "rules"


# ============================================================== chat API
def test_ask_api_persists_history_and_scopes(two):
    client, a, b = two
    sid = sid_of(client)
    r = client.post("/api/research/ask", json={"session_id": sid, "message": "What is Alpha's net margin?", "doc_ids": [a, b]})
    assert r.status_code == 200 and "20.0%" in r.get_json()["answer"]
    r2 = client.post("/api/research/ask", json={"session_id": sid, "message": "and last year?", "doc_ids": [a, b]})
    assert "18.8%" in r2.get_json()["answer"]                                       # follow-up resolved from stored history
    hist = client.get(f"/api/sessions/{sid}/research").get_json()
    assert [m["role"] for m in hist] == ["user", "assistant", "user", "assistant"] and hist[1]["result"]["steps"]
    client.delete(f"/api/sessions/{sid}/research")
    assert client.get(f"/api/sessions/{sid}/research").get_json() == []


def test_ask_api_validation(two):
    client, a, _ = two
    sid = sid_of(client)
    assert client.post("/api/research/ask", json={"session_id": sid, "message": "  ", "doc_ids": [a]}).status_code == 400
    assert client.post("/api/research/ask", json={"session_id": 9999, "message": "hi", "doc_ids": [a]}).status_code == 404
    assert client.post("/api/research/ask", json={"session_id": sid, "message": "revenue?", "doc_ids": []}).status_code == 400


def test_compare_api(two):
    client, a, b = two
    r = client.post("/api/compare", json={"doc_ids": [a, b]})
    assert r.status_code == 200 and r.get_json()["columns"][0]["label"] == "Alpha FY2026"
    assert client.post("/api/compare", json={"doc_ids": [a]}).status_code == 400


# ============================================================== report agent
def test_report_structure_and_sections(two):
    _, a, b = two
    rep = report_agent.build([a, b])
    status = {s["id"]: s["status"] for s in rep["structure"]}
    assert set(status.values()) == {"implemented"} and list(status) == ["executive_summary", "key_financials", "red_flags", "company_comparison", "outlook", "references"]
    es, kf = rep["sections"][:2]
    assert [bl["type"] for bl in es["blocks"]] == ["company", "company", "cross"]
    assert es["blocks"][1]["level"] == "High" and es["blocks"][0]["level"] == "Low"
    assert len(kf["tables"]) == 2 and kf["side_by_side"]["columns"]
    alpha_rows = {r["label"]: r for r in kf["tables"][0]["statement_lines"]}
    assert alpha_rows["Revenue"]["current"] == "1,000" and alpha_rows["Revenue"]["previous"] == "800" and alpha_rows["Revenue"]["change"] == "+25.0%"


def test_report_is_fully_cited_and_verified(two):
    _, a, b = two
    rep = report_agent.build([a, b])
    v = rep["verification"]
    assert v["passed"] and v["cited_sentences"] == v["sentences"] > 0 and v["numbers_supported"] == v["numbers_checked"]
    ids = {s["id"] for s in rep["sources"]}
    for t in rep["sections"][1]["tables"]:
        for r in t["statement_lines"] + t["ratios"]:
            assert r["source_ids"] and set(r["source_ids"]) <= ids


def test_report_single_document_and_exports(client):
    a = upload(client, reports.alpha_pdf(), "Alpha")
    rep = report_agent.build([a], title="Alpha review")
    assert rep["title"] == "Alpha review" and rep["sections"][1]["side_by_side"] is None
    md, html = report_agent.render_markdown(rep), report_agent.render_html(rep)
    assert "## Executive summary" in md and "## References" in md and "| Revenue | 1,000 | 800 | +25.0% |" in md
    assert "<h1>Alpha review</h1>" in html and "id='S1'" in html and "not investment advice" in html
    assert "<script" not in html


def test_report_html_escapes_text(client):
    a = upload(client, reports.alpha_pdf(), "Alpha")
    html = report_agent.render_html(report_agent.build([a], title="<script>alert(1)</script>"))
    assert "<script>alert" not in html and "&lt;script&gt;" in html


def test_report_ai_polish_only_when_grounded(two, monkeypatch):
    _, a, b = two
    fake_llm(monkeypatch, "Alpha FY2026 reported revenue of 9,999 inr crore [S1].")
    assert not report_agent.build([a])["ai_polished"]
    fake_llm(monkeypatch, "Alpha FY2026 reported revenue of 1,000 inr crore [S1]. Its net profit was 200 inr crore [S2].")
    rep = report_agent.build([a], ai_polish=True)
    assert rep["ai_polished"] and rep["verification"]["passed"]


def test_report_api_roundtrip(two):
    client, a, b = two
    sid = sid_of(client)
    r = client.post(f"/api/sessions/{sid}/reports", json={"doc_ids": [a, b], "title": "Peers"})
    assert r.status_code == 201
    rid = r.get_json()["id"]
    assert client.get(f"/api/reports/{rid}").get_json()["title"] == "Peers"
    assert [x["id"] for x in client.get(f"/api/sessions/{sid}/reports").get_json()] == [rid]
    md = client.get(f"/api/reports/{rid}/download?format=md")
    assert md.status_code == 200 and "attachment" in md.headers["Content-Disposition"] and "# Peers" in md.get_data(as_text=True)
    assert client.get(f"/api/reports/{rid}/download?format=html").status_code == 200
    pdf = client.get(f"/api/reports/{rid}/download?format=pdf")
    assert pdf.status_code == 200 and pdf.data.startswith(b"%PDF") and pdf.headers["Content-Type"] == "application/pdf"
    assert client.get(f"/api/reports/{rid}/download?format=docx").status_code == 400
    assert client.post(f"/api/sessions/{sid}/reports", json={"doc_ids": []}).status_code == 400
    assert client.delete(f"/api/reports/{rid}").status_code == 200 and client.get(f"/api/reports/{rid}").status_code == 404
