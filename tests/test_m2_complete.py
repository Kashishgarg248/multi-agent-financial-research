"""Milestone 2 completion: trends, key performance numbers, anomaly rules, source faithfulness, retries,
sequential orchestration, ground-truth workflow and seed validation."""
import io
import json
import os

import pytest

from app import db
from app.agents import extraction_agent
from app.config import settings
from app.services import audit, evaluation, statements
from tests import reports
from tests.pdfmaker import make_pdf
from tests.test_m2 import analysis, metric, upload


def ratio(a, name, period="current"):
    return next(r for r in a["ratios"] if r["name"] == name and r["period"] == period)


def flags(a):
    return {f["category"]: f for f in a["red_flags"]}


# ============ 1. revenue trends and key performance numbers ============
def test_multi_year_trends_are_extracted_oldest_first_with_cagr(client):
    a = analysis(client, upload(client, reports.alpha_pdf(trends=True)))
    t = {x["metric"]: x for x in a["trends"]}
    rev = t["revenue"]
    assert rev["kind"] == "table" and rev["page"] == 7 and rev["unit"] == "inr crore"
    assert [p["label"] for p in rev["points"]] == ["2022", "2023", "2024", "2025", "2026"]
    assert [p["value"] for p in rev["points"]] == [600, 650, 700, 800, 1000]
    assert ratio(a, "revenue_cagr_pct")["value"] == pytest.approx(13.62, abs=0.01)
    assert ratio(a, "net_profit_cagr_pct")["value"] == pytest.approx(13.62, abs=0.2)
    margin = t["net_margin_pct"]
    assert margin["kind"] == "computed" and margin["points"][0]["value"] == 20.0 and margin["points"][-1]["value"] == 20.0


def test_a_latest_year_first_table_is_reversed_to_chronological_order(client):
    a = analysis(client, upload(client, reports.beta_pdf(trends=True), "Beta"))
    rev = next(x for x in a["trends"] if x["metric"] == "revenue")
    assert [p["label"] for p in rev["points"]] == ["2022", "2023", "2024", "2025", "2026"]
    assert [p["value"] for p in rev["points"]] == [1300, 1200, 1100, 1000, 900]


def test_without_a_multi_year_table_the_trend_falls_back_to_two_points(client):
    a = analysis(client, upload(client, reports.alpha_pdf()))
    rev = next(x for x in a["trends"] if x["metric"] == "revenue")
    assert rev["kind"] == "two-point" and [p["label"] for p in rev["points"]] == ["Previous year", "Latest year"]
    assert [p["value"] for p in rev["points"]] == [800, 1000] and not any(r["name"].endswith("_cagr_pct") for r in a["ratios"])


def test_key_performance_numbers_eps_dividend_and_contingent_liabilities(client):
    pages = [["CONSOLIDATED STATEMENT OF PROFIT AND LOSS", "(Rs. in crore)", reports.row("Revenue from operations", "1,000", "800"),
              reports.row("Profit for the year", "200", "150"), "Earnings per equity share (in Rs.)",
              reports.row("Basic", "20.5", "15.1"), reports.row("Diluted", "20.4", "15.0")],
             ["CONSOLIDATED BALANCE SHEET", "(Rs. in crore)", reports.row("Total equity", "1,200", "1,000"), reports.row("Total assets", "2,000", "1,800")],
             ["NOTES TO THE FINANCIAL STATEMENTS", "(Rs. in crore)", reports.row("Contingent liabilities", "75", "60"),
              reports.row("Dividend per share (in Rs.)", "8.0", "7.0")]]
    a = analysis(client, upload(client, make_pdf(pages)))
    eps, dps, cl = metric(a, "eps"), metric(a, "dividend_per_share"), metric(a, "contingent_liabilities")
    assert (eps["value"], eps["unit"], eps["confidence"]) == (20.5, "inr per share", "high")      # "Basic", not "Diluted"
    assert (dps["value"], dps["unit"], dps["confidence"]) == (8.0, "inr per share", "high")
    assert (cl["value"], cl["unit"], cl["confidence"]) == (75.0, "inr crore", "high")
    assert ratio(a, "contingent_to_equity_pct")["value"] == pytest.approx(6.25)
    assert "contingent_liabilities" not in flags(a)


