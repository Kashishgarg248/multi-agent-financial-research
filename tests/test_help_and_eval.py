import io
import json
import random
import sqlite3

from app import db
from app.config import settings
from app.services import evaluation, helpbot
from tests.pdfmaker import SAMPLE, make_pdf


def big_pdf(pages=14, seed=7):
    """Synthetic report: every page has its own vocabulary, so a known-item test is meaningful."""
    rnd = random.Random(seed)
    base = ["revenue", "profit", "borrowings", "equity", "assets", "liability", "dividend", "inventory", "goodwill",
            "segment", "subsidiary", "depreciation", "provision", "currency", "tax", "lease"]
    out = []
    for p in range(pages):
        topic = [f"topic{p}x", f"unique{p}y", f"zone{p}q"]
        lines = [f"SECTION {p} OVERVIEW"]
        for _ in range(6):
            words = rnd.sample(base, 6) + rnd.sample(topic, 2)
            rnd.shuffle(words)
            lines.append(" ".join(words) + " " + " ".join(str(rnd.randint(100, 999)) for _ in range(3)))
        out.append(lines * 2)       # enough words per page to form eligible chunks
    return make_pdf(out)


def upload(client, sid, data, name="a.pdf", company="Alpha"):
    r = client.post(f"/api/sessions/{sid}/documents", content_type="multipart/form-data", data={
        "file": (io.BytesIO(data), name), "company": company, "fiscal_year": "FY2026"})
    return client.get(f"/api/documents/{r.get_json()['id']}").get_json()


def new_session(client):
    return client.post("/api/sessions", json={"name": "s"}).get_json()["id"]


# ---------------- loading / progress / timings ----------------
def test_document_records_stage_timings_detail_and_parse_stats(client):
    doc = upload(client, new_session(client), make_pdf(SAMPLE))
    assert doc["status"] == "indexed" and doc["detail"] == "Ready to search"
    assert set(doc["timings"]) >= {"validate", "parse", "chunk", "index", "total"}
    assert doc["timings"]["total"] >= doc["timings"]["parse"] >= 0
    assert doc["words"] > 20 and doc["table_rows"] >= 2 and doc["empty_pages"] == 0
    assert isinstance(doc["elapsed_s"], int)


def test_progress_detail_is_reported_while_parsing(client, monkeypatch):
    from app.agents import document_agent
    seen = []
    orig = document_agent._set

    def spy(doc_id, **f):
        if f.get("detail", "").startswith("Reading page"):
            seen.append(f["detail"])
        return orig(doc_id, **f)

    monkeypatch.setattr(document_agent, "_set", spy)
    upload(client, new_session(client), make_pdf(SAMPLE))
    assert "Reading page 1 of 3" in seen and "Reading page 3 of 3" in seen


def test_failed_upload_keeps_timings_and_no_detail(client):
    doc = upload(client, new_session(client), b"not a pdf", "broken.pdf")
    assert doc["status"] == "failed" and doc["detail"] is None and "total" in doc["timings"]


def test_old_database_is_upgraded_automatically(tmp_path, monkeypatch):
    path = str(tmp_path / "old.db")
    con = sqlite3.connect(path)
    con.executescript("CREATE TABLE documents (id INTEGER PRIMARY KEY, session_id INTEGER, company_id INTEGER, "
                      "filename TEXT NOT NULL, file_path TEXT NOT NULL, fiscal_year TEXT, status TEXT NOT NULL DEFAULT 'uploaded', "
                      "error TEXT, progress INTEGER NOT NULL DEFAULT 0, page_count INTEGER NOT NULL DEFAULT 0, "
                      "chunk_count INTEGER NOT NULL DEFAULT 0, is_seed INTEGER NOT NULL DEFAULT 0, search_mode TEXT, "
                      "created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);"
                      "INSERT INTO documents(filename, file_path) VALUES ('x.pdf','x');")
    con.commit(); con.close()
    monkeypatch.setattr(settings, "db_path", path)
    db.init_db()
    cols = {r["name"] for r in db.rows("PRAGMA table_info(documents)")}
    assert {"detail", "timings_json", "word_count", "table_lines", "empty_pages", "started_at", "finished_at"} <= cols
    assert db.one("SELECT filename FROM documents")["filename"] == "x.pdf"          # data preserved


# ---------------- help chatbot ----------------
def test_helpbot_answers_common_questions():
    expect = {"how do i upload a report?": "upload", "what do the statuses mean": "statuses",
              "it is taking so long, is it stuck": "time", "can i use a scanned pdf": "scanned",
              "how do i run the evaluation": "evaluation", "what does hit@1 mean": "metrics",
              "is my data private": "privacy", "how do i start": "get_started", "upload is slow": "time"}
    for q, want in expect.items():
        assert helpbot.reply(q)["matched"] == want, q
    r = helpbot.reply("how do i upload a report")
    assert r["suggestions"] and r["action"]["tab"] == "documents"


def test_helpbot_unknown_question_gets_a_helpful_fallback():
    r = helpbot.reply("what is the weather today")
    assert r["matched"] is None and r["suggestions"]
    assert helpbot.reply("")["matched"] is None


