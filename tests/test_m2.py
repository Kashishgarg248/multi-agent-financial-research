"""Milestone 2: Extraction Agent, Red Flag Agent, orchestration, analysis API."""
import io
import json

import pytest

from app import db
from app.agents import extraction_agent
from app.config import settings
from app.services import statements, store, textflags
from tests import reports
from tests.pdfmaker import make_pdf


def upload(client, pdf, company="Alpha", name="r.pdf"):
    sid = client.application.config.setdefault("_sid", client.post("/api/sessions", json={"name": "s"}).get_json()["id"])
    r = client.post(f"/api/sessions/{sid}/documents", content_type="multipart/form-data", data={
        "file": (io.BytesIO(pdf), name), "company": company, "fiscal_year": "FY2026"})
    return r.get_json()["id"]


def analysis(client, doc_id):
    return client.get(f"/api/documents/{doc_id}/analysis").get_json()


def metric(a, name, period="current"):
    return next(m for m in a["metrics"] if m["metric"] == name and m["period"] == period)


# ---------------- extraction ----------------
def test_extraction_values_pages_units_and_quotes(client):
    a = analysis(client, upload(client, reports.alpha_pdf()))
    rev = metric(a, "revenue")
    assert (rev["value"], rev["page"], rev["unit"], rev["basis"], rev["confidence"]) == (1000.0, 3, "inr crore", "consolidated", "high")
    assert metric(a, "revenue", "previous")["value"] == 800.0
    assert "Revenue from operations | 22 | 1,000 | 800" in rev["quote"]               # verbatim row, note column included in the quote
    assert metric(a, "interest_expense")["value"] == 10.0                            # note column '24' dropped via the header
    assert metric(a, "net_profit")["value"] == 200.0 and metric(a, "total_assets")["page"] == 4
    assert metric(a, "capex")["value"] == -80.0                                      # brackets = negative
    ocf = metric(a, "operating_cash_flow")
    assert ocf["value"] == 240.0 and ocf["page"] == 5                                # label wrapped over two lines
    assert all(m["confidence"] != "low" for m in a["metrics"]) and not any(m["warning"] for m in a["metrics"])


def test_consolidated_beats_standalone_and_narrative_mentions_are_ignored(client):
    a = analysis(client, upload(client, reports.alpha_pdf()))
    assert metric(a, "revenue")["value"] == 1000.0 and metric(a, "net_profit")["value"] == 200.0   # not the standalone 700 / 90
    assert all(m["page"] != 1 for m in a["metrics"])                                                # management discussion page


def test_ratios_are_computed_in_python_from_extracted_figures(client):
    a = analysis(client, upload(client, reports.alpha_pdf()))
    r = {(x["name"], x["period"]): x for x in a["ratios"]}
    assert r[("net_margin_pct", "current")]["value"] == 20.0
    assert r[("revenue_growth_pct", "current")]["value"] == 25.0
    assert r[("debt_to_equity", "current")]["value"] == 0.125
    assert r[("current_ratio", "current")]["value"] == 2.25
    assert r[("operating_margin_pct", "current")]["value"] == 29.0                  # EBIT = PBT + finance costs = 290
    assert r[("interest_coverage", "current")]["value"] == 29.0
    assert "profit_before_tax" in r[("interest_coverage", "current")]["formula"]
    assert r[("free_cash_flow", "current")]["value"] == 160.0


def test_reversed_column_order_is_detected(client):
    a = analysis(client, upload(client, reports.alpha_pdf(reversed_cols=True)))
    assert metric(a, "revenue")["value"] == 1000.0 and metric(a, "revenue", "previous")["value"] == 800.0


def test_sanity_checks_lower_confidence_and_exclude_figures_from_ratios(client):
    bad = dict(reports.ALPHA, ca=("5,000", "800"))                                  # current assets > total assets
    a = analysis(client, upload(client, make_pdf(reports.statements(bad))))
    ca = metric(a, "current_assets")
    assert ca["confidence"] == "low" and "exceed total assets" in ca["warning"]
    assert not any(r["name"] == "current_ratio" and r["period"] == "current" for r in a["ratios"])


def test_unit_detection_variants():
    for text, want in (("(Rs. in crore)", "inr crore"), ("(\u20b9 in crore)", "inr crore"), ("(` in crore)", "inr crore"),
                       ("(USD in millions)", "usd million"), ("($ in millions)", "usd million"), ("Rs. in lakhs", "inr lakh")):
        assert statements.detect_unit(text) == want, text
    assert statements.detect_unit("We added 3 million customers this year") is None