# ============ 2. red flags: anomalies, rising debt, falling margins, sustained declines ============
def test_unusual_patterns_are_flagged_for_the_weak_company_and_not_the_healthy_one(client):
    beta = flags(analysis(client, upload(client, reports.beta_pdf(), "Beta")))
    for cat in ("rising_debt", "debt_growth", "interest_burden", "cash_decline", "profit_swing", "unusual_tax_rate", "margin_compression", "high_leverage"):
        assert cat in beta, cat
    assert beta["debt_growth"]["severity"] == "medium" and "71.4%" in beta["debt_growth"]["description"]
    assert "finance costs rose 100.0%" in beta["interest_burden"]["description"].lower()
    assert "[p.4]" in beta["cash_decline"]["quote"] and "Cash and cash equivalents" in beta["cash_decline"]["quote"]
    assert set(flags(analysis(client, upload(client, reports.alpha_pdf(), "Alpha", "a.pdf")))) == {"emphasis_of_matter"}


def test_negative_equity_revenue_jump_and_profit_cash_divergence(client):
    odd = dict(reports.ALPHA, eq=("(100)", "1,000"), revenue=("1,800", "800"), np=("300", "200"), ocf=("150", "240"))
    f = flags(analysis(client, upload(client, make_pdf(reports.statements(odd)))))
    assert f["negative_equity"]["severity"] == "high"
    assert f["unusual_revenue_jump"]["severity"] == "low" and "125.0%" in f["unusual_revenue_jump"]["description"]
    assert "rose 50.0% while operating cash flow fell 37.5%" in f["profit_cash_divergence"]["description"]


def test_large_contingent_liabilities_are_flagged_with_evidence(client):
    pages = [["CONSOLIDATED BALANCE SHEET", "(Rs. in crore)", reports.row("Total equity", "1,000", "900"), reports.row("Total assets", "3,000", "2,800")],
             ["NOTES TO THE FINANCIAL STATEMENTS", reports.row("Contingent liabilities", "600", "500")]]
    f = flags(analysis(client, upload(client, make_pdf(pages))))
    assert f["contingent_liabilities"]["severity"] == "high" and "60.0% of total equity" in f["contingent_liabilities"]["description"]
    assert "Contingent liabilities" in f["contingent_liabilities"]["quote"]
    cl = metric(analysis(client, upload(client, make_pdf(pages), "Again", "again.pdf")), "contingent_liabilities")
    assert cl["unit"] == "inr crore" and "unit of the financial statements was assumed" in cl["warning"]   # inherited, and said so


def test_sustained_multi_year_declines_are_flagged_from_the_summary_table(client):
    a = analysis(client, upload(client, reports.beta_pdf(trends=True), "Beta"))
    f = flags(a)
    for cat in ("sustained_revenue_decline", "sustained_profit_decline", "sustained_margin_decline"):
        assert cat in f and f[cat]["severity"] == "medium" and f[cat]["detected_by"] == "rule", cat
    assert f["sustained_revenue_decline"]["page"] == 7 and "Revenue from operations" in f["sustained_revenue_decline"]["quote"]
    assert "falls" not in f["sustained_margin_decline"]["description"] and "% to" in f["sustained_margin_decline"]["description"]
    alpha = flags(analysis(client, upload(client, reports.alpha_pdf(trends=True), "Alpha", "a.pdf")))
    assert not [c for c in alpha if c.startswith("sustained")]


# ============ 3. source faithfulness ============
def test_faithfulness_audit_passes_on_untouched_output_and_counts_everything(client):
    did = upload(client, reports.alpha_pdf(trends=True))
    a = analysis(client, did)
    fa = a["faithfulness"]
    assert fa["faithfulness_pct"] == 100.0 and fa["failures"] == []
    assert fa["figures"]["total"] == fa["figures"]["quote_on_page"] == fa["figures"]["number_in_quote"] >= 24
    assert fa["trends"]["total"] >= 15 and fa["flags"] == {"total": 1, "evidenced": 1}


def test_faithfulness_audit_catches_tampered_figures_trends_and_flags(client):
    did = upload(client, reports.beta_pdf(trends=True), "Beta")
    db.execute("UPDATE metrics SET value=999999 WHERE document_id=? AND metric='revenue' AND period='current'", (did,))
    db.execute("UPDATE metrics SET quote='Revenue from operations | 1 | 2' WHERE document_id=? AND metric='total_assets' AND period='current'", (did,))
    db.execute("UPDATE trends SET quote='Invented row | 1 | 2 | 3 | 4 | 5' WHERE document_id=? AND metric='net_profit'", (did,))
    db.execute("UPDATE red_flags SET quote='[p.4] A row that is not in the report' WHERE document_id=? AND category='liquidity'", (did,))
    fa = audit.faithfulness(did)
    assert fa["faithfulness_pct"] < 100
    problems = {(f["item"], f["problem"]) for f in fa["failures"]}
    assert ("figure revenue (current)", "number not in row") in problems
    assert ("figure total_assets (current)", "row not on page") in problems
    assert any(i.startswith("trend net_profit") for i, _ in problems) and ("red flag liquidity", "evidence not found on its page") in problems


