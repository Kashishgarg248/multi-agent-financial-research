"""Retrieval store. Chunks live in SQLite; search is BM25 keyword ranking, upgraded to hybrid
(BM25 + semantic embeddings, merged with reciprocal rank fusion) when embeddings are available."""
import json
import logging

from app import db
from app.services import bm25, vector_index

log = logging.getLogger(__name__)
_cache: dict[int, list] = {}


class Chunk:
    __slots__ = ("id", "document_id", "page", "section", "text", "tf", "length", "vec", "model")

    def __init__(self, row):
        self.id, self.document_id, self.page = row["id"], row["document_id"], row["page"]
        self.section, self.text = row["section"], row["text"]
        self.tf, self.length = bm25.term_freqs(row["text"])
        self.vec, self.model = vector_index.unpack(row.get("embedding"))


def add_chunks(document_id: int, chunks: list[dict], vectors: list[list[float]] | None = None, model: str | None = None) -> None:
    """Saves a document's chunks, each with its vector (and the model that made it) when there is one."""
    with db.tx() as c:
        for i, ch in enumerate(chunks):
            c.execute("INSERT INTO chunks(document_id, page, section, text, embedding) VALUES (?,?,?,?,?)",
                      (document_id, ch["page"], ch["section"], ch["text"], vector_index.pack(vectors[i], model or vector_index.LOCAL_MODEL) if vectors else None))
    invalidate(document_id)
    if vectors:
        rows = db.rows("SELECT id, page FROM chunks WHERE document_id=? ORDER BY id", (document_id,))
        vector_index.mirror(document_id, [r["id"] for r in rows], [r["page"] for r in rows], vectors, model or vector_index.LOCAL_MODEL)


def invalidate(document_id: int) -> None:
    _cache.pop(document_id, None)


def _load(document_id: int) -> list[Chunk]:
    if document_id not in _cache:
        _cache[document_id] = [Chunk(r) for r in db.rows(
            "SELECT id, document_id, page, section, text, embedding FROM chunks WHERE document_id=? ORDER BY id",
            (document_id,))]
    return _cache[document_id]


def _cosine(a, b) -> float:
    return sum(x * y for x, y in zip(a, b))      # vectors are unit length


def search(query: str, doc_ids: list[int], top_k: int = 5, use_embeddings: bool = True, expand: bool = True) -> list[dict]:
    chunks = [c for d in doc_ids for c in _load(d)]
    if not chunks or not query.strip():
        return []
    ranked_lists = [[i for i, _ in bm25.rank(query, chunks, expand_terms=expand)][:50]]
    mode = "bm25"
    if use_embeddings and any(c.vec is not None for c in chunks):
        near = vector_index.rank(query, chunks)
        if near:
            ranked_lists.append(near)
            mode = "hybrid"
    fused: dict[int, float] = {}
    for lst in ranked_lists:
        for rank, i in enumerate(lst):
            fused[i] = fused.get(i, 0.0) + 1.0 / (60 + rank)
    best = sorted(fused.items(), key=lambda x: x[1], reverse=True)[:top_k]
    if not best:
        return []
    top = best[0][1]
    info = {d["id"]: d for d in db.rows(
        "SELECT d.id, d.fiscal_year, c.name AS company FROM documents d LEFT JOIN companies c ON c.id=d.company_id "
        f"WHERE d.id IN ({','.join('?' * len(doc_ids))})", tuple(doc_ids))}
    return [{"chunk_id": chunks[i].id, "document_id": chunks[i].document_id, "page": chunks[i].page,
             "section": chunks[i].section, "text": chunks[i].text, "score": round(s / top, 4), "mode": mode,
             "company": info.get(chunks[i].document_id, {}).get("company"),
             "fiscal_year": info.get(chunks[i].document_id, {}).get("fiscal_year")} for i, s in best]


def page_text(document_id: int, page: int) -> str:
    """Rebuilds a page from its overlapping chunks."""
    lines: list[str] = []
    for r in db.rows("SELECT text FROM chunks WHERE document_id=? AND page=? ORDER BY id", (document_id, page)):
        new = r["text"].split("\n")
        k = next((k for k in range(min(len(lines), len(new)), 0, -1) if lines[-k:] == new[:k]), 0)
        lines += new[k:]
    return "\n".join(lines)


def pages(document_id: int) -> dict[int, str]:
    """Every page of a document rebuilt from its overlapping chunks, in one query."""
    out: dict[int, list[str]] = {}
    for r in db.rows("SELECT page, text FROM chunks WHERE document_id=? ORDER BY id", (document_id,)):
        lines = out.setdefault(r["page"], [])
        new = r["text"].split("\n")
        k = next((k for k in range(min(len(lines), len(new)), 0, -1) if lines[-k:] == new[:k]), 0)
        lines += new[k:]
    return {p: "\n".join(l) for p, l in out.items()}
