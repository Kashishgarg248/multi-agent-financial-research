"""Multi-agent orchestration.

  document_agent --(indexed)--> extraction_agent --> red_flag_agent --> finalize
                 \\--(failed)--> END

Every agent run is recorded in the agent_runs table (status, duration, output summary) so the UI can show the pipeline.
If an analysis agent fails, the document stays searchable and the failure is shown instead of hiding it.
The runner in app/graph.py mirrors LangGraph's API; swap the import to use LangGraph where it is installable."""
import json
import logging
import os
import threading
import time
from datetime import datetime, timezone

from app import db
from app.agents import document_agent, extraction_agent, redflag_agent
from app.config import settings
from app.graph import END, StateGraph

log = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _set_analysis(doc_id: int, status: str | None, detail: str | None) -> None:
    db.execute("UPDATE documents SET analysis_status=?, analysis_detail=? WHERE id=?", (status, detail, doc_id))


ANALYSIS_RETRIES = 1        # analysis agents get one more attempt after a failure (the document agent does not: a bad PDF stays bad)
RETRY_DELAY = 0.5           # doubles after every failed attempt
MAX_PIPELINES = max(1, int(os.getenv("MAX_PIPELINES", "2")))      # documents analysed at the same time; the rest wait their turn
_SLOTS = threading.BoundedSemaphore(MAX_PIPELINES)


def run_agent(doc_id: int, name: str, fn, retries: int = 0):
    """Runs one agent (with retries) and records it, including how many attempts it needed. Returns (ok, summary, error)."""
    run_id = db.execute("INSERT INTO agent_runs(document_id, agent, status, started_at) VALUES (?,?,'running',?)", (doc_id, name, _now()))
    t0, summary, error, attempts = time.perf_counter(), None, None, 0
    for attempt in range(retries + 1):
        attempts = attempt + 1
        try:
            summary, error = fn(doc_id), None
            break
        except Exception as e:
            log.exception("%s failed for document %s (attempt %s)", name, doc_id, attempts)
            error = f"{type(e).__name__}: {e}"[:300]
            if attempt < retries:
                time.sleep(RETRY_DELAY * 2 ** attempt)
    status = "failed" if error else "done"
    db.execute("UPDATE agent_runs SET status=?, finished_at=?, duration_s=?, summary_json=?, error=?, attempts=? WHERE id=?",
               (status, _now(), round(time.perf_counter() - t0, 3), json.dumps(summary) if summary is not None else None, error, attempts, run_id))
    return not error, summary, error


def _document_run(doc_id: int) -> dict:
    d = document_agent.ingest(doc_id)
    if d["status"] != "indexed":
        raise RuntimeError(d["error"] or "ingestion failed")
    return {"pages": d["page_count"], "chunks": d["chunk_count"], "search_mode": d["search_mode"]}


def document_node(state: dict) -> dict:
    run_agent(state["doc_id"], "document", _document_run)
    d = document_agent.get_document(state["doc_id"])
    if d["status"] == "indexed":
        _set_analysis(state["doc_id"], "pending", "Waiting for the analysis agents")
    return {"status": d["status"], "error": d["error"], "errors": []}


def route_after_document(state: dict) -> str:
    return "continue" if state["status"] == "indexed" else "stop"


def extraction_node(state: dict) -> dict:
    _set_analysis(state["doc_id"], "running", "Extraction Agent: reading the financial statements")
    ok, _, err = run_agent(state["doc_id"], "extraction", extraction_agent.run, ANALYSIS_RETRIES)
    return {"errors": state["errors"] + ([f"extraction: {err}"] if err else [])}


