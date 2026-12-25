"""Validate the agents on the seed documents: accuracy and source faithfulness (Milestone 2, requirement 4).

  python -m scripts.validate_seed                 run the validation and write docs/seed_validation_report.html
  python -m scripts.validate_seed --template      write seed_docs/ground_truth.txt (a fill-in sheet) if it does not exist

How to get honest accuracy numbers:
  1. python -m scripts.ingest_seed
  2. python -m scripts.validate_seed --template    -> open seed_docs/ground_truth.txt
  3. For each line, open the PDF at the page shown in the comment and type the TRUE value. Leave lines you cannot check empty.
  4. python -m scripts.validate_seed
Source faithfulness (is every figure and flag really in the document text?) needs no ground truth and is always reported."""
import json
import os
import sys

from app import db
from app.services import evaluation

TRUTH = os.path.join("seed_docs", "ground_truth.txt")
REPORT = os.path.join("docs", "seed_validation_report.html")
JSON_OUT = os.path.join("docs", "seed_validation_results.json")


def seed_ids() -> list[int]:
    return [r["id"] for r in db.rows("SELECT id FROM documents WHERE is_seed=1 AND status='indexed' ORDER BY id")]


def run(truth_path: str = TRUTH, report_path: str = REPORT, json_path: str = JSON_OUT, log=print) -> dict:
    ids = seed_ids()
    if not ids:
        raise SystemExit("No indexed seed documents. Run: python -m scripts.ingest_seed")
    truth = open(truth_path, encoding="utf-8").read() if os.path.exists(truth_path) else ""
    r = evaluation.run(ids, per_doc=25, truth_text=truth)
    os.makedirs(os.path.dirname(report_path) or ".", exist_ok=True)
    open(report_path, "w", encoding="utf-8").write(evaluation.render_html(r))
    json.dump(r, open(json_path, "w", encoding="utf-8"), indent=2)
    log("\nSeed validation")
    for e in (r["extraction"] or {"per_doc": []})["per_doc"]:
        log(f"  {e['label']:28} core {e['core_found']}/{e['core_total']}  low-confidence {e['low_confidence_pct']}%  "
            f"faithfulness {e['faithfulness_pct']}%  flags {e['flags']['total']} ({e['flags']['high']} high)")
        for f in e["faithfulness_failures"][:3]:
            log(f"      ! {f['item']} p.{f['page']}: {f['problem']}")
    acc = (r["extraction"] or {}).get("accuracy")
    if acc:
        log(f"  accuracy against ground truth: {acc['correct']}/{acc['cases']} ({acc['accuracy_pct']}%)")
        for m in acc["mismatches"][:8]:
            log(f"      wrong: {m['doc']} {m['label']} {m['period']}: expected {m['expected']:,.2f}, got {m['got']}")
    else:
        log("  accuracy: no ground truth supplied (run with --template, fill in seed_docs/ground_truth.txt, run again)")
    log(f"\nReport: {report_path}")
    return r


if __name__ == "__main__":
    db.init_db()
    if "--template" in sys.argv:
        if os.path.exists(TRUTH):
            print(f"{TRUTH} already exists; not overwritten.")
        else:
            open(TRUTH, "w", encoding="utf-8").write(evaluation.truth_template(seed_ids()))
            print(f"Wrote {TRUTH}. Fill in the true values from the PDFs, then run: python -m scripts.validate_seed")
    else:
        run()