def test_row_parsing_and_integrity():
    assert statements.parse_row("Total assets | 2,000 | 1,800") == ("Total assets", ["2,000", "1,800"])
    assert statements.parse_row("Total assets 2,000 1,800") == ("Total assets", ["2,000", "1,800"])
    assert statements.parse_row("Revenue grew by 5 percent over the previous year") is None
    assert statements.pick_values(["22", "1,000", "800"])[:2] == (1000.0, 800.0)
    assert statements.pick_values(["(80)", "(70)"])[:2] == (-80.0, -70.0)
    assert statements.quote_contains("Capex | (80) | (70)", -80.0) and not statements.quote_contains("Capex | (80) | (70)", 81.0)
    assert statements.match_metric("Revenue from operations (Refer note 22)")[0][0] == "revenue"
    assert statements.match_metric("Revenue recognition policy") == [] and statements.match_metric("Total revenue growth") == []


# ---------------- red flags ----------------
def test_healthy_company_has_no_risk_flags_and_boilerplate_is_ignored(client):
    a = analysis(client, upload(client, reports.alpha_pdf()))
    cats = {f["category"] for f in a["red_flags"]}
    assert cats == {"emphasis_of_matter"}                                            # going concern / fraud boilerplate NOT flagged
    f = a["red_flags"][0]
    assert f["severity"] == "low" and f["detected_by"] == "text" and f["page"] == 2 and f["quote"] == "Emphasis of Matter"


def test_weak_company_gets_rule_and_text_flags_with_evidence(client):
    a = analysis(client, upload(client, reports.beta_pdf(), "Beta"))
    by = {f["category"]: f for f in a["red_flags"]}
    assert {"revenue_decline", "margin_compression", "high_leverage", "liquidity", "earnings_quality", "auditor_opinion"} <= set(by)
    assert by["high_leverage"]["severity"] == "high" and by["high_leverage"]["detected_by"] == "rule"
    assert by["liquidity"]["page"] == 4 and "Total current assets" in by["liquidity"]["quote"] and "[p.4]" in by["liquidity"]["quote"]
    assert by["auditor_opinion"]["detected_by"] == "text" and by["auditor_opinion"]["quote"] == "Qualified Opinion"
    assert [f["severity"] for f in a["red_flags"]] == sorted((f["severity"] for f in a["red_flags"]), key=["high", "medium", "low"].index)


def test_text_flags_need_headings_not_boilerplate():
    pages = {1: "Conclude on the appropriateness of the going concern basis.\nfraud or error\nwe do not express an opinion on internal controls.",
             2: "Material Uncertainty Related to Going Concern\nsubstantial doubt about the Company's ability to continue as a going concern",
             3: "Disclaimer of Opinion\nThe company received a show cause notice from the regulator."}
    got = {(f["category"], f["page"]) for f in textflags.scan(pages)}
    assert ("going_concern", 2) in got and ("auditor_opinion", 3) in got and ("regulatory_action", 3) in got
    assert not any(p == 1 for _, p in got) or ("auditor_opinion", 1) in got            # page 1 only trips the explicit 'do not express an opinion on the' phrase


# ---------------- orchestration ----------------
def test_pipeline_records_each_agent_and_marks_analysis_done(client):
    did = upload(client, reports.alpha_pdf())
    a = analysis(client, did)
    d = a["document"]
    assert d["status"] == "indexed" and d["analysis_status"] == "done" and d["metric_count"] >= 12 and d["flag_count"] == 1
    runs = {r["agent"]: r for r in a["runs"]}
    assert list(runs) == ["document", "extraction", "red_flag"] and all(r["status"] == "done" and r["duration_s"] >= 0 for r in runs.values())
    assert runs["extraction"]["summary"]["core_found"] == 10 and runs["extraction"]["summary"]["ratios"] >= 10
    assert runs["red_flag"]["summary"]["flags"] == 1 and runs["document"]["summary"]["pages"] == 6


def test_a_failing_agent_does_not_break_search_and_is_reported(client, monkeypatch):
    def boom(doc_id):
        raise RuntimeError("table layout not understood")
    monkeypatch.setattr(extraction_agent, "run", boom)
    did = upload(client, reports.alpha_pdf())
    a = analysis(client, did)
    runs = {r["agent"]: r for r in a["runs"]}
    assert runs["extraction"]["status"] == "failed" and "table layout" in runs["extraction"]["error"]
    assert runs["red_flag"]["status"] == "skipped"                                   # its rules read the extracted figures: skipped, not a silent "no flags"
    assert a["document"]["status"] == "indexed" and a["document"]["analysis_status"] == "failed"
    assert client.get("/api/search", query_string={"q": "revenue", "doc_ids": did}).get_json()   # still searchable