def red_flag_node(state: dict) -> dict:
    if any(e.startswith("extraction:") for e in state["errors"]):       # its ratio rules read the extracted figures: a silent "no flags" would mislead
        db.execute("INSERT INTO agent_runs(document_id, agent, status, started_at, finished_at, error, attempts) VALUES (?,?,?,?,?,?,0)",
                   (state["doc_id"], "red_flag", "skipped", _now(), _now(), "Skipped because the Extraction Agent failed"))
        return {"errors": state["errors"] + ["red flags: skipped because extraction failed"]}
    _set_analysis(state["doc_id"], "running", "Red Flag Agent: checking ratios and text for risks")
    ok, _, err = run_agent(state["doc_id"], "red_flag", redflag_agent.run, ANALYSIS_RETRIES)
    return {"errors": state["errors"] + ([f"red flags: {err}"] if err else [])}


def benchmark_documents(session_id: int) -> list[int]:
    """Documents the benchmark covers: the session's own analysed documents plus the shared seed documents, newest first, at most six."""
    rows = db.rows("SELECT id FROM documents WHERE status='indexed' AND analysis_status IN ('done','partial') AND (session_id=? OR (is_seed=1 AND session_id IS NULL)) "
                   "ORDER BY id DESC LIMIT 6", (session_id,))
    return sorted(r["id"] for r in rows)


def refresh_benchmark(session_id: int | None) -> bool:
    """Runs the Comparison Agent for a session and stores the result, so the benchmark is ready without anyone asking.
    Does nothing (and never raises) when fewer than two companies are analysed or the comparison cannot be built."""
    if not session_id:
        return False
    ids = benchmark_documents(session_id)
    if len(ids) < 2:
        db.execute("DELETE FROM comparisons WHERE session_id=?", (session_id,))
        return False
    try:
        from app.agents import comparison_agent
        result = comparison_agent.run(ids)
    except Exception:
        log.warning("Automatic benchmark failed for session %s", session_id, exc_info=True)
        return False
    db.execute("INSERT INTO comparisons(session_id, doc_ids_json, result_json, updated_at) VALUES (?,?,?,?) "
               "ON CONFLICT(session_id) DO UPDATE SET doc_ids_json=excluded.doc_ids_json, result_json=excluded.result_json, updated_at=excluded.updated_at",
               (session_id, json.dumps(ids), json.dumps(result), _now()))
    return True


def finalize_node(state: dict) -> dict:
    """done: both agents ran. partial: the figures are there but the Red Flag Agent failed. failed: extraction failed (red flags are skipped
    because they read the extracted figures), so the document is only searchable."""
    errs = state["errors"]
    status = "done" if not errs else "failed" if any(e.startswith("extraction:") for e in errs) else "partial"
    detail = "Analysis complete" if not errs else (("Partly analysed: " if status == "partial" else "") + "; ".join(errs))[:300]
    _set_analysis(state["doc_id"], status, detail)
    if status in ("done", "partial"):                      # the benchmark follows the upload automatically
        row = db.one("SELECT session_id FROM documents WHERE id=?", (state["doc_id"],))
        refresh_benchmark(row["session_id"] if row else None)
    return {}


def build_ingestion_graph():
    g = StateGraph()
    g.add_node("document_agent", document_node)
    g.add_node("extraction_agent", extraction_node)
    g.add_node("red_flag_agent", red_flag_node)
    g.add_node("finalize", finalize_node)
    g.set_entry_point("document_agent")
    g.add_conditional_edges("document_agent", route_after_document, {"continue": "extraction_agent", "stop": END})
    g.add_edge("extraction_agent", "red_flag_agent")
    g.add_edge("red_flag_agent", "finalize")
    g.add_edge("finalize", END)
    return g.compile()


def initial_state(doc_id: int) -> dict:
    return {"doc_id": doc_id, "status": "uploaded", "error": None, "errors": []}


def run_ingestion_pipeline(doc_id: int) -> None:
    try:
        build_ingestion_graph().invoke(initial_state(doc_id))
    except Exception:
        log.exception("Ingestion pipeline crashed for document %s", doc_id)


