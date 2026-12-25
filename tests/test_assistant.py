"""The chat assistant: app help, questions about the documents (offline excerpts and AI), follow-ups, fact checking."""
import io

import pytest

from app.services import helpbot, llm
from tests.pdfmaker import make_pdf

REPORT = [
    ["MANAGEMENT DISCUSSION", "The company expanded into new markets and hired more engineers during the year."],
    ["CONSOLIDATED STATEMENT OF PROFIT AND LOSS", "Revenue from operations          1,000          800",
     "Profit for the year          200          150"],
    ["INDEPENDENT AUDITOR REPORT", "We have audited the accompanying consolidated financial statements.",
     "Total borrowings          450          500", "Contingent liabilities          75          60"],
]
OTHER = [["CONSOLIDATED BALANCE SHEET", "Total assets          9,000          8,000", "Total borrowings          1,200          1,100"]]


def add_doc(client, sid, pages, company, name="r.pdf"):
    r = client.post(f"/api/sessions/{sid}/documents", content_type="multipart/form-data", data={
        "file": (io.BytesIO(make_pdf(pages)), name), "company": company, "fiscal_year": "FY2026"})
    return client.get(f"/api/documents/{r.get_json()['id']}").get_json()


@pytest.fixture
def chat(client):
    sid = client.post("/api/sessions", json={"name": "s"}).get_json()["id"]
    a = add_doc(client, sid, REPORT, "Alpha")

    def ask(message, history=None, doc_ids=None, tab="documents"):
        return client.post("/api/help/chat", json={"message": message, "session_id": sid, "tab": tab,
                                                   "history": history or [], "doc_ids": doc_ids or []}).get_json()
    ask.client, ask.sid, ask.alpha = client, sid, a
    return ask


# ---------------- offline mode: answers from the documents ----------------
def test_document_question_gets_exact_lines_with_page_citation(chat):
    r = chat("What were the total borrowings?")
    assert r["mode"] == "docs-extract"
    assert "Total borrowings | 450 | 500" in r["answer"] and "[S1]" in r["answer"]
    assert r["sources"][0]["page"] == 3 and r["sources"][0]["label"] == "Alpha FY2026 · p.3"


def test_generic_words_do_not_send_document_questions_to_the_app_guide(chat):
    for q, page in (("tell me about profit for the year", 2), ("does the company have contingent liabilities", 3),
                    ("what is the revenue for the year", 2)):
        r = chat(q)
        assert r["mode"] in ("analysis", "docs-extract") and r["sources"][0]["page"] == page, q


def test_app_help_questions_still_go_to_the_guide_even_with_documents(chat):
    for q, want in (("how do i upload a report?", "upload"), ("what do the statuses mean", "statuses"),
                    ("how do i run the evaluation", "evaluation"), ("can i ask questions about my documents", "ask_docs")):
        r = chat(q)
        assert r["matched"] == want and r["mode"] == "guide", q


def test_typos_are_tolerated():
    for q, want in (("how do i uplaod a pdf", "upload"), ("what do the statuss mean", "statuses"), ("how to serach the pages", "search")):
        assert helpbot.reply(q)["matched"] == want, q


def test_follow_up_questions_use_the_previous_question(chat):
    first = chat("What is the revenue from operations?")
    assert first["sources"][0]["page"] == 2
    hist = [{"role": "user", "text": "What is the revenue from operations?"}, {"role": "bot", "text": first["answer"]}]
    r = chat("and what about profit?", history=hist)
    assert r["mode"] == "docs-extract" and "Profit for the year" in r["answer"]


def test_summarize_page_intent(chat):
    r = chat("summarize page 2")
    assert r["mode"] == "docs-extract" and r["sources"][0]["page"] == 2 and "Profit for the year" in r["answer"]
    assert chat("summarize page 99")["mode"] == "fallback"