def test_unreadable_pdf_never_reaches_the_analysis_agents(client):
    did = upload(client, b"not a pdf", name="x.pdf")
    a = analysis(client, did)
    assert a["document"]["status"] == "failed" and a["document"]["analysis_status"] is None
    assert [r["agent"] for r in a["runs"]] == ["document"] and a["runs"][0]["status"] == "failed"


def test_reanalyze_replaces_results_and_validates_state(client):
    did = upload(client, reports.alpha_pdf())
    db.execute("DELETE FROM metrics WHERE document_id=?", (did,))
    assert analysis(client, did)["document"]["metric_count"] == 0
    assert client.post(f"/api/documents/{did}/reanalyze").status_code == 202
    a = analysis(client, did)
    assert a["document"]["metric_count"] >= 12 and a["document"]["analysis_status"] == "done"
    assert db.one("SELECT COUNT(*) AS n FROM agent_runs WHERE document_id=? AND agent='extraction'", (did,))["n"] == 2
    assert client.post("/api/documents/999/reanalyze").status_code == 404
    bad = upload(client, b"junk", name="y.pdf")
    assert client.post(f"/api/documents/{bad}/reanalyze").status_code == 400


def test_deleting_a_document_removes_its_analysis(client):
    did = upload(client, reports.alpha_pdf())
    assert client.delete(f"/api/documents/{did}").status_code == 200
    for table in ("metrics", "ratios", "red_flags", "agent_runs", "chunks"):
        assert db.one(f"SELECT COUNT(*) AS n FROM {table} WHERE document_id=?", (did,))["n"] == 0


def test_database_from_the_previous_version_is_upgraded(tmp_path, monkeypatch):
    import sqlite3
    path = str(tmp_path / "old.db")
    con = sqlite3.connect(path)
    con.executescript("CREATE TABLE documents (id INTEGER PRIMARY KEY, session_id INTEGER, company_id INTEGER, filename TEXT NOT NULL, "
                      "file_path TEXT NOT NULL, fiscal_year TEXT, status TEXT NOT NULL DEFAULT 'uploaded', error TEXT, progress INTEGER NOT NULL DEFAULT 0, "
                      "page_count INTEGER NOT NULL DEFAULT 0, chunk_count INTEGER NOT NULL DEFAULT 0, is_seed INTEGER NOT NULL DEFAULT 0, search_mode TEXT, "
                      "detail TEXT, timings_json TEXT, word_count INTEGER NOT NULL DEFAULT 0, table_lines INTEGER NOT NULL DEFAULT 0, "
                      "empty_pages INTEGER NOT NULL DEFAULT 0, started_at TEXT, finished_at TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);"
                      "INSERT INTO documents(filename, file_path, status) VALUES ('old.pdf','x','indexed');")
    con.commit(); con.close()
    monkeypatch.setattr(settings, "db_path", path)
    db.init_db()
    assert {"analysis_status", "analysis_detail"} <= {r["name"] for r in db.rows("PRAGMA table_info(documents)")}
    assert db.one("SELECT COUNT(*) AS n FROM metrics")["n"] == 0 and db.one("SELECT filename FROM documents")["filename"] == "old.pdf"


# ---------------- the assistant answers from the extracted data ----------------
@pytest.fixture
def chat2(client):
    sid = client.post("/api/sessions", json={"name": "s"}).get_json()["id"]
    for pdf, name in ((reports.alpha_pdf(), "Alpha"), (reports.beta_pdf(), "Beta")):
        client.post(f"/api/sessions/{sid}/documents", content_type="multipart/form-data",
                    data={"file": (io.BytesIO(pdf), f"{name}.pdf"), "company": name, "fiscal_year": "FY2026"})

    def ask(message, history=None):
        return client.post("/api/help/chat", json={"message": message, "session_id": sid, "history": history or []}).get_json()
    return ask


def test_assistant_lists_red_flags_with_evidence(chat2):
    r = chat2("what are the red flags for Beta?")
    assert r["mode"] == "analysis" and "HIGH" in r["answer"] and "liquidity" in r["answer"] and "Alpha" not in r["answer"]
    liq = next(s for s in r["sources"] if "Total current assets" in s["snippet"])
    assert liq["page"] == 4 and liq["company"] == "Beta"
    both = chat2("any risks or concerns?")
    assert "Alpha" in both["answer"] and "Beta" in both["answer"]


