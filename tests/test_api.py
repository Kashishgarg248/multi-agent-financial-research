import io

from tests.pdfmaker import SAMPLE, make_pdf


def upload(client, sid, name="alpha.pdf", data=None, company="Alpha", fy="FY2026"):
    return client.post(f"/api/sessions/{sid}/documents", content_type="multipart/form-data", data={
        "file": (io.BytesIO(data if data is not None else make_pdf(SAMPLE)), name),
        "company": company, "fiscal_year": fy})


def test_health_and_static_index(client):
    h = client.get("/api/health").get_json()
    assert h["ok"] is True and h["semantic_search"] is True and h["embedding_model"] == "local-hash-512" and h["vector_backend"] == "sqlite" and h["assistant_mode"] == "offline"
    assert client.get("/api/nope").status_code == 404


def test_full_flow_session_upload_index_search_delete(client):
    sid = client.post("/api/sessions", json={"name": "IT sector study"}).get_json()["id"]
    assert client.post("/api/sessions", json={"name": " "}).status_code == 400
    r = upload(client, sid)
    assert r.status_code == 202
    doc = client.get(f"/api/documents/{r.get_json()['id']}").get_json()
    assert doc["status"] == "indexed" and doc["progress"] == 100 and doc["pages"] == 3
    assert doc["chunks"] >= 3 and doc["search_mode"] == "hybrid" and doc["company"] == "Alpha"

    hits = client.get("/api/search", query_string={"q": "revenue from operations", "doc_ids": doc["id"]}).get_json()
    assert hits[0]["page"] == 2 and "Revenue from operations" in hits[0]["text"]
    assert hits[0]["company"] == "Alpha" and hits[0]["score"] == 1.0
    assert hits[0]["section"].startswith("CONSOLIDATED STATEMENT")
    assert "Revenue from operations | 1,000 | 800" in hits[0]["text"]      # table row kept as one line

    borrow = client.get("/api/search", query_string={"q": "total borrowings", "doc_ids": doc["id"], "top_k": 1}).get_json()
    assert borrow[0]["page"] == 3

    page = client.get(f"/api/documents/{doc['id']}/pages/2").get_json()
    assert "Profit for the year" in page["text"]
    assert client.get(f"/api/documents/{doc['id']}/pages/99").status_code == 404

    assert [d["id"] for d in client.get(f"/api/sessions/{sid}/documents").get_json()] == [doc["id"]]
    assert client.get("/api/sessions").get_json()[0]["documents"] == 1
    assert client.delete(f"/api/documents/{doc['id']}").status_code == 200
    assert client.get(f"/api/sessions/{sid}/documents").get_json() == []
    assert client.get("/api/search", query_string={"q": "revenue", "doc_ids": doc["id"]}).get_json() == []


def test_bad_inputs(client):
    sid = client.post("/api/sessions", json={"name": "s"}).get_json()["id"]
    assert upload(client, sid, name="notes.txt", data=b"hello").status_code == 400
    assert upload(client, 999).status_code == 404
    r = upload(client, sid, name="broken.pdf", data=b"this is not a pdf")
    doc = client.get(f"/api/documents/{r.get_json()['id']}").get_json()
    assert doc["status"] == "failed" and "PDF" in doc["error"]
    assert client.get("/api/search", query_string={"q": "x"}).status_code == 400
    assert client.get("/api/search", query_string={"q": "", "doc_ids": "1"}).status_code == 400
    assert client.get("/api/search", query_string={"q": "x", "doc_ids": "abc"}).status_code == 400


def test_seed_documents_are_visible_to_every_session_and_protected(client):
    from app import db
    from app.agents import document_agent
    from app.orchestrator import run_ingestion_pipeline
    from app.config import settings
    import os
    os.makedirs(settings.upload_dir, exist_ok=True)
    path = os.path.join(settings.upload_dir, "seed.pdf")
    open(path, "wb").write(make_pdf(SAMPLE))
    d = document_agent.create_record(file_path=path, filename="seed.pdf", session_id=None, company="Beta",
                                     fiscal_year="FY2026", is_seed=True)
    run_ingestion_pipeline(d["id"])
    s1 = client.post("/api/sessions", json={"name": "one"}).get_json()["id"]
    s2 = client.post("/api/sessions", json={"name": "two"}).get_json()["id"]
    for sid in (s1, s2):
        docs = client.get(f"/api/sessions/{sid}/documents").get_json()
        assert docs[0]["is_seed"] and docs[0]["status"] == "indexed"
    assert client.delete(f"/api/documents/{d['id']}").status_code == 400
