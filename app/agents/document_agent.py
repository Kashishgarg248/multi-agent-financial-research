"""Document Agent: validate -> parse -> chunk -> embed -> index (BM25 + vector index).
Progress, a human-readable detail line and per-stage timings are written to the documents table so the
React UI can show a live loading card and the evaluation report can measure the agent."""
import json
import logging
import os
import time
from datetime import datetime, timezone

from app import db
from app.config import settings
from app.services import chunker, pdf_parser, store, vector_index

log = logging.getLogger(__name__)

DOC_SQL = (
    "SELECT d.*, c.name AS company, "
    "CAST(ROUND((julianday(COALESCE(d.finished_at, 'now')) - julianday(d.started_at)) * 86400) AS INTEGER) AS elapsed_s, "
    "(SELECT COUNT(*) FROM metrics m WHERE m.document_id=d.id AND m.period='current') AS metric_count, "
    "(SELECT COUNT(*) FROM red_flags f WHERE f.document_id=d.id) AS flag_count, "
    "(SELECT COUNT(*) FROM red_flags f WHERE f.document_id=d.id AND f.severity='high') AS flag_high "
    "FROM documents d LEFT JOIN companies c ON c.id=d.company_id")


def get_document(doc_id: int) -> dict | None:
    return db.one(DOC_SQL + " WHERE d.id=?", (doc_id,))


def list_for_session(session_id: int) -> list[dict]:
    return db.rows(DOC_SQL + " WHERE d.session_id=? OR d.is_seed=1 ORDER BY d.is_seed DESC, d.id", (session_id,))


def create_record(*, file_path: str, filename: str, session_id: int | None, company: str | None,
                  fiscal_year: str | None, is_seed: bool = False) -> dict:
    company_id = None
    if company:
        row = db.one("SELECT id FROM companies WHERE name=?", (company,))
        company_id = row["id"] if row else db.execute("INSERT INTO companies(name) VALUES (?)", (company,))
    doc_id = db.execute(
        "INSERT INTO documents(session_id, company_id, filename, file_path, fiscal_year, is_seed, detail) "
        "VALUES (?,?,?,?,?,?, 'Waiting to start')",
        (session_id, company_id, filename, file_path, fiscal_year or None, 1 if is_seed else 0))
    return get_document(doc_id)


def _set(doc_id: int, **fields) -> None:
    cols = ", ".join(f"{k}=?" for k in fields)
    db.execute(f"UPDATE documents SET {cols} WHERE id=?", (*fields.values(), doc_id))


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def ingest(doc_id: int) -> dict:
    doc = get_document(doc_id)
    timings: dict[str, float] = {}
    t_start = time.perf_counter()

    def stage(name: str, since: float) -> float:
        timings[name] = round(time.perf_counter() - since, 3)
        return time.perf_counter()

    try:
        _set(doc_id, status="validating", progress=2, error=None, detail="Checking that the file is a readable PDF",
             started_at=_now(), finished_at=None, timings_json=None)
        t = time.perf_counter()
        reader = pdf_parser.open_pdf(doc["file_path"], settings.max_upload_mb)
        n_pages = len(reader.pages)
        _set(doc_id, page_count=n_pages)
        t = stage("validate", t)

        _set(doc_id, status="parsing", progress=5, detail=f"Reading page 0 of {n_pages}")
        last = {"p": -1}

        def on_page(i, n):
            pct = 5 + int(75 * i / n)
            if pct != last["p"] or i == n:
                last["p"] = pct
                _set(doc_id, progress=pct, detail=f"Reading page {i} of {n}")

        pages = pdf_parser.extract_pages(reader, on_page)
        t = stage("parse", t)
        word_count = sum(len(p["text"].split()) for p in pages)
        table_lines = sum(1 for p in pages for line in p["text"].splitlines() if " | " in line)

        _set(doc_id, status="chunking", progress=82, detail="Splitting pages into searchable chunks")
        chunks = chunker.chunk_pages(pages, settings.chunk_words, settings.chunk_overlap)
        t = stage("chunk", t)

        vectors, model, mode = None, None, "bm25"
        _set(doc_id, status="embedding", progress=85, detail="Creating embeddings for the vector index")
        try:
            vectors, model = vector_index.embed_documents(
                [c["text"] for c in chunks], lambda i, n: _set(doc_id, progress=85 + int(12 * i / n), detail=f"Embedding chunk {i} of {n}"))
            mode = "hybrid"
        except Exception:
            log.warning("Embeddings failed for document %s; falling back to keyword search", doc_id, exc_info=True)
            vectors = None
        t = stage("embed", t)

        _set(doc_id, status="indexing", progress=98, detail="Saving to the search index")
        store.add_chunks(doc_id, chunks, vectors, model)
        stage("index", t)
        timings["total"] = round(time.perf_counter() - t_start, 3)
        _set(doc_id, status="indexed", progress=100, detail="Ready to search", chunk_count=len(chunks),
             search_mode=mode, word_count=word_count, table_lines=table_lines,
             empty_pages=max(n_pages - len(pages), 0), timings_json=json.dumps(timings), finished_at=_now())
    except Exception as e:
        log.exception("Ingestion failed for document %s", doc_id)
        timings["total"] = round(time.perf_counter() - t_start, 3)
        _set(doc_id, status="failed", error=str(e)[:500], detail=None, timings_json=json.dumps(timings),
             finished_at=_now())
    return get_document(doc_id)


def delete(doc_id: int) -> None:
    doc = get_document(doc_id)
    if not doc:
        return
    for table in ("chunks", "metrics", "ratios", "red_flags", "agent_runs", "trends"):
        db.execute(f"DELETE FROM {table} WHERE document_id=?", (doc_id,))
    vector_index.forget(doc_id)
    db.execute("DELETE FROM documents WHERE id=?", (doc_id,))
    store.invalidate(doc_id)
    if not doc["is_seed"] and doc["file_path"] and os.path.exists(doc["file_path"]):
        os.remove(doc["file_path"])
