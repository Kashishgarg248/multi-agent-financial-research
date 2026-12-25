"""Embedding generation and the vector index.

Embeddings
  * With GEMINI_API_KEY set, chunks are embedded by the Gemini embedding model (neural, semantic).
  * Otherwise, and whenever Gemini fails, a deterministic LOCAL embedder is used so indexing always works offline: words, word pairs and
    character trigrams are hashed into a fixed-size signed vector and normalised. It is lexical-semantic, not neural: it matches word
    families and phrases ("borrowing" and "borrowings") and, for queries, the finance thesaurus (bm25.expand). It does not understand meaning
    the way a neural model does, and the docs say so.
  Every stored vector records which model made it, and a query is always embedded with the model of the chunks it is compared against.

Vector index
  * Default: vectors are stored with their chunk in SQLite and searched by exact cosine similarity over a numpy matrix (cached per document set).
  * Optional: VECTOR_BACKEND=chroma mirrors vectors into a persistent ChromaDB collection (pip install chromadb) and searches there.
The index returns a ranked list that store.search fuses with BM25 by reciprocal rank fusion."""
import json
import logging
import math
import os
import zlib
from collections import Counter

from app.config import settings
from app.services import bm25, embeddings

log = logging.getLogger(__name__)
DIM = 512
LOCAL_MODEL = f"local-hash-{DIM}"
try:
    import numpy as np
except ImportError:                                            # pragma: no cover
    np = None


# ---------------------------------------------------------------- local embedder
def local_embed(text: str, as_query: bool = False) -> list[float]:
    toks = bm25.tokenize(text)
    feats: Counter = Counter()
    for t in toks:
        feats[t] += 1.0
        if len(t) >= 5:
            feats.update({f"#{t[i:i + 3]}": 0.15 for i in range(len(t) - 2)})
    for a, b in zip(toks, toks[1:]):
        feats[f"{a} {b}"] += 0.6
    if as_query:
        for t in bm25.expand(text):
            feats[t] += 0.5
    vec = [0.0] * DIM
    for f, w in feats.items():
        b = f.encode()
        sign = 1.0 if zlib.crc32(b + b"#") & 1 else -1.0
        vec[zlib.crc32(b) % DIM] += sign * (1 + math.log(w) if w >= 1 else w)
    norm = math.sqrt(sum(x * x for x in vec)) or 1.0
    return [round(x / norm, 5) for x in vec]


# ---------------------------------------------------------------- model choice
def model_name() -> str:
    return settings.embed_model if embeddings.enabled() else LOCAL_MODEL


def embed_documents(texts: list[str], progress=None) -> tuple[list[list[float]], str]:
    """-> (vectors, model used). Gemini when configured; any Gemini failure falls back to the local embedder for the whole document."""
    if embeddings.enabled():
        try:
            return embeddings.embed_documents(texts, progress), settings.embed_model
        except Exception:
            log.warning("Gemini embeddings failed; using the local embedder", exc_info=True)
    out = []
    for i, t in enumerate(texts):
        out.append(local_embed(t))
        if progress and i % 25 == 0:
            progress(i + 1, len(texts))
    return out, LOCAL_MODEL


def embed_query(query: str, model: str) -> list[float]:
    if model == LOCAL_MODEL:
        return local_embed(query, as_query=True)
    return embeddings.embed_query(query)


def pack(vec: list[float], model: str) -> str:
    return json.dumps({"m": model, "v": vec}, separators=(",", ":"))


def unpack(raw: str | None) -> tuple[list[float] | None, str | None]:
    """Reads both the current format and older plain lists (which were always Gemini vectors)."""
    if not raw:
        return None, None
    data = json.loads(raw)
    return (data["v"], data["m"]) if isinstance(data, dict) else (data, settings.embed_model)


# ---------------------------------------------------------------- searching
_matrix_cache: dict[tuple, "np.ndarray"] = {}


