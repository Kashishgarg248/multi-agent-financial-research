"""Orchestration reliability: partial results, skipped agents, retries, idempotent re-runs, restart recovery, health."""
import io

import pytest

from app import db, orchestrator
from app.agents import document_agent, extraction_agent, redflag_agent, research_agent
from app.services import facts
from tests import reports


def upload(client, pdf=None, company="Alpha"):
    sid = client.application.config.setdefault("_sid", client.post("/api/sessions", json={"name": "s"}).get_json()["id"])
    r = client.post(f"/api/sessions/{sid}/documents", content_type="multipart/form-data",
                    data={"file": (io.BytesIO(pdf or reports.alpha_pdf()), "r.pdf"), "company": company, "fiscal_year": "FY2026"})
    return r.get_json()["id"]


def status(doc_id):
    d = document_agent.get_document(doc_id)
    return d["analysis_status"], d["analysis_detail"]


@pytest.fixture(autouse=True)
def fast_retry(monkeypatch):
    monkeypatch.setattr(orchestrator, "RETRY_DELAY", 0.0)


def test_red_flag_failure_leaves_a_partial_document_that_agents_use_honestly(client, monkeypatch):
    def boom(doc_id):
        raise RuntimeError("rule engine exploded")
    monkeypatch.setattr(redflag_agent, "run", boom)
    d = upload(client)
    st, detail = status(d)
    assert st == "partial" and "red flags" in detail
    doc = facts.analysed_documents([d])[0]
    assert facts.has_figures(doc) and not facts.has_flags(doc)
    r = research_agent.run("What is Alpha's revenue?", [d])
    assert "1,000 inr crore" in r["answer"]                                     # the figures are still usable
    flags = research_agent.run("What are the red flags?", [d])
    assert "found no red flags" not in flags["answer"]                           # never claims "none" when the agent did not run
    from app.agents import report_agent
    rep = report_agent.build([d])
    assert any("Red Flag Agent has not finished" in i["text"] for b in rep["sections"][0]["blocks"] for i in b["items"])
    assert any("not finished analysis" in w or "may be incomplete" in w for w in rep["warnings"])


def test_extraction_failure_skips_red_flags_and_marks_failed(client, monkeypatch):
    def boom(doc_id):
        raise RuntimeError("cannot read statements")
    monkeypatch.setattr(extraction_agent, "run", boom)
    d = upload(client)
    st, detail = status(d)
    assert st == "failed" and "extraction" in detail and "skipped" in detail
    runs = {r["agent"]: r for r in db.rows("SELECT agent, status, attempts FROM agent_runs WHERE document_id=?", (d,))}
    assert runs["extraction"]["status"] == "failed" and runs["extraction"]["attempts"] == 2          # retried once
    assert runs["red_flag"]["status"] == "skipped"
    assert document_agent.get_document(d)["status"] == "indexed"                                      # still searchable


def test_a_transient_failure_is_retried_and_succeeds(client, monkeypatch):
    real, calls = extraction_agent.run, {"n": 0}

    def flaky(doc_id):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("temporary glitch")
        return real(doc_id)
    monkeypatch.setattr(extraction_agent, "run", flaky)
    d = upload(client)
    assert status(d)[0] == "done" and calls["n"] == 2
    assert db.one("SELECT attempts FROM agent_runs WHERE document_id=? AND agent='extraction'", (d,))["attempts"] == 2


def test_rerunning_analysis_is_idempotent_and_repairs_a_partial_document(client, monkeypatch):
    real = redflag_agent.run
    monkeypatch.setattr(redflag_agent, "run", lambda doc_id: (_ for _ in ()).throw(RuntimeError("x")))
    d = upload(client)
    assert status(d)[0] == "partial"
    before = db.one("SELECT COUNT(*) AS n FROM metrics WHERE document_id=?", (d,))["n"]
    monkeypatch.setattr(redflag_agent, "run", real)
    r = client.post(f"/api/documents/{d}/reanalyze")
    assert r.status_code == 202 and status(d)[0] == "done"
    assert db.one("SELECT COUNT(*) AS n FROM metrics WHERE document_id=?", (d,))["n"] == before             # no duplicate rows
    flags = db.one("SELECT COUNT(*) AS n FROM red_flags WHERE document_id=?", (d,))["n"]
    orchestrator.run_analysis_only(d)
    assert db.one("SELECT COUNT(*) AS n FROM red_flags WHERE document_id=?", (d,))["n"] == flags


def test_restart_recovery_resumes_interrupted_work(client):
    d = upload(client)
    row = document_agent.get_document(d)
    # simulate a crash: analysis was running, a run was left open, and another upload never got past parsing
    db.execute("UPDATE documents SET analysis_status='running', analysis_detail='Extraction Agent: reading' WHERE id=?", (d,))
    db.execute("INSERT INTO agent_runs(document_id, agent, status, started_at) VALUES (?,?,?,?)", (d, "extraction", "running", "2026-01-01 00:00:00"))
    stuck = db.execute("INSERT INTO documents(session_id, filename, file_path, status) VALUES (?,?,?,?)", (row["session_id"], "x.pdf", row["file_path"], "parsing"))
    gone = db.execute("INSERT INTO documents(session_id, filename, file_path, status) VALUES (?,?,?,?)", (row["session_id"], "y.pdf", "/nonexistent/y.pdf", "chunking"))
    out = orchestrator.recover_interrupted()
    assert out["runs_closed"] == 1 and out["reanalysed"] == 1 and out["reingested"] == 1 and out["failed"] == 1
    assert status(d)[0] == "done" and document_agent.get_document(stuck)["status"] == "indexed"
    g = document_agent.get_document(gone)
    assert g["status"] == "failed" and "upload it again" in g["error"]
    assert orchestrator.recover_interrupted() == {"reingested": 0, "reanalysed": 0, "failed": 0, "runs_closed": 0}      # nothing left to do


def test_health_summarises_runs(client, monkeypatch):
    upload(client)
    monkeypatch.setattr(redflag_agent, "run", lambda doc_id: (_ for _ in ()).throw(RuntimeError("bad rule")))
    upload(client, reports.beta_pdf(), "Beta")
    h = client.get("/api/agents/health").get_json()
    assert h["agents"]["extraction"]["success_rate"] == 1.0 and h["agents"]["red_flag"]["failed"] == 1
    assert h["agents"]["red_flag"]["retried"] == 1 and "bad rule" in h["agents"]["red_flag"]["last_error"]
    assert h["documents"].get("done") == 1 and h["documents"].get("partial") == 1


def test_bad_uploads_fail_cleanly_without_breaking_later_ones(client):
    sid = client.post("/api/sessions", json={"name": "bad"}).get_json()["id"]
    for name, data in (("empty.pdf", b""), ("junk.pdf", b"%PDF-1.4 not really"), ("text.pdf", b"hello")):
        r = client.post(f"/api/sessions/{sid}/documents", content_type="multipart/form-data", data={"file": (io.BytesIO(data), name)})
        assert r.status_code in (202, 400, 422)
        if r.status_code == 202:
            assert document_agent.get_document(r.get_json()["id"])["status"] == "failed"
    good = client.post(f"/api/sessions/{sid}/documents", content_type="multipart/form-data", data={"file": (io.BytesIO(reports.alpha_pdf()), "ok.pdf"), "company": "A"})
    assert status(good.get_json()["id"])[0] == "done"