def test_assistant_answers_figures_and_ratios_with_pages(chat2):
    r = chat2("what is Alpha's revenue?")
    assert r["mode"] == "analysis" and "1,000 inr crore" in r["answer"] and "previous year 800" in r["answer"]
    assert r["sources"][0]["page"] == 3 and "Revenue from operations" in r["sources"][0]["snippet"]
    r = chat2("what is the debt to equity of Beta")
    assert "2.40x" in r["answer"] and "Calculated" in r["answer"] and "borrowings" in r["answer"]
    r = chat2("what is the net margin")
    assert "20.0%" in r["answer"] and "2.2%" in r["answer"]                      # both companies, calculated values


def test_usage_questions_are_not_hijacked_by_the_analysis_answers(chat2):
    for q in ("how do I see the red flags?", "where can I find the metrics?"):
        r = chat2(q)
        assert r["mode"] == "guide" and r["matched"] == "analysis_tab" and r["action"]["tab"] == "analysis", q
    assert chat2("how are the numbers checked")["matched"] == "how_checked"


# ---------------- evaluation of the Extraction / Red Flag agents ----------------
def test_evaluation_reports_extraction_coverage_traceability_and_accuracy(client):
    from app.services import evaluation
    a, b = upload(client, reports.alpha_pdf(), "Alpha"), upload(client, reports.beta_pdf(), "Beta")
    truth = "revenue | current | 1000\nnet profit | previous | 150\ntotal assets | 2000 | Alpha\nrevenue | 123 | Alpha\nnonsense | 5"
    r = evaluation.run([a, b], per_doc=10, truth_text=truth)
    ext = r["extraction"]
    assert [e["label"] for e in ext["per_doc"]] == ["Alpha FY2026", "Beta FY2026"]
    alpha = ext["per_doc"][0]
    assert alpha["core_found"] == 10 and alpha["traceable_pct"] == 100.0 and alpha["confidence"]["low"] == 0 and alpha["ratios"] >= 10
    assert alpha["flags"] == {"total": 1, "high": 0, "medium": 0, "low": 1, "rule": 0, "text": 1}
    beta = ext["per_doc"][1]
    assert beta["flags"]["high"] >= 3 and beta["flags"]["rule"] >= 4 and beta["extraction_s"] is not None
    acc = ext["accuracy"]
    # lines without a company apply to both documents: revenue 1000 and previous net profit 150 are right for Alpha, wrong for Beta
    assert acc["cases"] == 6 and acc["correct"] == 3                      # the 'nonsense' line is ignored
    assert any(m["expected"] == 123.0 and m["doc"] == "Alpha FY2026" for m in acc["mismatches"])     # a wrong expected value is caught
    assert any(m["doc"] == "Beta FY2026" and m["metric"] == "revenue" and m["got"] == 900.0 for m in acc["mismatches"])
    assert r["summary"]["core_coverage"] == 100.0 and r["summary"]["extraction_accuracy"] == 50.0
    page = evaluation.render_html(r)
    for part in ("Extraction and Red Flag agents", "Accuracy against supplied values", "wrong or missing"):
        assert part in page, part
    from html.parser import HTMLParser

    class Balanced(HTMLParser):
        VOID = {"meta", "br", "hr", "img", "input", "link"}

        def __init__(self):
            super().__init__()
            self.stack, self.bad = [], []

        def handle_starttag(self, tag, attrs):
            if tag not in self.VOID:
                self.stack.append(tag)

        def handle_endtag(self, tag):
            if tag in self.VOID:
                return
            self.stack.pop() if self.stack and self.stack[-1] == tag else self.bad.append(tag)

    p = Balanced()
    p.feed(page)
    assert p.stack == [] and p.bad == []                                   # the report is well-formed HTML


def test_evaluation_recommends_when_few_figures_are_found(client):
    from app.services import evaluation
    did = upload(client, make_pdf([["Just a letter to shareholders.", "Nothing tabular here at all."]]), "Empty")
    r = evaluation.run([did], per_doc=5)
    e = r["extraction"]["per_doc"][0]
    assert e["core_found"] == 0 and e["core_coverage_pct"] == 0.0
    assert any("0 of 10 core figures" in x["text"] for x in r["recommendations"])


def test_assistant_states_the_true_flag_count_when_it_shows_only_the_top_ones(chat2):
    r = chat2("what are the red flags for Beta?")
    total = db.one("SELECT COUNT(*) AS n FROM red_flags f JOIN documents d ON d.id=f.document_id WHERE d.filename='Beta.pdf'")["n"]
    assert total > 6 and f"{total} flags (showing the 6 most severe)" in r["answer"]