def test_evaluation_includes_faithfulness_and_trend_counts_and_warns_on_failures(client):
    did = upload(client, reports.alpha_pdf(trends=True))
    r = evaluation.run([did], per_doc=5)
    e = r["extraction"]["per_doc"][0]
    assert e["faithfulness_pct"] == 100.0 and e["trend_series"] >= 3 and r["summary"]["source_faithfulness"] == 100.0
    assert "Source faithfulness" in evaluation.render_html(r)
    db.execute("UPDATE metrics SET quote='nothing like the page' WHERE document_id=? AND metric='net_profit'", (did,))
    warn = [x["text"] for x in evaluation.run([did], per_doc=5)["recommendations"] if "source faithfulness" in x["text"]]
    assert warn and "could not be traced" in warn[0]


# ============ 4. orchestration: sequential, recorded, retried ============
def test_agents_run_strictly_in_order_and_each_finishes_before_the_next_starts(client):
    did = upload(client, reports.alpha_pdf())
    runs = db.rows("SELECT agent, started_at, finished_at, status FROM agent_runs WHERE document_id=? ORDER BY id", (did,))
    assert [r["agent"] for r in runs] == ["document", "extraction", "red_flag"] and all(r["status"] == "done" for r in runs)
    for a, b in zip(runs, runs[1:]):
        assert a["finished_at"] <= b["started_at"]


def test_a_transient_failure_is_retried_and_recorded(client, monkeypatch):
    from app import orchestrator
    monkeypatch.setattr(orchestrator, "RETRY_DELAY", 0)
    real, calls = extraction_agent.run, {"n": 0}

    def flaky(doc_id):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("temporary glitch")
        return real(doc_id)

    monkeypatch.setattr(extraction_agent, "run", flaky)
    a = analysis(client, upload(client, reports.alpha_pdf()))
    ext = next(r for r in a["runs"] if r["agent"] == "extraction")
    assert ext["status"] == "done" and ext["attempts"] == 2 and a["document"]["analysis_status"] == "done" and a["document"]["metric_count"] >= 12


def test_a_persistent_failure_stops_after_the_retry_and_is_reported(client, monkeypatch):
    from app import orchestrator
    monkeypatch.setattr(orchestrator, "RETRY_DELAY", 0)
    monkeypatch.setattr(extraction_agent, "run", lambda d: (_ for _ in ()).throw(RuntimeError("always broken")))
    a = analysis(client, upload(client, reports.alpha_pdf()))
    ext = next(r for r in a["runs"] if r["agent"] == "extraction")
    assert ext["status"] == "failed" and ext["attempts"] == 2 and "always broken" in ext["error"]
    assert a["document"]["analysis_status"] == "failed" and any(r["agent"] == "red_flag" and r["status"] == "skipped" for r in a["runs"])


# ============ 5. ground truth and the assistant ============
def test_truth_template_leaves_values_empty_and_shows_where_to_look(client):
    did = upload(client, reports.alpha_pdf())
    text = client.get("/api/evaluation/truth-template", query_string={"doc_ids": did}).get_json()["text"]
    assert "# ---- Alpha FY2026 ----" in text and "revenue | current |  | Alpha" in text and "found on p.3" in text
    assert evaluation.parse_truth(text) == []                                   # nothing is scored until the user types real values
    filled = text.replace("revenue | current |  | Alpha", "revenue | current | 1000 | Alpha")
    assert evaluation.parse_truth(filled) == [{"metric": "revenue", "period": "current", "value": 1000.0, "company": "Alpha"}]
    assert client.get("/api/evaluation/truth-template").status_code == 400


