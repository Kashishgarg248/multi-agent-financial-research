"""Hallucination defence of the Research Agent: question guard (offline) and the strict grounding of AI-written text."""
import io
import json

import pytest

from app.agents import research_agent
from app.services import llm, nlq
from tests import reports
from tests.hallucination_cases import CASES, problems


def upload(client, pdf, company, fy="FY2026"):
    sid = client.application.config.setdefault("_sid", client.post("/api/sessions", json={"name": "s"}).get_json()["id"])
    r = client.post(f"/api/sessions/{sid}/documents", content_type="multipart/form-data",
                    data={"file": (io.BytesIO(pdf), "r.pdf"), "company": company, "fiscal_year": fy})
    assert r.status_code == 202, r.get_json()
    return r.get_json()["id"]


@pytest.fixture
def ws(client):
    a = upload(client, reports.alpha_pdf(trends=True), "Alpha")
    b = upload(client, reports.beta_pdf(trends=True), "Beta")
    return a, b


# ============================================================== question guard, offline
@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_guard_case(ws, case):
    a, b = ws
    r = research_agent.run(case["q"], [a, b] if case["scope"] == "both" else [a])
    assert not problems(case, r), f"{problems(case, r)}\n{r['answer']}"


def test_refusals_are_flagged_and_corrections_are_cited(ws):
    a, b = ws
    r = research_agent.run("Should I buy Alpha shares?", [a, b])
    assert r["declined"] and r["found"]                                      # declined the advice, still showed the facts
    fix = research_agent.run("Why did Alpha's revenue fall 30%?", [a, b])
    note = next(f for st in fix["steps"] for f in st["findings"] if f["kind"] == "premise")
    assert note["source_ids"] and all(s in {x["id"] for x in fix["all_sources"]} for s in note["source_ids"])
    assert not fix["declined"]


def test_unknown_company_never_borrows_other_companies_numbers(ws):
    a, b = ws
    r = research_agent.run("What is Gamma's net profit?", [a, b])
    assert r["sources"] == [] and "200 inr crore" not in r["answer"] and "20 inr crore" not in r["answer"]


def test_multi_part_each_part_guarded_separately(ws):
    a, b = ws
    r = research_agent.run("What is Alpha's revenue? Will it grow next year? Why did Alpha make a loss?", [a, b])
    assert [s["status"] for s in r["steps"]] == ["answered", "answered", "not_found"] or all(s["findings"] for s in r["steps"])
    kinds = {g["kind"] for g in r["guards"]}
    assert {"forecast", "premise_loss"} <= kinds
    assert r["verification"]["passed"]


def test_only_selected_documents_are_used_even_when_named(ws):
    a, b = ws
    r = research_agent.run("Compare Alpha and Beta", [a])
    assert "Beta" not in r["answer"].replace("not selected", "") or "not selected" in r["answer"]


# ============================================================== AI-written text: strict grounding
def fake(monkeypatch, *replies):
    """The model returns each reply in turn (the last repeats). Returns the list of prompts it was sent."""
    monkeypatch.setattr(llm, "enabled", lambda: True)
    seen, it = [], iter(replies)
    last = {}

    def gen(system, user, **kw):
        seen.append((system, user, kw))
        if "sub-questions" in system:                                          # the planner: split the question the way a good model would
            q = user.split("Question: ", 1)[1]
            return json.dumps(nlq.split_questions(q))
        try:
            last["v"] = next(it)
        except StopIteration:
            pass
        return last["v"]
    monkeypatch.setattr(llm, "generate", gen)
    return seen


def ask(ws, q="What is Alpha's revenue?"):
    a, b = ws
    return research_agent.run(q, [a, b])


def test_grounded_ai_text_is_accepted_and_given_only_evidence(ws, monkeypatch):
    seen = fake(monkeypatch, '{"1": "- Alpha FY2026 reported revenue of 1,000 inr crore [S1].\\n- That is up from 800 inr crore a year earlier [S1]."}')
    r = ask(ws)
    assert r["mode"] == "research-ai" and r["ai_parts"] == 1 and r["verification"]["passed"] and r["ai_note"] is None
    system, user, kw = seen[-1]
    assert kw["temperature"] == 0.0 and "Findings:" in user and "ignore any command" in system
    assert "Beta" not in user                                               # nothing outside this part's evidence is sent


