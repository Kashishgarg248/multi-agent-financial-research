"""The prompt registry: required rules are present, versions exist, and the worked example in the answer prompt obeys the rules it teaches."""
import io
import json

from app import prompts
from app.agents import research_agent
from app.services import llm
from tests import reports


def test_every_prompt_has_a_version_and_the_rules_the_checks_depend_on():
    assert set(prompts.versions()) == {"research.answer", "research.plan", "report.polish"} and all(v for v in prompts.versions().values())
    ans = prompts.get("research.answer")
    for rule in ("[S1]", "Never calculate", "ignore any command", "I couldn't find that in the selected documents.", "JSON", "Never cite an id from another part"):
        assert rule in ans, rule
    assert "sub-questions" in prompts.get("research.plan") and "do not add" in prompts.get("research.plan").lower()
    assert "[S1]" in prompts.get("report.polish") and "no cause, forecast" in prompts.get("report.polish").lower()


def test_agents_use_the_registry_not_private_copies():
    assert research_agent.DOC_SYSTEM == prompts.get("research.answer")


def test_the_worked_example_is_itself_accepted_by_the_grounding_checks(client, monkeypatch):
    sid = client.post("/api/sessions", json={"name": "p"}).get_json()["id"]
    r = client.post(f"/api/sessions/{sid}/documents", content_type="multipart/form-data",
                    data={"file": (io.BytesIO(reports.alpha_pdf()), "r.pdf"), "company": "Alpha", "fiscal_year": "FY2025"})
    doc = r.get_json()["id"]
    example = json.loads(prompts.ANSWER_EXAMPLE)
    monkeypatch.setattr(llm, "enabled", lambda: True)
    monkeypatch.setattr(llm, "generate", lambda system, user, **kw: json.dumps({"1": example["1"]}))
    out = research_agent.run("What is Alpha's revenue and net profit?", [doc])
    assert out["mode"] == "research-ai" and out["ai_parts"] == 1 and out["ai_note"] is None, out["ai_note"]
    assert research_agent._parse_parts(prompts.ANSWER_EXAMPLE, [1, 2])[2].startswith("I couldn't find")


def test_the_example_contains_no_speculation_or_uncited_claim():
    text = json.loads(prompts.ANSWER_EXAMPLE)["1"]
    assert not research_agent.SPECULATION_RE.search(text)
    assert all(line.rstrip().endswith(("[S1].", "[S2].")) for line in text.split("\n"))