def test_helpbot_is_aware_of_document_state(client):
    sid = new_session(client)
    assert "no documents" in client.post("/api/help/chat", json={"message": "what is the status of my documents", "session_id": sid}).get_json()["answer"]
    upload(client, sid, make_pdf(SAMPLE), company="Alpha")
    bad = upload(client, sid, b"not a pdf", "scan.pdf", company="Broken")
    ans = client.post("/api/help/chat", json={"message": "what is the status of my documents", "session_id": sid}).get_json()["answer"]
    assert "Alpha FY2026" in ans and "indexed" in ans and "failed" in ans
    ans = client.post("/api/help/chat", json={"message": "why did my upload fail?", "session_id": sid}).get_json()
    assert ans["matched"] == "state_failed" and "Broken FY2026" in ans["answer"] and "PDF" in ans["answer"]
    here = client.post("/api/help/chat", json={"message": "what can I do here?", "session_id": sid, "tab": "search"}).get_json()
    assert "Retrieval test" in here["answer"]


# ---------------- evaluation ----------------
def test_evaluation_metrics_on_synthetic_report(client):
    sid = new_session(client)
    d1 = upload(client, sid, big_pdf(14, 7), "a.pdf", "Alpha")
    d2 = upload(client, sid, big_pdf(10, 99), "b.pdf", "Beta")
    r = evaluation.run([d1["id"], d2["id"]], per_doc=10)
    s = r["summary"]
    assert s["documents"] == 2 and s["indexed"] == 2 and s["success_rate"] == 100.0
    assert s["queries"] >= 10 and 0 <= s["hit1"] <= 100 and s["hit1"] <= s["hit3"] <= s["hit5"] <= 100
    assert s["hit5"] >= 70 and 0 < s["mrr"] <= 1 and s["avg_ms"] >= 0 and s["avg_pages_per_s"]
    assert {p["label"] for p in r["parsing"]} == {"Alpha FY2026", "Beta FY2026"}
    assert all(p["text_coverage_pct"] == 100.0 and p["chunks"] > 0 for p in r["parsing"])
    assert r["agents"][0]["agent"] == "Document Agent" and r["recommendations"] and r["methodology"]
    # repeatable: same documents, same sample, same numbers
    assert evaluation.run([d1["id"], d2["id"]], per_doc=10)["retrieval"]["overall"]["hit1"] == r["retrieval"]["overall"]["hit1"]


def test_custom_cases_and_failed_documents_are_reported(client):
    sid = new_session(client)
    good = upload(client, sid, make_pdf(SAMPLE), company="Alpha")
    bad = upload(client, sid, b"junk", "x.pdf", "Broken")
    r = evaluation.run([good["id"], bad["id"]], per_doc=5,
                       custom_text="# comment\nrevenue from operations | 2\ntotal borrowings | 3 | Alpha\nnonsense words here | 1\nbad line")
    assert r["summary"]["success_rate"] == 50.0 and r["summary"]["failed"] == 1
    cases = r["retrieval"]["custom"]["cases"]
    assert len(cases) == 3 and cases[0]["rank"] == 1 and cases[1]["rank"] == 1 and cases[2]["rank"] is None
    assert any("failed" in x["text"] for x in r["recommendations"])


def test_evaluation_api_and_printable_report(client):
    sid = new_session(client)
    doc = upload(client, sid, big_pdf(12, 3), "<b>x</b>.pdf", "Alpha & Co")
    res = client.post("/api/evaluation/run", json={"doc_ids": [doc["id"]], "queries_per_doc": 8})
    assert res.status_code == 200 and res.get_json()["summary"]["indexed"] == 1
    rep = client.post("/api/evaluation/report", json={"doc_ids": [doc["id"]], "queries_per_doc": 8})
    page = rep.get_data(as_text=True)
    assert rep.status_code == 200 and rep.mimetype == "text/html"
    for part in ("Agent Performance Evaluation Report", "Ingestion performance", "Parsing quality", "Retrieval accuracy",
                 "Findings and recommendations", "Methodology", "Print / Save as PDF"):
        assert part in page, part
    assert "Alpha &amp; Co" in page and "Alpha & Co" not in page                  # escaped
    assert client.post("/api/evaluation/run", json={"doc_ids": []}).status_code == 400
    assert client.post("/api/evaluation/run", json={"doc_ids": [999]}).status_code == 400


def test_report_html_is_well_formed(client):
    from html.parser import HTMLParser

    class Balanced(HTMLParser):
        VOID = {"meta", "br", "hr", "img", "input", "link"}

        def __init__(self):
            super().__init__()
            self.stack, self.bad = [], []

        def handle_starttag(self, tag, attrs):
            if tag not in self.VOID:
                self.stack.append(tag)

        def handle_endtag(self, tag):
            if tag in self.VOID:
                return
            if self.stack and self.stack[-1] == tag:
                self.stack.pop()
            else:
                self.bad.append(tag)

    sid = new_session(client)
    doc = upload(client, sid, big_pdf(12, 3), "a.pdf", "Alpha")
    page = evaluation.render_html(evaluation.run([doc["id"]], 8, "revenue | 2\nzzz | 1"))
    p = Balanced()
    p.feed(page)
    assert p.stack == [] and p.bad == []
