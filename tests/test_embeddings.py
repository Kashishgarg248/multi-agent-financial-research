import hashlib
import io
import math
import re

from app.config import settings
from app.services import embeddings
from tests.pdfmaker import SAMPLE, make_pdf


def fake_post(url, payload, retries=4):
    def vec(text):
        v = [0.0] * 64
        for w in re.findall(r"[a-z]+", text.lower()):
            v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 64] += 1
        return v
    if "batchEmbedContents" in url:
        return {"embeddings": [{"values": vec(r["content"]["parts"][0]["text"])} for r in payload["requests"]]}
    return {"embedding": {"values": vec(payload["content"]["parts"][0]["text"])}}


def _setup(client, monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "test-key")
    sid = client.post("/api/sessions", json={"name": "s"}).get_json()["id"]
    r = client.post(f"/api/sessions/{sid}/documents", content_type="multipart/form-data",
                    data={"file": (io.BytesIO(make_pdf(SAMPLE)), "a.pdf"), "company": "Alpha"})
    return client.get(f"/api/documents/{r.get_json()['id']}").get_json()


def test_hybrid_search_when_embeddings_available(client, monkeypatch):
    monkeypatch.setattr(embeddings, "_post", fake_post)
    monkeypatch.setattr(embeddings.time, "sleep", lambda s: None)
    doc = _setup(client, monkeypatch)
    assert doc["status"] == "indexed" and doc["search_mode"] == "hybrid"
    hits = client.get("/api/search", query_string={"q": "revenue from operations", "doc_ids": doc["id"]}).get_json()
    assert hits[0]["page"] == 2 and hits[0]["mode"] == "hybrid"
    norm = math.sqrt(sum(x * x for x in embeddings.embed_query("hello world")))
    assert abs(norm - 1.0) < 1e-9


def test_gemini_failure_falls_back_to_local_vectors(client, monkeypatch):
    def boom(url, payload, retries=4):
        raise embeddings.EmbeddingError("API down")
    monkeypatch.setattr(embeddings, "_post", boom)
    doc = _setup(client, monkeypatch)
    assert doc["status"] == "indexed" and doc["search_mode"] == "hybrid"     # Gemini failed, so the local embedder made the vectors
    hits = client.get("/api/search", query_string={"q": "revenue", "doc_ids": doc["id"]}).get_json()
    assert hits and hits[0]["mode"] == "hybrid"
    from app import db
    assert '"m":"local-hash-512"' in db.one("SELECT embedding FROM chunks WHERE document_id=? LIMIT 1", (doc["id"],))["embedding"]
