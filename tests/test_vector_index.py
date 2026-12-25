"""Embedding generation and the vector index: local embedder, model bookkeeping, exact search, persistence, optional Chroma backend."""
import importlib.util
import io
import math

import pytest

from app import db
from app.config import settings
from app.services import store, vector_index as vi
from tests import reports


def upload(client, company="Alpha", pdf=None):
    sid = client.application.config.setdefault("_sid", client.post("/api/sessions", json={"name": "v"}).get_json()["id"])
    r = client.post(f"/api/sessions/{sid}/documents", content_type="multipart/form-data",
                    data={"file": (io.BytesIO(pdf or reports.alpha_pdf()), "r.pdf"), "company": company, "fiscal_year": "FY2025"})
    assert r.status_code == 202
    return r.get_json()["id"]


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


# ---------------------------------------------------------------- the local embedder
def test_local_embedding_is_deterministic_normalised_and_fixed_size():
    a, b = vi.local_embed("Total borrowings rose during the year"), vi.local_embed("Total borrowings rose during the year")
    assert a == b and len(a) == vi.DIM
    assert math.isclose(math.sqrt(sum(x * x for x in a)), 1.0, abs_tol=1e-3)


def test_related_wording_scores_higher_than_unrelated():
    base = vi.local_embed("The company repaid term loans and reduced total borrowings")
    close = vi.local_embed("borrowing was reduced and the loan was repaid")
    far = vi.local_embed("Employee attrition improved and campus hiring continued")
    assert dot(base, close) > dot(base, far) + 0.05


def test_queries_use_the_finance_thesaurus_but_documents_do_not():
    text = "Total borrowings and loans from banks"
    assert dot(vi.local_embed("how much debt", as_query=True), vi.local_embed(text)) > dot(vi.local_embed("how much debt"), vi.local_embed(text))


def test_pack_unpack_and_older_plain_lists():
    raw = vi.pack([0.1, 0.2], "local-hash-512")
    assert vi.unpack(raw) == ([0.1, 0.2], "local-hash-512")
    assert vi.unpack("[0.5, 0.5]") == ([0.5, 0.5], settings.embed_model)          # vectors written before the model was recorded were Gemini's
    assert vi.unpack(None) == (None, None)


# ---------------------------------------------------------------- the index
def test_every_document_is_indexed_with_vectors_without_any_api_key(client):
    d = upload(client)
    rows = db.rows("SELECT embedding FROM chunks WHERE document_id=?", (d,))
    assert rows and all(vi.unpack(r["embedding"])[1] == "local-hash-512" for r in rows)
    assert client.get(f"/api/documents/{d}").get_json()["search_mode"] == "hybrid"
    hits = store.search("how much revenue", [d])
    assert hits and hits[0]["mode"] == "hybrid"


def test_vectors_survive_a_cache_reset(client):
    d = upload(client)
    store.invalidate(d)
    assert store.search("net profit", [d])[0]["mode"] == "hybrid"


def test_exact_search_matches_the_pure_python_fallback(client, monkeypatch):
    d = upload(client)
    chunks = store._load(d)
    q = "interest coverage and finance costs"
    with_np = vi.rank(q, chunks)
    monkeypatch.setattr(vi, "np", None)
    vi._matrix_cache.clear()
    assert vi.rank(q, chunks) == with_np


def test_chunks_from_different_models_are_searched_with_their_own_model(client, monkeypatch):
    d = upload(client)
    chunks = store._load(d)
    half = len(chunks) // 2 or 1
    for c in chunks[:half]:
        c.model = "other-model"
    seen = []
    real = vi.embed_query
    monkeypatch.setattr(vi, "embed_query", lambda q, m: (seen.append(m), real(q, vi.LOCAL_MODEL))[1])
    vi.rank("revenue", chunks)
    assert set(seen) == {"other-model", "local-hash-512"}


def test_hybrid_never_loses_a_result_that_keyword_search_finds(client):
    d = upload(client)
    for q in ("revenue from operations", "borrowings", "profit before tax"):
        assert {h["chunk_id"] for h in store.search(q, [d], 3, use_embeddings=False)} & {h["chunk_id"] for h in store.search(q, [d], 5)}


def test_matrix_cache_is_never_shared_between_different_chunk_sets():
    """Regression: the cache used to be keyed by list positions, so two searches over different documents with the same number of
    chunks could reuse each other's vectors."""
    from collections import namedtuple
    C = namedtuple("C", "id page tf length text vec model")
    mk = lambda i, text: C(i, 1, None, 1, text, vi.local_embed(text), vi.LOCAL_MODEL)
    set_a = [mk(1, "total borrowings and term loans"), mk(2, "employee attrition and hiring")]
    set_b = [mk(3, "employee attrition and hiring"), mk(4, "total borrowings and term loans")]
    vi._matrix_cache.clear()
    assert vi.rank("borrowings", set_a) == [0, 1] and vi.rank("borrowings", set_b) == [1, 0]
    assert vi.rank("borrowings", set_a) == [0, 1]                                  # and the cached copy is still right


# ---------------------------------------------------------------- optional ChromaDB backend
needs_chroma = pytest.mark.skipif(importlib.util.find_spec("chromadb") is None, reason="chromadb is not installed (optional backend)")


@pytest.fixture
def chroma(tmp_path, monkeypatch):
    pytest.importorskip("chromadb")
    monkeypatch.setattr(settings, "vector_backend", "chroma")
    monkeypatch.setattr(settings, "chroma_path", str(tmp_path / "chroma"))
    import app.services.vector_index as mod
    mod._chroma = None
    yield mod
    mod._chroma = None


@needs_chroma
def test_chroma_backend_mirrors_searches_and_forgets(client, chroma):
    d = upload(client)
    n = db.one("SELECT COUNT(*) AS n FROM chunks WHERE document_id=?", (d,))["n"]
    col = chroma._collection(chroma.LOCAL_MODEL)
    assert chroma.backend() == "chroma" and col.count() == n
    hits = store.search("revenue from operations", [d])
    assert hits and hits[0]["mode"] == "hybrid"
    other = upload(client, "Beta", reports.beta_pdf())
    assert {h["document_id"] for h in store.search("revenue", [d])} == {d}                 # the document filter is respected
    assert client.delete(f"/api/documents/{d}").status_code == 200
    assert chroma._collection(chroma.LOCAL_MODEL).count() < n + db.one("SELECT COUNT(*) AS n FROM chunks WHERE document_id=?", (other,))["n"]
    assert chroma._collection(chroma.LOCAL_MODEL).get(where={"document_id": d})["ids"] == []


def test_unavailable_chroma_falls_back_to_the_builtin_index(client, monkeypatch):
    monkeypatch.setattr(settings, "vector_backend", "chroma")
    import sys
    monkeypatch.setitem(sys.modules, "chromadb", None)
    d = upload(client)
    assert vi.backend() == "sqlite" and store.search("revenue", [d])[0]["mode"] == "hybrid"
