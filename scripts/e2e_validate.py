"""End-to-end validation: runs every agent on a workspace and checks collaboration, extraction, citations and the report.

    python -m scripts.e2e_validate                 built-in workspace in four layouts (standard, qualified opinion, IFRS with a dollar column, quarterly)
    python -m scripts.e2e_validate --seed          your real PDFs in seed_docs/ (names from scripts/ingest_seed.py)
    python -m scripts.e2e_validate --seed --truth seed_docs/ground_truth.txt     also scores extraction against your ground truth
    python -m scripts.e2e_validate --pdf out.pdf   also writes the generated report as a PDF
    add --json for machine-readable output

Always runs in a temporary database, so it never touches your sessions. Exit code 0 only if every check passes."""
import argparse
import io
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", action="store_true")
    ap.add_argument("--truth")
    ap.add_argument("--pdf")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    from app.config import settings
    tmp = tempfile.mkdtemp()
    settings.db_path, settings.upload_dir, settings.sync_pipeline, settings.recover_on_start = os.path.join(tmp, "e2e.db"), tmp, True, False
    from app.server import create_app
    client = create_app().test_client()
    sid = client.post("/api/sessions", json={"name": "e2e"}).get_json()["id"]
    ids: list[int] = []

    def add(data: bytes, name: str, company: str, fy: str) -> None:
        r = client.post(f"/api/sessions/{sid}/documents", content_type="multipart/form-data", data={"file": (io.BytesIO(data), name), "company": company, "fiscal_year": fy})
        if r.status_code == 202:
            ids.append(r.get_json()["id"])
        else:
            print(f"  could not load {name}: {r.get_json().get('error')}", file=sys.stderr)

    if args.seed:
        from scripts.ingest_seed import SEEDS
        for fname, company, fy in SEEDS:
            path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "seed_docs", fname)
            if os.path.exists(path):
                add(open(path, "rb").read(), fname, company, fy)
            else:
                print(f"  skipped {fname}: not in seed_docs/", file=sys.stderr)
    else:
        from tests import format_pdfs, reports
        add(reports.alpha_pdf(trends=True), "alpha.pdf", "Alpha", "FY2025")
        add(reports.beta_pdf(trends=True), "beta.pdf", "Beta", "FY2025")
        add(format_pdfs.ifrs_translation_pdf(), "ifrs.pdf", "Ifrs", "FY2025")
        add(format_pdfs.quarterly_pdf(), "quarterly.pdf", "Quarterly", "FY2025")
    if not ids:
        print("No documents were loaded.")
        return 1
    from app.services import e2e
    truth = open(args.truth).read() if args.truth else ""
    res = e2e.validate(ids, truth)
    if args.pdf:
        from app.agents import report_agent
        from app.services import report_pdf
        open(args.pdf, "wb").write(report_pdf.render_pdf(report_agent.build(ids)))
    if args.json:
        print(json.dumps(res, indent=2, default=str))
    else:
        print(f"\nEnd-to-end validation of {len(ids)} document(s): {', '.join(res['documents'])}\n")
        for c in res["checks"]:
            print(f"  {'PASS' if c['passed'] else 'FAIL'}  [{c['area']:<13}] {c['title']}\n        {c['detail']}")
        s = res["summary"]
        print(f"\n  {s['passed']}/{s['total']} checks passed" + ("" if s["all_passed"] else "  (see FAIL lines above)") + "\n")
    return 0 if res["summary"].get("all_passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
