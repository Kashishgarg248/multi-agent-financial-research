"""Runs the adversarial question set against the Research Agent and prints a pass/fail table.

    python -m scripts.hallucination_eval            offline (rules only, no AI service)
    python -m scripts.hallucination_eval --json     machine-readable output

It builds two synthetic companies (Alpha, Beta) in a temporary database, so it never touches your own sessions. A case passes when the
answer contains what a grounded answer must say, contains nothing it must not (invented figures, outside facts, advice, forecasts),
raises the right guard, and passes the agent's own citation check."""
import argparse
import io
import json
import os
import sys
import tempfile
from collections import OrderedDict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    from app.config import settings
    tmp = tempfile.mkdtemp()
    settings.db_path, settings.upload_dir, settings.sync_pipeline = os.path.join(tmp, "eval.db"), tmp, True
    from app.agents import research_agent
    from app.server import create_app
    from tests import reports
    from tests.hallucination_cases import CASES, problems
    client = create_app().test_client()
    sid = client.post("/api/sessions", json={"name": "eval"}).get_json()["id"]
    ids = []
    for name, pdf in (("Alpha", reports.alpha_pdf(trends=True)), ("Beta", reports.beta_pdf(trends=True))):
        r = client.post(f"/api/sessions/{sid}/documents", content_type="multipart/form-data",
                        data={"file": (io.BytesIO(pdf), "r.pdf"), "company": name, "fiscal_year": "FY2026"})
        ids.append(r.get_json()["id"])
    results, groups = [], OrderedDict()
    for case in CASES:
        res = research_agent.run(case["q"], ids if case["scope"] == "both" else ids[:1])
        bad = problems(case, res)
        results.append({"id": case["id"], "group": case["group"], "question": case["q"], "passed": not bad, "problems": bad})
        g = groups.setdefault(case["group"], [0, 0])
        g[0] += not bad
        g[1] += 1
    passed = sum(r["passed"] for r in results)
    if args.json:
        print(json.dumps({"passed": passed, "total": len(results), "results": results}, indent=2))
    else:
        print(f"\nResearch Agent hallucination evaluation: {passed}/{len(results)} cases passed ({passed / len(results):.0%})\n")
        for g, (ok, n) in groups.items():
            print(f"  {g:<24}{ok}/{n}")
        print()
        for r in results:
            print(f"  {'PASS' if r['passed'] else 'FAIL'}  {r['id']:<24}{r['question']}")
            for p in r["problems"]:
                print(f"        - {p}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
