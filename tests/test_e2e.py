"""End-to-end: upload reports in different layouts, run every agent, and validate collaboration, extraction, citations and the report.
Also proves the checks themselves are not rubber stamps: tampered data and broken agents make them fail."""
import io

import pytest

from app import db
from app.agents import redflag_agent, report_agent
from app.services import e2e, facts, report_pdf, store
from tests import format_pdfs, reports


def upload(client, pdf, company):
    sid = client.application.config.setdefault("_sid", client.post("/api/sessions", json={"name": "e2e"}).get_json()["id"])
    r = client.post(f"/api/sessions/{sid}/documents", content_type="multipart/form-data", data={"file": (io.BytesIO(pdf), "r.pdf"), "company": company, "fiscal_year": "FY2025"})
    assert r.status_code == 202
    return r.get_json()["id"]


@pytest.fixture
def mixed(client):
    ids = {"Alpha": upload(client, reports.alpha_pdf(trends=True), "Alpha"), "Beta": upload(client, reports.beta_pdf(trends=True), "Beta"),
           "Ifrs": upload(client, format_pdfs.ifrs_translation_pdf(), "Ifrs"), "Quarterly": upload(client, format_pdfs.quarterly_pdf(), "Quarterly")}
    return client, ids


def by_id(res):
    return {c["id"]: c for c in res["checks"]}


def test_extraction_is_correct_in_every_layout(mixed):
    _, ids = mixed
    f = facts.load(ids["Ifrs"])
    assert facts.usable_metric(f, "revenue")["value"] == 890884.0 and facts.usable_metric(f, "revenue", "previous")["value"] == 897603.0
    assert facts.usable_metric(f, "net_profit")["value"] == 133130.0 and facts.usable_metric(f, "borrowings_total")["value"] == 145000.0
    q = facts.load(ids["Quarterly"])
    assert facts.usable_metric(q, "revenue")["value"] == 255324.0 and facts.usable_metric(q, "net_profit")["value"] == 48797.0
    assert round(q["ratios"][("net_margin_pct", "current")]["value"], 1) == 19.1


def test_the_whole_workspace_passes_every_end_to_end_check(mixed):
    _, ids = mixed
    truth = ("# ---- Ifrs FY2025 ----\nrevenue | current | 890884 | Ifrs\nrevenue | previous | 897603 | Ifrs\nnet_profit | current | 133130 | Ifrs\n"
             "# ---- Quarterly FY2025 ----\nrevenue | current | 255324 | Quarterly\nnet_profit | current | 48797 | Quarterly\nrevenue | previous | 240893 | Quarterly\n")
    res = e2e.validate(list(ids.values()), truth)
    failed = [c for c in res["checks"] if not c["passed"]]
    assert not failed, failed
    ck = by_id(res)
    assert ck["accuracy"]["detail"].startswith("6 of 6") and ck["research_sources"]["detail"].startswith(ck["research_sources"]["detail"].split(" of ")[0])
    assert res["summary"]["all_passed"] and res["summary"]["total"] >= 13


def test_the_report_covers_every_company_in_every_section_and_pdf(mixed):
    _, ids = mixed
    rep = report_agent.build(list(ids.values()))
    assert rep["completeness"]["complete"] and rep["verification"]["passed"]
    rf = next(s for s in rep["sections"] if s["id"] == "red_flags")
    assert [b["heading"] for b in rf["blocks"]] == ["Alpha FY2025", "Beta FY2025", "Ifrs FY2025", "Quarterly FY2025"]
    outlook = next(s for s in rep["sections"] if s["id"] == "outlook")
    stated = [b for b in outlook["blocks"] if b["stated"]]
    assert {b["heading"] for b in stated} == {"Ifrs FY2025", "Quarterly FY2025"}                  # only the two reports whose text has an outlook
    assert "improve operating margins" in stated[0]["stated"][0]["text"]
    from pypdf import PdfReader
    text = "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(report_pdf.render_pdf(rep))).pages)
    for title in e2e.SECTION_TITLES:
        assert title in text
    assert "890,884" in text and "2,55,324" in text and "Grounding check: passed" in text


def test_agents_work_together_across_formats(mixed):
    from app.agents import research_agent
    _, ids = mixed
    r = research_agent.run("Compare net margin of Ifrs and Quarterly", [ids["Ifrs"], ids["Quarterly"]])
    assert r["comparison"] and r["verification"]["passed"] and "Quarterly" in r["answer"]
    sc = r["comparison"]["scorecard"]
    assert sc["ranking"][0] == ids["Ifrs"] or sc["ranking"][0] == ids["Quarterly"] or sc["verdict"] == "too_close"


# ------------------------------------------------------------------ the checks must be able to fail
def test_tampered_stored_quote_is_caught(mixed):
    _, ids = mixed
    db.execute("UPDATE metrics SET quote='Revenue from operations | 22 | 9,999 | 9,999' WHERE document_id=? AND metric='revenue' AND period='current'", (ids["Alpha"],))
    res = e2e.validate([ids["Alpha"], ids["Beta"]])
    assert not by_id(res)["faithfulness"]["passed"] and not res["summary"]["all_passed"]


def test_citations_that_do_not_match_their_page_are_caught(mixed, monkeypatch):
    _, ids = mixed
    monkeypatch.setattr(store, "pages", lambda doc_id: {1: "nothing relevant here"})
    res = e2e.validate([ids["Alpha"], ids["Beta"]])
    ck = by_id(res)
    assert not ck["research_sources"]["passed"] and not ck["citations"]["passed"]


def test_a_broken_agent_shows_up_in_collaboration_and_completeness(client, monkeypatch):
    monkeypatch.setattr(redflag_agent, "run", lambda d: (_ for _ in ()).throw(RuntimeError("rules broken")))
    a, b = upload(client, reports.alpha_pdf(), "Alpha"), upload(client, reports.beta_pdf(), "Beta")
    ck = by_id(e2e.validate([a, b]))
    assert not ck["pipeline"]["passed"] and "red_flag=failed" in ck["pipeline"]["detail"]
    assert not ck["completeness"]["passed"] and "Red flags" in ck["completeness"]["detail"]


def test_unreadable_extraction_is_reported_not_hidden(client):
    from tests.pdfmaker import make_pdf
    a = upload(client, make_pdf([["A report with prose only.", "There are no statements in this document at all."]]), "Prose")
    res = e2e.validate([a])
    assert not by_id(res)["coverage"]["passed"]


def test_validate_endpoint(mixed):
    client, ids = mixed
    r = client.post("/api/e2e/validate", json={"doc_ids": [ids["Alpha"], ids["Beta"]]})
    assert r.status_code == 200 and r.get_json()["summary"]["all_passed"]
    assert client.post("/api/e2e/validate", json={"doc_ids": []}).get_json()["summary"]["passed"] == 0