def test_assistant_answers_trend_and_kpi_questions(client):
    sid = client.post("/api/sessions", json={"name": "s"}).get_json()["id"]
    client.post(f"/api/sessions/{sid}/documents", content_type="multipart/form-data", data={
        "file": (io.BytesIO(reports.alpha_pdf(trends=True)), "a.pdf"), "company": "Alpha", "fiscal_year": "FY2026"})
    ask = lambda q: client.post("/api/help/chat", json={"message": q, "session_id": sid}).get_json()
    r = ask("what is the revenue trend of Alpha?")
    assert r["mode"] == "analysis" and "2022: 600" in r["answer"] and "2026: 1,000" in r["answer"] and "13.6%" in r["answer"] and r["sources"][0]["page"] == 7
    r = ask("what is the earnings per share")
    assert "20.5" in r["answer"] and "per share" in r["answer"]


# ============ 6. seed documents: load, analyse, validate ============
def test_seed_loader_runs_the_whole_pipeline_and_validation_writes_a_report(client, tmp_path):
    from scripts import ingest_seed, validate_seed
    seed_dir = tmp_path / "seeds"
    seed_dir.mkdir()
    (seed_dir / "alpha_seed.pdf").write_bytes(reports.alpha_pdf(trends=True))
    (seed_dir / "beta_seed.pdf").write_bytes(reports.beta_pdf(trends=True))
    os.makedirs(settings.upload_dir, exist_ok=True)
    seeds = [("alpha_seed.pdf", "Alpha", "FY2026"), ("beta_seed.pdf", "Beta", "FY2026"), ("missing.pdf", "Ghost", "FY2026")]
    done = ingest_seed.ingest(seeds, str(seed_dir), log=lambda *_: None)
    assert len(done) == 2 and all(d["is_seed"] and d["analysis_status"] == "done" for d in done)
    assert ingest_seed.ingest(seeds, str(seed_dir), log=lambda *_: None) == []                # second run skips what is loaded

    truth = tmp_path / "truth.txt"
    truth.write_text("# comment\nrevenue | current | 1000 | Alpha   # checked p.3\nnet profit | current | 200 | Alpha\n"
                     "revenue | current | 900 | Beta\ntotal assets | current | 1 | Beta   # deliberately wrong\ncash | current |  | Beta\n")
    report, out_json = tmp_path / "report.html", tmp_path / "results.json"
    r = validate_seed.run(str(truth), str(report), str(out_json), log=lambda *_: None)
    acc = r["extraction"]["accuracy"]
    assert (acc["cases"], acc["correct"]) == (4, 3) and acc["mismatches"][0]["metric"] == "total_assets"
    assert all(e["faithfulness_pct"] == 100.0 for e in r["extraction"]["per_doc"])
    html = report.read_text(encoding="utf-8")
    assert "Source faithfulness" in html and "Accuracy against supplied values" in html and "Alpha FY2026" in html
    assert json.loads(out_json.read_text())["summary"]["extraction_accuracy"] == 75.0


def test_seed_validation_without_ground_truth_still_reports_faithfulness(client, tmp_path):
    from scripts import ingest_seed, validate_seed
    (tmp_path / "a.pdf").write_bytes(reports.alpha_pdf())
    os.makedirs(settings.upload_dir, exist_ok=True)
    ingest_seed.ingest([("a.pdf", "Alpha", "FY2026")], str(tmp_path), log=lambda *_: None)
    lines = []
    r = validate_seed.run(str(tmp_path / "none.txt"), str(tmp_path / "r.html"), str(tmp_path / "r.json"), log=lines.append)
    assert r["extraction"]["accuracy"] is None and r["summary"]["source_faithfulness"] == 100.0
    assert any("no ground truth supplied" in l for l in lines)


def test_old_m2_database_gets_trends_table_and_attempts_column(tmp_path, monkeypatch):
    import sqlite3
    path = str(tmp_path / "m2old.db")
    con = sqlite3.connect(path)
    con.executescript("CREATE TABLE agent_runs (id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL, agent TEXT NOT NULL, status TEXT NOT NULL, "
                      "started_at TEXT, finished_at TEXT, duration_s REAL, summary_json TEXT, error TEXT);"
                      "INSERT INTO agent_runs(document_id, agent, status) VALUES (1,'document','done');")
    con.commit(); con.close()
    monkeypatch.setattr(settings, "db_path", path)
    db.init_db()
    assert "attempts" in {r["name"] for r in db.rows("PRAGMA table_info(agent_runs)")}
    assert db.one("SELECT COUNT(*) AS n FROM trends")["n"] == 0 and db.one("SELECT attempts FROM agent_runs")["attempts"] == 1
