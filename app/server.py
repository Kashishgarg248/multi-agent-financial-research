"""Flask API + static hosting of the React build. Everything is served from one address."""
import json
import os
import uuid

from flask import Flask, jsonify, request, send_from_directory
from werkzeug.exceptions import HTTPException

from app import db
from app.agents import comparison_agent, document_agent, report_agent, research_agent
from app.services import e2e, report_pdf
from app.config import settings
from app.seed import load_on_start as load_seeds_on_start
from app.orchestrator import health as agent_health, recover_interrupted, refresh_benchmark, start_pipeline, start_reanalysis
from app.services import statements
from app.services import audit, evaluation, helpbot, llm, store


def _public(d: dict) -> dict:
    return {"id": d["id"], "filename": d["filename"], "company": d.get("company"), "fiscal_year": d["fiscal_year"],
            "status": d["status"], "error": d["error"], "progress": d["progress"], "pages": d["page_count"],
            "chunks": d["chunk_count"], "is_seed": bool(d["is_seed"]), "search_mode": d["search_mode"],
            "detail": d.get("detail"), "elapsed_s": d.get("elapsed_s") or 0,
            "timings": json.loads(d["timings_json"]) if d.get("timings_json") else {},
            "words": d.get("word_count", 0), "table_rows": d.get("table_lines", 0), "empty_pages": d.get("empty_pages", 0),
            "analysis_status": d.get("analysis_status"), "analysis_detail": d.get("analysis_detail"),
            "metric_count": d.get("metric_count", 0), "flag_count": d.get("flag_count", 0), "flag_high": d.get("flag_high", 0)}