def run_analysis_only(doc_id: int) -> None:
    """Re-run the analysis agents on an indexed document (after a fix or a rules change)."""
    state = {"doc_id": doc_id, "errors": []}
    state.update(extraction_node(state))
    state.update(red_flag_node(state))
    finalize_node(state)


def _limited(fn, doc_id: int) -> None:
    with _SLOTS:                      # at most MAX_PIPELINES documents are analysed at once; others wait here
        fn(doc_id)


def _start(fn, doc_id: int) -> None:
    if settings.sync_pipeline:
        fn(doc_id)
    else:
        threading.Thread(target=_limited, args=(fn, doc_id), daemon=True).start()


def start_pipeline(doc_id: int) -> None:
    _start(run_ingestion_pipeline, doc_id)


def start_reanalysis(doc_id: int) -> None:
    _set_analysis(doc_id, "pending", "Waiting for the analysis agents")
    _start(run_analysis_only, doc_id)


# ---------------------------------------------------------------- recovery and health
def recover_interrupted() -> dict:
    """Run once at start-up, when nothing can really be running: anything still marked as in progress was cut off by a restart or crash.
    Half-ingested documents are re-ingested (or failed if the file is gone); indexed documents whose analysis never finished are re-analysed;
    agent runs left 'running' are closed as failed. Returns what it did."""
    done = {"reingested": 0, "reanalysed": 0, "failed": 0, "runs_closed": 0}
    done["runs_closed"] = db.one("SELECT COUNT(*) AS n FROM agent_runs WHERE status='running'")["n"]
    db.execute("UPDATE agent_runs SET status='failed', finished_at=?, error='Interrupted by a restart' WHERE status='running'", (_now(),))
    for d in db.rows("SELECT id, file_path FROM documents WHERE status NOT IN ('indexed', 'failed')"):
        if d["file_path"] and os.path.exists(d["file_path"]):
            done["reingested"] += 1
            start_pipeline(d["id"])
        else:
            db.execute("UPDATE documents SET status='failed', error='Interrupted by a restart and the file is no longer available: upload it again' WHERE id=?", (d["id"],))
            done["failed"] += 1
    for d in db.rows("SELECT id FROM documents WHERE status='indexed' AND analysis_status IN ('pending', 'running')"):
        done["reanalysed"] += 1
        start_reanalysis(d["id"])
    if any(done.values()):
        log.info("Recovered interrupted work: %s", done)
    return done


def health() -> dict:
    """Reliability summary from the agent run log: per-agent success rate, retries and timing, plus document states."""
    agents = {}
    for r in db.rows("SELECT agent, COUNT(*) AS runs, SUM(status='done') AS ok, SUM(status='failed') AS failed, SUM(status='skipped') AS skipped, "
                     "SUM(attempts>1) AS retried, AVG(duration_s) AS avg_s, MAX(duration_s) AS max_s FROM agent_runs GROUP BY agent"):
        counted = (r["ok"] or 0) + (r["failed"] or 0)
        last = db.one("SELECT error, finished_at FROM agent_runs WHERE agent=? AND status='failed' ORDER BY id DESC LIMIT 1", (r["agent"],))
        agents[r["agent"]] = {"runs": r["runs"], "succeeded": r["ok"] or 0, "failed": r["failed"] or 0, "skipped": r["skipped"] or 0, "retried": r["retried"] or 0,
                              "success_rate": round((r["ok"] or 0) / counted, 3) if counted else None, "avg_seconds": round(r["avg_s"] or 0, 3),
                              "max_seconds": round(r["max_s"] or 0, 3), "last_error": last["error"] if last else None}
    docs = {r["k"] or "none": r["n"] for r in db.rows("SELECT COALESCE(analysis_status, status) AS k, COUNT(*) AS n FROM documents GROUP BY k")}
    return {"agents": agents, "documents": docs, "max_parallel_pipelines": MAX_PIPELINES}