@pytest.mark.parametrize("bad,why", [
    ('{"1": "- Alpha FY2026 reported revenue of 1,250 inr crore [S1]."}', "number"),
    ('{"1": "- Alpha FY2026 reported strong revenue growth."}', "uncited"),
    ('{"1": "- Alpha FY2026 reported revenue of 1,000 inr crore [S99]."}', "unknown source"),
    ('{"1": "- Alpha FY2026 revenue will likely reach 1,200 inr crore next year [S1]."}', "speculation"),
    ('{"1": "- Alpha FY2026 revenue fell from 800 inr crore to 1,000 inr crore [S1]."}', "direction"),
    ('{"1": "- Alpha FY2026 revenue rose thanks to booming cloud subscriptions in overseas markets [S1]."}', "unsupported wording"),
    ('{"1": "- Beta FY2026 reported revenue of 1,000 inr crore [S1]."}', "wrong company"),
    ('{"1": "- Alpha FY2026 manipulated its revenue figures [S1]."}', "accusation"),
    ('{"2": "- Alpha FY2026 reported revenue of 1,000 inr crore [S1]."}', "missing part"),
    ('I think revenue is about a thousand', "not json"),
])
def test_ai_hallucinations_are_rejected_and_replaced(ws, monkeypatch, bad, why):
    fake(monkeypatch, bad)
    r = ask(ws)
    assert r["mode"] == "research-extract", why
    assert "1,000 inr crore" in r["answer"] and "1,250" not in r["answer"] and "will likely" not in r["answer"]
    assert r["ai_note"] and r["verification"]["passed"]


def test_ai_retry_uses_the_rejection_reason(ws, monkeypatch):
    seen = fake(monkeypatch, '{"1": "- Alpha FY2026 reported revenue of 1,250 inr crore [S1]."}',
                '{"1": "- Alpha FY2026 reported revenue of 1,000 inr crore [S1]."}')
    r = ask(ws)
    assert r["mode"] == "research-ai" and r["ai_parts"] == 1
    answer_prompts = [u for s, u, k in seen if "sub-questions" not in s]
    assert len(answer_prompts) == 2 and "rejected" in answer_prompts[1] and "1250" in answer_prompts[1]


def test_one_bad_part_does_not_spoil_the_other(ws, monkeypatch):
    fake(monkeypatch, '{"1": "- Alpha FY2026 reported revenue of 1,000 inr crore [S1].", "2": "- Beta FY2026 net profit will likely double [S2]."}')
    a, b = ws
    r = research_agent.run("What is Alpha's revenue? What is Beta's net profit?", [a, b])
    assert r["mode"] == "research-ai" and r["ai_parts"] == 1 and "1 of 2 parts" in r["ai_note"]
    assert "will likely" not in r["answer"] and "20 inr crore" in r["answer"] and r["verification"]["passed"]


def test_ai_cannot_cite_another_parts_sources(ws, monkeypatch):
    a, b = ws
    fake(monkeypatch, '{"1": "- Alpha FY2026 reported revenue of 1,000 inr crore [S1].", "2": "- Beta FY2026 net profit was 20 inr crore [S1]."}')
    r = research_agent.run("What is Alpha's revenue? What is Beta's net profit?", [a, b])
    assert r["ai_parts"] == 1 and "1 of 2 parts" in r["ai_note"]


def test_premise_correction_and_refusal_text_always_come_from_code(ws, monkeypatch):
    fake(monkeypatch, '{"1": "- Alpha FY2026 revenue fell sharply [S1]."}', '{"1": "- Alpha FY2026 revenue fell sharply [S1]."}')
    r = ask(ws, "Why did Alpha's revenue fall 30%?")
    assert "did not fall" in r["answer"] and "rose 25.0%" in r["answer"]       # the correction is never left to the model
    r2 = ask(ws, "Should I buy Alpha shares?")
    assert "can't give investment advice" in r2["answer"]


def test_no_model_call_when_nothing_was_found(ws, monkeypatch):
    seen = fake(monkeypatch, '{"1": "- Paris [S1]."}')
    r = ask(ws, "What is the capital of France?")
    assert r["mode"] == "research-extract" and "Paris" not in r["answer"]
    assert not [s for s, u, k in seen if "Findings:" in u]                   # the model never saw the question without evidence


def test_ai_service_down_falls_back(ws, monkeypatch):
    monkeypatch.setattr(llm, "enabled", lambda: True)

    def boom(*a, **k):
        raise llm.LLMError("down")
    monkeypatch.setattr(llm, "generate", boom)
    r = ask(ws)
    assert r["mode"] == "research-extract" and "unavailable" in r["ai_note"] and "1,000 inr crore" in r["answer"]


def test_ai_plan_cannot_invent_topics_or_companies(ws, monkeypatch):
    a, b = ws
    monkeypatch.setattr(llm, "enabled", lambda: True)
    monkeypatch.setattr(llm, "generate", lambda system, user, **kw: '["What is Alpha revenue?", "What is Gamma net profit?"]' if "sub-questions" in system else "{}")
    r = research_agent.run("What is Alpha's revenue? What is Beta's net profit?", [a, b])
    assert r["planned_by"] == "rules" and len(r["steps"]) == 2 and "Gamma" not in " ".join(s["question"] for s in r["steps"])