def create_app() -> Flask:
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = settings.max_upload_mb * 1024 * 1024
    db.init_db()
    os.makedirs(settings.upload_dir, exist_ok=True)
    if settings.recover_on_start:
        recover_interrupted()
    load_seeds_on_start()

    @app.errorhandler(HTTPException)
    def http_error(e):
        msg = f"File is larger than {settings.max_upload_mb} MB" if e.code == 413 else e.description
        return jsonify(error=msg), e.code

    def fail(msg, code=400):
        return jsonify(error=msg), code

    # ---------------- health ----------------
    @app.get("/api/health")
    def health():
        from app.services import vector_index
        return jsonify(ok=True, semantic_search=True, embedding_model=vector_index.model_name(), vector_backend=vector_index.backend(), assistant_mode="ai" if llm.enabled() else "offline")

    # ---------------- sessions ----------------
    @app.post("/api/sessions")
    def create_session():
        name = ((request.get_json(silent=True) or {}).get("name") or "").strip()
        if not name:
            return fail("Session name is required")
        sid = db.execute("INSERT INTO sessions(name) VALUES (?)", (name,))
        return jsonify(db.one("SELECT * FROM sessions WHERE id=?", (sid,))), 201

    @app.get("/api/sessions")
    def list_sessions():
        return jsonify(db.rows(
            "SELECT s.id, s.name, s.created_at, (SELECT COUNT(*) FROM documents d WHERE d.session_id=s.id) AS documents "
            "FROM sessions s ORDER BY s.id DESC"))

    @app.patch("/api/sessions/<int:sid>")
    def rename_session(sid):
        name = ((request.get_json(silent=True) or {}).get("name") or "").strip()
        if not db.one("SELECT id FROM sessions WHERE id=?", (sid,)):
            return fail("Session not found", 404)
        if not name:
            return fail("Session name is required")
        db.execute("UPDATE sessions SET name=? WHERE id=?", (name, sid))
        return jsonify(id=sid, name=name)

    @app.delete("/api/sessions/<int:sid>")
    def delete_session(sid):
        if not db.one("SELECT id FROM sessions WHERE id=?", (sid,)):
            return fail("Session not found", 404)
        removed = 0
        for d in db.rows("SELECT id FROM documents WHERE session_id=?", (sid,)):
            document_agent.delete(d["id"])                    # chunks, figures, flags, vectors and the uploaded file
            removed += 1
        for table in ("research_messages", "reports", "comparisons"):
            db.execute(f"DELETE FROM {table} WHERE session_id=?", (sid,))
        db.execute("DELETE FROM sessions WHERE id=?", (sid,))
        return jsonify(deleted=sid, documents_removed=removed)

    # ---------------- documents ----------------
    @app.post("/api/sessions/<int:sid>/documents")
    def upload(sid):
        if not db.one("SELECT id FROM sessions WHERE id=?", (sid,)):
            return fail("Session not found", 404)
        f = request.files.get("file")
        if not f or not f.filename:
            return fail("Choose a PDF file")
        if not f.filename.lower().endswith(".pdf"):
            return fail("Only PDF files are supported")
        path = os.path.join(settings.upload_dir, f"{uuid.uuid4().hex}.pdf")
        f.save(path)
        doc = document_agent.create_record(
            file_path=path, filename=f.filename, session_id=sid,
            company=(request.form.get("company") or "").strip() or None,
            fiscal_year=(request.form.get("fiscal_year") or "").strip() or None)
        start_pipeline(doc["id"])
        return jsonify(_public(document_agent.get_document(doc["id"]))), 202

    @app.get("/api/sessions/<int:sid>/documents")
    def list_documents(sid):
        return jsonify([_public(r) for r in document_agent.list_for_session(sid)])

    @app.get("/api/documents/<int:doc_id>")
    def get_document(doc_id):
        d = document_agent.get_document(doc_id)
        return jsonify(_public(d)) if d else fail("Document not found", 404)

    @app.delete("/api/documents/<int:doc_id>")
    def delete_document(doc_id):
        d = document_agent.get_document(doc_id)
        if not d:
            return fail("Document not found", 404)
        if d["is_seed"]:
            return fail("Seed documents cannot be deleted")
        document_agent.delete(doc_id)
        return jsonify(deleted=doc_id)

    @app.get("/api/documents/<int:doc_id>/pages/<int:page>")
    def get_page(doc_id, page):
        d = document_agent.get_document(doc_id)
        if not d:
            return fail("Document not found", 404)
        text = store.page_text(doc_id, page)
        if not text:
            return fail("No text stored for that page", 404)
        return jsonify(document_id=doc_id, page=page, company=d["company"], fiscal_year=d["fiscal_year"], text=text)

    # ---------------- analysis (Extraction + Red Flag agents) ----------------
    @app.get("/api/documents/<int:doc_id>/analysis")
    def analysis(doc_id):
        d = document_agent.get_document(doc_id)
        if not d:
            return fail("Document not found", 404)
        metrics = db.rows("SELECT metric, period, value, unit, page, quote, confidence, basis, warning FROM metrics WHERE document_id=? ORDER BY id", (doc_id,))
        for m in metrics:
            m["label"] = statements.LABELS.get(m["metric"], m["metric"])
        ratios = db.rows("SELECT name, period, value, formula, inputs_json FROM ratios WHERE document_id=? ORDER BY id", (doc_id,))
        for r in ratios:
            r["inputs"] = json.loads(r.pop("inputs_json") or "[]")
        sev = {"high": 0, "medium": 1, "low": 2}
        flags = sorted(db.rows("SELECT category, severity, description, page, quote, detected_by FROM red_flags WHERE document_id=?", (doc_id,)),
                       key=lambda f: sev.get(f["severity"], 3))
        trend_rows = db.rows("SELECT metric, label, ord, value, unit, page, quote, kind FROM trends WHERE document_id=? ORDER BY metric, ord", (doc_id,))
        trends: dict = {}
        for t in trend_rows:
            s = trends.setdefault(t["metric"], {"metric": t["metric"], "label": statements.LABELS.get(t["metric"], "Net margin"), "unit": t["unit"], "page": t["page"],
                                                "quote": t["quote"], "kind": t["kind"], "points": []})
            s["points"].append({"label": t["label"], "value": t["value"]})
        runs = db.rows("SELECT agent, status, started_at, finished_at, duration_s, summary_json, error, attempts FROM agent_runs WHERE document_id=? ORDER BY id", (doc_id,))
        latest = {}
        for r in runs:                                   # keep the most recent run of each agent
            r["summary"] = json.loads(r.pop("summary_json") or "null")
            latest[r["agent"]] = r
        return jsonify(document=_public(d), metrics=metrics, ratios=ratios, red_flags=flags, trends=list(trends.values()),
                       faithfulness=audit.faithfulness(doc_id) if d["analysis_status"] in ("done", "partial", "failed") else None,
                       runs=[latest[a] for a in ("document", "extraction", "red_flag") if a in latest])

    @app.post("/api/e2e/validate")
    def e2e_validate():
        body = request.get_json(silent=True) or {}
        return jsonify(e2e.validate(_ids(body), str(body.get("truth_text") or "")))

    @app.get("/api/agents/health")
    def agents_health():
        return jsonify(agent_health())

    @app.post("/api/documents/<int:doc_id>/reanalyze")
    def reanalyze(doc_id):
        d = document_agent.get_document(doc_id)
        if not d:
            return fail("Document not found", 404)
        if d["status"] != "indexed":
            return fail("The document must be indexed first")
        start_reanalysis(doc_id)
        return jsonify(_public(document_agent.get_document(doc_id))), 202

    @app.get("/api/evaluation/truth-template")
    def truth_template():
        try:
            ids = [int(x) for x in (request.args.get("doc_ids") or "").split(",") if x.strip()]
        except ValueError:
            return fail("doc_ids must be numbers")
        if not ids:
            return fail("Choose at least one document")
        return jsonify(text=evaluation.truth_template(ids))

    # ---------------- search ----------------
    @app.get("/api/search")
    def search():
        q = (request.args.get("q") or "").strip()
        try:
            ids = [int(x) for x in (request.args.get("doc_ids") or "").split(",") if x.strip()]
            top_k = max(1, min(int(request.args.get("top_k", 5)), 20))
        except ValueError:
            return fail("doc_ids and top_k must be numbers")
        if not q:
            return fail("Enter a search query")
        if not ids:
            return fail("Choose at least one document")
        return jsonify(store.search(q, ids, top_k))

    # ---------------- help chatbot ----------------
    @app.post("/api/help/chat")
    def help_chat():
        body = request.get_json(silent=True) or {}
        sid = body.get("session_id")
        ids = [i for i in (body.get("doc_ids") or []) if isinstance(i, int)]
        hist = [{"role": h.get("role"), "text": str(h.get("text", ""))[:600]} for h in (body.get("history") or []) if isinstance(h, dict)]
        return jsonify(helpbot.reply(body.get("message", ""), sid if isinstance(sid, int) else None, body.get("tab"), hist, ids or None))

    # ---------------- research chat (Research Agent), comparison (Comparison Agent), reports (Report Agent) ----------------
    def _ids(body) -> list[int]:
        return [i for i in (body.get("doc_ids") or []) if isinstance(i, int) and not isinstance(i, bool)]

    @app.post("/api/research/ask")
    def research_ask():
        body = request.get_json(silent=True) or {}
        sid = body.get("session_id")
        message = str(body.get("message") or "").strip()
        if not message:
            return fail("Type a question")
        if not isinstance(sid, int) or not db.one("SELECT id FROM sessions WHERE id=?", (sid,)):
            return fail("Open a session first", 404)
        history = [{"role": m["role"], "text": m["text"]} for m in db.rows(
            "SELECT role, text FROM research_messages WHERE session_id=? ORDER BY id DESC LIMIT 6", (sid,))][::-1]
        try:
            result = research_agent.run(message, _ids(body), history)
        except ValueError as e:
            return fail(str(e))
        db.execute("INSERT INTO research_messages(session_id, role, text) VALUES (?,?,?)", (sid, "user", message[:1500]))
        mid = db.execute("INSERT INTO research_messages(session_id, role, text, payload_json) VALUES (?,?,?,?)",
                         (sid, "assistant", result["answer"], json.dumps(result)))
        return jsonify({**result, "message_id": mid})

    @app.get("/api/sessions/<int:sid>/research")
    def research_history(sid):
        out = []
        for m in db.rows("SELECT id, role, text, payload_json, created_at FROM research_messages WHERE session_id=? ORDER BY id", (sid,)):
            item = {"id": m["id"], "role": m["role"], "text": m["text"]}
            if m["payload_json"]:
                item["result"] = json.loads(m["payload_json"])
            out.append(item)
        return jsonify(out)

    @app.delete("/api/sessions/<int:sid>/research")
    def research_clear(sid):
        db.execute("DELETE FROM research_messages WHERE session_id=?", (sid,))
        return jsonify(cleared=True)

    @app.get("/api/sessions/<int:sid>/benchmark")
    def session_benchmark(sid):
        """The automatic benchmark of a session's companies (plus the shared seed companies); built now if it is not stored yet."""
        if not db.one("SELECT id FROM sessions WHERE id=?", (sid,)):
            return fail("Session not found", 404)
        row = db.one("SELECT doc_ids_json, result_json, updated_at FROM comparisons WHERE session_id=?", (sid,))
        if not row and refresh_benchmark(sid):
            row = db.one("SELECT doc_ids_json, result_json, updated_at FROM comparisons WHERE session_id=?", (sid,))
        if not row:
            return jsonify(available=False, reason="A benchmark needs at least two analysed companies in this session (seed companies count).")
        return jsonify(available=True, doc_ids=json.loads(row["doc_ids_json"]), updated_at=row["updated_at"], result=json.loads(row["result_json"]))

    @app.post("/api/compare")
    def compare():
        body = request.get_json(silent=True) or {}
        try:
            return jsonify(comparison_agent.run(_ids(body), body.get("focus") if isinstance(body.get("focus"), list) else None))
        except ValueError as e:
            return fail(str(e))

    @app.post("/api/sessions/<int:sid>/reports")
    def create_report(sid):
        body = request.get_json(silent=True) or {}
        if not db.one("SELECT id FROM sessions WHERE id=?", (sid,)):
            return fail("Session not found", 404)
        try:
            rep = report_agent.build(_ids(body), body.get("title"), bool(body.get("ai_polish")))
        except ValueError as e:
            return fail(str(e))
        rid = report_agent.save(sid, rep)
        return jsonify(report_agent.load(rid)), 201

    @app.get("/api/sessions/<int:sid>/reports")
    def list_reports(sid):
        return jsonify([{"id": r["id"], "title": r["title"], "doc_ids": json.loads(r["doc_ids_json"]), "created_at": r["created_at"]}
                        for r in report_agent.list_for_session(sid)])

    @app.get("/api/reports/<int:rid>")
    def get_report(rid):
        rep = report_agent.load(rid)
        return jsonify(rep) if rep else fail("Report not found", 404)

    @app.get("/api/reports/<int:rid>/download")
    def download_report(rid):
        rep = report_agent.load(rid)
        if not rep:
            return fail("Report not found", 404)
        fmt = request.args.get("format", "html")
        name = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in rep["title"])[:60] or "report"
        if fmt == "md":
            return report_agent.render_markdown(rep), 200, {"Content-Type": "text/markdown; charset=utf-8", "Content-Disposition": f'attachment; filename="{name}.md"'}
        if fmt == "html":
            return report_agent.render_html(rep), 200, {"Content-Type": "text/html; charset=utf-8", "Content-Disposition": f'attachment; filename="{name}.html"'}
        if fmt == "pdf":
            try:
                data = report_pdf.render_pdf(rep)
            except report_pdf.PdfUnavailable as e:
                return fail(str(e), 501)
            return data, 200, {"Content-Type": "application/pdf", "Content-Disposition": f'attachment; filename="{name}.pdf"'}
        return fail("format must be pdf, html or md")

    @app.delete("/api/reports/<int:rid>")
    def delete_report(rid):
        db.execute("DELETE FROM reports WHERE id=?", (rid,))
        return jsonify(deleted=rid)

    # ---------------- agent performance evaluation ----------------
    def _evaluate():
        body = request.get_json(silent=True) or {}
        ids = [i for i in body.get("doc_ids", []) if isinstance(i, int)]
        if not ids:
            raise ValueError("Choose at least one document")
        return evaluation.run(ids, body.get("queries_per_doc", 25), body.get("custom_text", ""), body.get("truth_text", ""))

    @app.post("/api/evaluation/run")
    def evaluation_run():
        try:
            return jsonify(_evaluate())
        except ValueError as e:
            return fail(str(e))

    @app.post("/api/evaluation/report")
    def evaluation_report():
        try:
            return evaluation.render_html(_evaluate()), 200, {"Content-Type": "text/html; charset=utf-8"}
        except ValueError as e:
            return fail(str(e))

    # ---------------- React app ----------------
    @app.get("/")
    def index():
        return send_from_directory(settings.static_dir, "index.html")

    @app.get("/<path:filename>")
    def assets(filename):
        if filename.startswith("api/"):
            return fail("Not found", 404)
        return send_from_directory(settings.static_dir, filename)

    return app