def _cosine_rank(qvec: list[float], idx_vecs: list[tuple[int, list[float]]], k: int, ids: tuple | None = None) -> list[int]:
    if not idx_vecs:
        return []
    if np is not None:
        key = (ids, len(idx_vecs[0][1])) if ids is not None else None      # keyed by the real chunk ids, never by list positions
        mat = _matrix_cache.get(key) if key is not None else None
        if mat is None:
            mat = np.asarray([v for _, v in idx_vecs], dtype=np.float32)
            if key is not None:
                if len(_matrix_cache) > 32:
                    _matrix_cache.clear()
                _matrix_cache[key] = mat
        sims = mat @ np.asarray(qvec, dtype=np.float32)
        order = np.argsort(-sims)[:k]
        return [idx_vecs[int(j)][0] for j in order if sims[int(j)] > 0]
    sims = sorted(((i, sum(a * b for a, b in zip(qvec, v))) for i, v in idx_vecs), key=lambda x: x[1], reverse=True)
    return [i for i, s in sims[:k] if s > 0]


def rank(query: str, chunks: list, k: int = 50) -> list[int]:
    """Indices into `chunks` of the nearest chunks to the query, best first. Chunks made by different models are searched separately and merged."""
    by_model: dict[str, list[tuple[int, list[float]]]] = {}
    for i, c in enumerate(chunks):
        if c.vec is not None:
            by_model.setdefault(c.model or settings.embed_model, []).append((i, c.vec))
    lists = []
    for model, items in by_model.items():
        try:
            q = embed_query(query, model)
        except Exception:
            log.warning("Could not embed the query with %s", model, exc_info=True)
            continue
        got = _chroma_rank(q, [chunks[i] for i, _ in items], model, k) if backend() == "chroma" else None
        if got is None:
            ids = tuple(getattr(chunks[i], "id", None) for i, _ in items)
            got = _cosine_rank(q, items, k, ids if None not in ids else None)
        else:                                                   # chroma returned chunk ids: map back to positions
            pos = {chunks[i].id: i for i, _ in items}
            got = [pos[cid] for cid in got if cid in pos]
        lists.append(got)
    if len(lists) <= 1:
        return lists[0] if lists else []
    fused: dict[int, float] = {}
    for lst in lists:
        for r, i in enumerate(lst):
            fused[i] = fused.get(i, 0.0) + 1.0 / (60 + r)
    return [i for i, _ in sorted(fused.items(), key=lambda x: -x[1])][:k]


# ---------------------------------------------------------------- optional ChromaDB backend
_chroma = None


def backend() -> str:
    want = getattr(settings, "vector_backend", "sqlite")
    if want == "chroma":
        try:
            import chromadb  # noqa: F401
            return "chroma"
        except ImportError:
            log.warning("VECTOR_BACKEND=chroma but chromadb is not installed; using the built-in index")
    return "sqlite"


def _collection(model: str):
    global _chroma
    import chromadb
    if _chroma is None or _chroma[0] != settings.chroma_path:
        os.makedirs(settings.chroma_path, exist_ok=True)
        _chroma = (settings.chroma_path, chromadb.PersistentClient(path=settings.chroma_path))
    safe = "chunks_" + "".join(ch if ch.isalnum() else "_" for ch in model)[:40]
    return _chroma[1].get_or_create_collection(safe, metadata={"hnsw:space": "cosine"}, embedding_function=None)


def mirror(document_id: int, chunk_ids: list[int], pages: list[int], vectors: list[list[float]], model: str) -> None:
    """Copies a document's vectors into Chroma (only when that backend is selected)."""
    if backend() != "chroma" or not vectors:
        return
    col = _collection(model)
    for s in range(0, len(chunk_ids), 500):
        col.upsert(ids=[str(c) for c in chunk_ids[s:s + 500]], embeddings=vectors[s:s + 500],
                   metadatas=[{"document_id": document_id, "page": p} for p in pages[s:s + 500]])


def forget(document_id: int) -> None:
    _matrix_cache.clear()
    if backend() != "chroma":
        return
    try:
        for model in {LOCAL_MODEL, settings.embed_model}:
            _collection(model).delete(where={"document_id": document_id})
    except Exception:
        log.warning("Could not remove document %s from Chroma", document_id, exc_info=True)


def _chroma_rank(qvec: list[float], chunks: list, model: str, k: int) -> list[int] | None:
    try:
        col = _collection(model)
        ids = sorted({c.document_id for c in chunks})
        res = col.query(query_embeddings=[qvec], n_results=min(k, max(len(chunks), 1)), where={"document_id": {"$in": ids}})
        return [int(x) for x in res["ids"][0]]
    except Exception:
        log.warning("Chroma query failed; using the built-in index", exc_info=True)
        return None
