"""Research workspace and session management: named sessions, rename, delete (with everything inside), and document management."""
import io
import os

from app import db
from app.services import store
from tests import reports


def add(client, sid, name="Alpha", is_seed=False):
    r = client.post(f"/api/sessions/{sid}/documents", content_type="multipart/form-data",
                    data={"file": (io.BytesIO(reports.alpha_pdf()), "r.pdf"), "company": name, "fiscal_year": "FY2025"})
    assert r.status_code == 202
    return r.get_json()["id"]


def test_sessions_are_named_listed_renamed_and_validated(client):
    a = client.post("/api/sessions", json={"name": "Peers FY2025"}).get_json()["id"]
    b = client.post("/api/sessions", json={"name": "Banks"}).get_json()["id"]
    assert [s["name"] for s in client.get("/api/sessions").get_json()] == ["Banks", "Peers FY2025"]
    assert client.patch(f"/api/sessions/{a}", json={"name": "IT services"}).get_json()["name"] == "IT services"
    assert client.patch(f"/api/sessions/{a}", json={"name": " "}).status_code == 400
    assert client.patch("/api/sessions/999", json={"name": "x"}).status_code == 404
    assert client.post("/api/sessions", json={"name": " "}).status_code == 400
    assert b != a


def test_documents_are_kept_per_session_and_can_be_removed(client):
    a, b = (client.post("/api/sessions", json={"name": n}).get_json()["id"] for n in ("A", "B"))
    d1, d2 = add(client, a), add(client, b, "Beta")
    assert [d["id"] for d in client.get(f"/api/sessions/{a}/documents").get_json()] == [d1]
    assert client.delete(f"/api/documents/{d1}").status_code == 200
    assert client.get(f"/api/sessions/{a}/documents").get_json() == [] and client.get(f"/api/documents/{d2}").status_code == 200


def test_deleting_a_session_removes_everything_in_it_and_nothing_else(client):
    a, b = (client.post("/api/sessions", json={"name": n}).get_json()["id"] for n in ("A", "B"))
    d1, d2 = add(client, a), add(client, b, "Beta")
    path = db.one("SELECT file_path FROM documents WHERE id=?", (d1,))["file_path"]
    client.post("/api/research/ask", json={"session_id": a, "message": "What is Alpha's revenue?", "doc_ids": [d1]})
    client.post(f"/api/sessions/{a}/reports", json={"doc_ids": [d1]})
    assert os.path.exists(path)
    r = client.delete(f"/api/sessions/{a}")
    assert r.status_code == 200 and r.get_json()["documents_removed"] == 1
    for table, col in (("documents", "session_id"), ("research_messages", "session_id"), ("reports", "session_id")):
        assert db.one(f"SELECT COUNT(*) AS n FROM {table} WHERE {col}=?", (a,))["n"] == 0
    assert db.one("SELECT COUNT(*) AS n FROM chunks WHERE document_id=?", (d1,))["n"] == 0 and not os.path.exists(path)
    assert store.search("revenue", [d1]) == []
    assert client.get(f"/api/documents/{d2}").status_code == 200 and store.search("revenue", [d2])         # the other session is untouched
    assert client.delete(f"/api/sessions/{a}").status_code == 404


def test_seed_files_survive_deleting_their_session(client, tmp_path):
    sid = client.post("/api/sessions", json={"name": "Seed"}).get_json()["id"]
    d = add(client, sid)
    path = db.one("SELECT file_path FROM documents WHERE id=?", (d,))["file_path"]
    db.execute("UPDATE documents SET is_seed=1 WHERE id=?", (d,))
    client.delete(f"/api/sessions/{sid}")
    assert os.path.exists(path)                                                                             # the shipped seed PDF is never deleted
