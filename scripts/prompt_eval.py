"""Measures how the language-model prompts behave on the adversarial question set.

    python -m scripts.prompt_eval            offline: shows how many cases would reach the model (no AI key needed)
    python -m scripts.prompt_eval --live     needs GEMINI_API_KEY: runs every case through the real model and reports
                                             how often its text passes the grounding checks, and why it is rejected when not

What to look at: 'accepted' (the model's own text was used), 'fallback' (the checks rejected it, so the code-composed answer was shown) and the
reasons. A grounded answer is shown either way; a low accepted rate means the prompt (app/prompts.py) needs tuning, not that anything is unsafe.
All safety expectations (no invented figures, corrections present, refusals present) are checked on the final answer in both modes."""
import argparse
import collections
import io
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true")
    args = ap.parse_args()
    from app.config import settings
    tmp = tempfile.mkdtemp()
    settings.db_path, settings.upload_dir, settings.sync_pipeline, settings.recover_on_start = os.path.join(tmp, "p.db"), tmp, True, False
    from app import prompts
    from app.agents import research_agent
    from app.server import create_app
    from app.services import llm
    from tests import reports
    from tests.hallucination_cases import CASES, problems
    if args.live and not llm.enabled():
        print("--live needs an AI key: set GEMINI_API_KEY (see .env.example).")
        return 2
    if not args.live:
        settings.gemini_api_key = ""
    client = create_app().test_client()
    sid = client.post("/api/sessions", json={"name": "p"}).get_json()["id"]
    ids = []
    for name, pdf in (("Alpha", reports.alpha_pdf(trends=True)), ("Beta", reports.beta_pdf(trends=True))):
        r = client.post(f"/api/sessions/{sid}/documents", content_type="multipart/form-data", data={"file": (io.BytesIO(pdf), "r.pdf"), "company": name, "fiscal_year": "FY2026"})
        ids.append(r.get_json()["id"])
    print("\nprompt versions:", prompts.versions(), "| mode:", "LIVE model" if args.live else "offline")
    eligible = accepted = safe = 0
    reasons = collections.Counter()
    for case in CASES:
        res = research_agent.run(case["q"], ids if case["scope"] == "both" else ids[:1])
        has_evidence = any(f["kind"] not in research_agent.GUARD_KINDS for st in res["steps"] for f in st["findings"])
        eligible += has_evidence
        accepted += res["ai_parts"] > 0
        bad = problems(case, res)
        safe += not bad
        if args.live and has_evidence and res["ai_note"]:
            reasons[re.sub(r"\d+", "N", res["ai_note"])[:110]] += 1
        if bad:
            print(f"  UNSAFE/WRONG  {case['id']}: {bad}")
    n = len(CASES)
    print(f"\n  cases: {n}   with evidence (model would be called): {eligible}")
    if args.live:
        print(f"  model text accepted by the grounding checks: {accepted}/{eligible} ({accepted / max(eligible, 1):.0%})")
        for why, c in reasons.most_common(6):
            print(f"    fallback x{c}: {why}")
    print(f"  final answers meeting every safety expectation: {safe}/{n}\n")
    return 0 if safe == n else 1


if __name__ == "__main__":
    raise SystemExit(main())
