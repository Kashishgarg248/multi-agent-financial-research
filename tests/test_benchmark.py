"""The benchmark follows uploads automatically."""
import io

from app import db
from tests import reports


def add(client, sid, name, pdf):
    r = client.post(f"/api/sessions/{sid}/documents", content_type="multipart/form-data", data={"file": (io.BytesIO(pdf), "r.pdf"), "company": name, "fiscal_year": "FY2025"})
    return r.get_json()["id"]


def test_benchmark_appears_by_itself_when_the_second_company_is_analysed(client):
    sid = client.post("/api/sessions", json={"name": "peers"}).get_json()["id"]
    add(client, sid, "Alpha", reports.alpha_pdf(trends=True))
    first = client.get(f"/api/sessions/{sid}/benchmark").get_json()
    assert first["available"] is False and "at least two" in first["reason"]
    assert db.one("SELECT COUNT(*) AS n FROM comparisons WHERE session_id=?", (sid,))["n"] == 0
    add(client, sid, "Beta", reports.beta_pdf(trends=True))
    assert db.one("SELECT COUNT(*) AS n FROM comparisons WHERE session_id=?", (sid,))["n"] == 1            # stored without anyone asking
    b = client.get(f"/api/sessions/{sid}/benchmark").get_json()
    assert b["available"] and len(b["doc_ids"]) == 2 and b["result"]["scorecard"]["ranking"] and b["result"]["insights"]


def test_benchmark_includes_shared_seed_companies_and_tracks_changes(client):
    from app import seed
    import os, tempfile
    d = tempfile.mkdtemp()
    open(os.path.join(d, "tcs_ar_2025.pdf"), "wb").write(reports.beta_pdf(trends=True))
    seed.load_on_start(seed_dir=d)
    sid = client.post("/api/sessions", json={"name": "mine"}).get_json()["id"]
    mine = add(client, sid, "Alpha", reports.alpha_pdf(trends=True))
    b = client.get(f"/api/sessions/{sid}/benchmark").get_json()
    assert b["available"] and len(b["doc_ids"]) == 2                                                          # my document and the seed company
    client.delete(f"/api/documents/{mine}")
    from app.orchestrator import refresh_benchmark
    refresh_benchmark(sid)
    assert client.get(f"/api/sessions/{sid}/benchmark").get_json()["available"] is False                      # nothing stale is left behind


def test_deleting_the_session_removes_its_benchmark(client):
    sid = client.post("/api/sessions", json={"name": "x"}).get_json()["id"]
    add(client, sid, "Alpha", reports.alpha_pdf()), add(client, sid, "Beta", reports.beta_pdf())
    assert db.one("SELECT COUNT(*) AS n FROM comparisons WHERE session_id=?", (sid,))["n"] == 1
    client.delete(f"/api/sessions/{sid}")
    assert db.one("SELECT COUNT(*) AS n FROM comparisons WHERE session_id=?", (sid,))["n"] == 0