def test_scope_and_company_mentions_restrict_the_search(chat):
    beta = add_doc(chat.client, chat.sid, OTHER, "Beta", "b.pdf")
    both = chat("consolidated")
    assert {s["company"] for s in both["sources"]} == {"Alpha", "Beta"}
    only_beta = chat("total borrowings", doc_ids=[beta["id"]])
    assert {s["company"] for s in only_beta["sources"]} == {"Beta"} and "1,200" in only_beta["answer"]
    named = chat("what are Alpha total borrowings")
    assert {s["company"] for s in named["sources"]} == {"Alpha"}


def test_unanswerable_questions_get_an_honest_fallback(chat, client):
    r = chat("what is the capital of france")
    assert r["mode"] == "fallback" and "couldn't match" in r["answer"] and r["suggestions"]
    sid2 = client.post("/api/sessions", json={"name": "empty"}).get_json()["id"]
    r = client.post("/api/help/chat", json={"message": "what were the total borrowings", "session_id": sid2}).get_json()
    assert r["mode"] == "fallback" and "Upload and index" in r["answer"]


# ---------------- AI mode (Gemini mocked): written answers must pass the fact check ----------------
@pytest.fixture
def ai(monkeypatch):
    monkeypatch.setattr(llm, "enabled", lambda: True)
    box = {"out": "Alpha's total borrowings were 450 [S1].", "prompts": []}

    def fake(system, user, **kw):
        box["prompts"].append(user)
        if isinstance(box["out"], Exception):
            raise box["out"]
        return box["out"]

    monkeypatch.setattr(llm, "generate", fake)
    return box


def test_ai_answer_with_valid_citation_is_returned(chat, ai):
    r = chat("What were the total borrowings?")
    assert r["mode"] == "docs-ai" and "450" in r["answer"] and "[S1]" in r["answer"]
    assert [s["page"] for s in r["sources"]] == [3]
    assert "Total borrowings | 450 | 500" in ai["prompts"][0]            # the model only sees retrieved passages


def test_ai_answer_with_unknown_citation_or_invented_number_is_rejected(chat, ai):
    ai["out"] = "Alpha's total borrowings were 450 [S9]."
    r = chat("What were the total borrowings?")
    assert r["mode"] == "docs-extract" and "fact check" in r["answer"] and "Total borrowings | 450 | 500" in r["answer"]
    ai["out"] = "Alpha's total borrowings were 999 [S1]."
    r = chat("What were the total borrowings?")
    assert r["mode"] == "docs-extract" and "fact check" in r["answer"]
    ai["out"] = "Alpha's total borrowings were 450 [S1] and 1,234 in 2025 [S1]."
    assert "fact check" in chat("What were the total borrowings?")["answer"]


def test_ai_not_found_and_service_errors_are_handled(chat, ai):
    ai["out"] = "NOT_FOUND"
    r = chat("What were the total borrowings?")
    assert r["mode"] == "docs-ai" and r["sources"] == [] and "couldn't find" in r["answer"]
    ai["out"] = llm.LLMError("down")
    r = chat("What were the total borrowings?")
    assert r["mode"] == "docs-extract" and "unavailable" in r["answer"] and "Total borrowings | 450 | 500" in r["answer"]


def test_ai_help_answers_unmatched_app_questions(chat, ai):
    ai["out"] = "You can do that from the Documents tab."
    r = chat("is there some way to put several files at the same time")
    assert r["mode"] == "ai-help" and r["answer"].startswith("You can do that")
    assert "Upload" in ai["prompts"][0] or "upload" in ai["prompts"][0]     # guide entries are supplied as context


def test_ai_page_summary_is_fact_checked(chat, ai):
    ai["out"] = "- Revenue was 1,000 [S1]\n- Profit was 200 [S1]"
    r = chat("summarize page 2")
    assert r["mode"] == "docs-ai" and r["sources"][0]["page"] == 2
    ai["out"] = "- Revenue was 5,000 [S1]"
    assert chat("summarize page 2")["mode"] == "docs-extract"


def test_health_reports_the_assistant_mode(client, monkeypatch):
    assert client.get("/api/health").get_json()["assistant_mode"] == "offline"
    monkeypatch.setattr(llm, "enabled", lambda: True)
    assert client.get("/api/health").get_json()["assistant_mode"] == "ai"
